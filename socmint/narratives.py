"""Narrative discovery: group posts by what they claim, not by which words they share with the topic.

Pipeline
  1. Clean text (drop URLs, @mentions, RT prefixes, the topic words themselves).
  2. Cluster original posts: NMF topic model on TF-IDF (default), or KMeans on multilingual
     sentence-transformers embeddings if installed. Retweets/forwards inherit their source's
     narrative so amplification doesn't create fake narratives.
  3. k is chosen by silhouette score over a small range (or forced with --k).
  4. Label each cluster with its distinctive terms (class-based TF-IDF). If ANTHROPIC_API_KEY
     is set, an LLM writes a human label + one-line claim from sample posts, and the label is
     accepted only if it is grounded in the cluster's own top terms (see `_grounded`).
"""
from __future__ import annotations

import json
import warnings
import logging
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np
from sklearn.cluster import KMeans
from sklearn.decomposition import NMF
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer
from sklearn.exceptions import ConvergenceWarning
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import normalize

from .models import Post

log = logging.getLogger(__name__)
warnings.filterwarnings("ignore", category=ConvergenceWarning)
URL_RE = re.compile(r"https?://\S+")
MENTION_RE = re.compile(r"@\w+")


def clean(text: str, topic_words: set[str]) -> str:
    t = URL_RE.sub(" ", text or "")
    t = MENTION_RE.sub(" ", t)
    t = re.sub(r"^RT\s+", "", t)
    t = t.replace("#", " ").lower()
    toks = [w for w in re.findall(r"[\w']+", t) if w not in topic_words and len(w) > 1]
    return " ".join(toks)


@dataclass
class Narrative:
    id: int
    label: str
    terms: list[str]
    summary: str = ""
    label_source: str = "terms"   # "terms" or "llm"
    post_keys: list[str] = field(default_factory=list)
    volume: int = 0
    engagement: int = 0
    by_platform: dict = field(default_factory=dict)
    timeline: list = field(default_factory=list)   # [{"bucket":..., "platform":..., "count":...}]
    samples: list = field(default_factory=list)

    def to_dict(self):
        return self.__dict__.copy()


def _st_embed(texts: list[str]):
    """Multilingual sentence embeddings if sentence-transformers is installed, else None."""
    if os.environ.get("SOCMINT_EMBEDDINGS", "auto") == "tfidf":
        return None
    try:
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
        return normalize(model.encode(texts, show_progress_bar=False))
    except Exception:
        return None


def _cluster(texts: list[str], k: int | None) -> np.ndarray:
    """Return a cluster label per text.

    Default path: NMF topic model over TF-IDF (1-2 grams). On short social posts it separated
    narratives far better than KMeans on SVD vectors in our tests (see README, "Narratives").
    k is chosen by cosine silhouette over 4..12 with a preference for fewer clusters.
    With sentence-transformers installed, KMeans on multilingual embeddings is used instead.
    """
    emb = _st_embed(texts)
    if emb is not None:
        kk = k or _choose_k(emb)
        return KMeans(n_clusters=kk, n_init=10, random_state=0).fit_predict(emb)
    vec = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True, stop_words="english")
    X = vec.fit_transform(texts)
    Xn = normalize(X)

    def fit(n):
        W = NMF(n_components=n, init="nndsvd", random_state=0, max_iter=1000).fit_transform(X)
        return W.argmax(1)

    if k:
        return fit(k)
    best, best_s = None, -1.0
    for n in range(4, min(12, X.shape[0] - 1) + 1):
        lab = fit(n)
        if len(set(lab)) < 2:
            continue
        sc = silhouette_score(Xn, lab, metric="cosine", sample_size=min(2000, X.shape[0]), random_state=0)
        if sc > best_s + 0.005:
            best, best_s = lab, sc
    return best if best is not None else fit(4)


def _choose_k(X: np.ndarray, k_min=3, k_max=12) -> int:
    best_k, best_s = k_min, -1
    for k in range(k_min, min(k_max, X.shape[0] - 1) + 1):
        labels = KMeans(n_clusters=k, n_init=5, random_state=0).fit_predict(X)
        s = silhouette_score(X, labels, sample_size=min(2000, X.shape[0]), random_state=0)
        if s > best_s + 0.01:
            best_k, best_s = k, s
    return best_k


def _class_terms(docs_by_cluster: dict[int, list[str]], top=8) -> dict[int, list[str]]:
    ids = sorted(docs_by_cluster)
    joined = [" ".join(docs_by_cluster[i]) for i in ids]
    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english", min_df=1)
    X = vec.fit_transform(joined).toarray()
    vocab = np.array(vec.get_feature_names_out())
    out = {}
    for row, cid in zip(X, ids):
        terms, seen = [], set()
        for j in row.argsort()[::-1]:
            t = vocab[j]
            if any(w in seen for w in t.split()):
                continue
            terms.append(t)
            seen.update(t.split())
            if len(terms) == top:
                break
        out[cid] = terms
    return out


def _grounded(label: str, terms: list[str], texts: list[str]) -> bool:
    """Accept an LLM label only if most of its content words occur in the cluster's own posts."""
    words = [w for w in re.findall(r"[a-z']+", label.lower()) if w not in ENGLISH_STOP_WORDS and len(w) > 3]
    if not words:
        return False
    corpus = " ".join(texts).lower() + " " + " ".join(terms)
    hits = sum(1 for w in words if w[:5] in corpus)
    return hits / len(words) >= 0.6


def _llm_label(samples: list[str], terms: list[str]) -> tuple[str, str] | None:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    try:
        import requests
        prompt = (
            "These social media posts were clustered together. Give a short neutral label (max 8 words) "
            "for the shared claim or theme, and one sentence describing what is being claimed. "
            "Use only what the posts say; do not judge whether it is true. Reply as JSON "
            '{"label": "...", "summary": "..."}.\n\nTop terms: ' + ", ".join(terms) + "\n\nPosts:\n" +
            "\n".join(f"- {s[:280]}" for s in samples[:15]))
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=60, headers={
            "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": os.environ.get("SOCMINT_LLM_MODEL", "claude-haiku-5-5"), "max_tokens": 200,
                  "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        txt = r.json()["content"][0]["text"]
        data = json.loads(txt[txt.find("{"): txt.rfind("}") + 1])
        return data["label"], data.get("summary", "")
    except Exception as e:
        log.warning("LLM labelling skipped: %s", e)
        return None


def bucket_of(dt, hourly: bool) -> str:
    return dt.strftime("%Y-%m-%dT%H:00") if hourly else dt.strftime("%Y-%m-%d")


def find_narratives(posts: list[Post], topic: str, k: int | None = None) -> list[Narrative]:
    if not posts:
        return []
    topic_words = {w.lower().lstrip("#") for w in re.findall(r"[#\w']+", topic)}
    topic_words |= {topic.lower().replace(" ", "").lstrip("#")}
    by_key = {p.key: p for p in posts}

    # originals only; shares inherit the narrative of what they share
    originals = [p for p in posts if not (p.shared_from and p.shared_from in by_key)]
    cleaned = [clean(p.text, topic_words) for p in originals]
    keep = [i for i, c in enumerate(cleaned) if len(c.split()) >= 3]
    originals = [originals[i] for i in keep]
    cleaned = [cleaned[i] for i in keep]
    if len(originals) < 4:
        for p in posts:
            p.narrative_id = 0
        return [Narrative(id=0, label="all posts", terms=[], post_keys=[p.key for p in posts], volume=len(posts))]

    labels = _cluster(cleaned, k)
    for p, l in zip(originals, labels):
        p.narrative_id = int(l)
    # propagate to shares (may chain)
    for _ in range(3):
        for p in posts:
            if p.narrative_id is None and p.shared_from in by_key:
                p.narrative_id = by_key[p.shared_from].narrative_id
    for p in posts:
        if p.narrative_id is None:
            p.narrative_id = -1   # too short / unlabeled

    docs = defaultdict(list)
    for c, l in zip(cleaned, labels):
        docs[int(l)].append(c)
    terms = _class_terms(docs)

    span_h = (max(p.created_at for p in posts) - min(p.created_at for p in posts)).total_seconds() / 3600
    hourly = span_h <= 96

    out = []
    for cid in sorted(set(int(l) for l in labels)) + ([-1] if any(p.narrative_id == -1 for p in posts) else []):
        members = [p for p in posts if p.narrative_id == cid]
        if not members:
            continue
        orig = sorted([p for p in members if not p.shared_from], key=lambda p: -p.engagement) or members
        t = terms.get(cid, [])
        n = Narrative(id=cid, label=" / ".join(t[:3]) if cid != -1 else "unclustered (very short posts)", terms=t)
        if cid != -1:
            sample_texts = [p.text for p in orig[:15]]
            llm = _llm_label(sample_texts, t)
            if llm and _grounded(llm[0], t, sample_texts):
                n.label, n.summary, n.label_source = llm[0], llm[1], "llm"
            elif llm:
                log.info("LLM label %r rejected as ungrounded for cluster %s", llm[0], cid)
        n.post_keys = [p.key for p in members]
        n.volume = len(members)
        n.engagement = sum(p.engagement for p in members)
        n.by_platform = dict(Counter(p.platform for p in members))
        tl = Counter((bucket_of(p.created_at, hourly), p.platform) for p in members)
        n.timeline = [{"bucket": b, "platform": pf, "count": c} for (b, pf), c in sorted(tl.items())]
        n.samples = [{"key": p.key, "text": p.text[:280], "url": p.url, "engagement": p.engagement} for p in orig[:5]]
        out.append(n)
    out.sort(key=lambda n: (n.id == -1, -n.volume))
    return out
