"""Coordinated-activity detection.

We build an account-to-account graph in which every edge carries *evidence*: which signals
connect the two accounts, how often, and example posts. Groups are communities in that graph.

Signals (each one alone is weak; groups are only reported when the evidence stacks up):

  near_duplicate_text  different accounts post near-identical text (char 4-gram TF-IDF cosine
                       >= 0.80). Retweets/forwards are excluded here: copying via the share
                       button is normal behaviour, copy-pasting is not.
  synchronized_posting the same pair posts about the same narrative within `sync_window`
                       seconds on >= `min_sync_events` separate occasions.
  co_amplification     the same pair shares the same source posts within 10 minutes of each other,
                       or repeatedly shares each other (>= 2 times).
  shared_rare_link     both post the same URL that few accounts in the data set post.
  reused_profile_photo identical / near-identical avatar hash (aHash Hamming <= 4). Default or
                       blank avatars (shared by many accounts) are ignored.
  creation_burst       both accounts were created inside the same short window together with
                       several others. Only used to *strengthen* an edge that already exists.

Edge score = sum of signal weights. An edge is kept if it has >= 2 distinct signal types, or
a single strong signal repeated (near-duplicates >= 3 or synchronized >= 3).
"""
from __future__ import annotations

import itertools
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

import networkx as nx
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.neighbors import NearestNeighbors

from .models import Account, Post

WEIGHTS = {
    "near_duplicate_text": 2.0,
    "synchronized_posting": 1.5,
    "co_amplification": 1.5,
    "shared_rare_link": 1.0,
    "reused_profile_photo": 2.0,
    "creation_burst": 0.75,
    "reply_burst": 1.5,
}
REASONS = {
    "near_duplicate_text": "post the same or near-identical text",
    "synchronized_posting": "post about the same narrative within minutes of each other, repeatedly",
    "co_amplification": "amplify the same posts / each other within minutes",
    "shared_rare_link": "push the same uncommon link",
    "reused_profile_photo": "use the same profile photo",
    "creation_burst": "accounts created within the same short window",
    "reply_burst": "pile onto the same post (comments/replies) within the same few minutes",
}
URL_RE = re.compile(r"https?://\S+")


@dataclass
class Group:
    id: str
    accounts: list[str]
    platforms: dict
    signals: dict              # signal -> number of supporting account pairs
    reasons: list[str]
    score: float
    confidence: str
    density: float
    narratives: dict           # narrative id -> post count
    first_seen: str
    last_seen: str
    post_count: int
    evidence: list = field(default_factory=list)  # [{"signal", "a", "b", "detail", "posts": [urls]}]

    def to_dict(self):
        return self.__dict__.copy()


class _Edges:
    def __init__(self):
        self.d = defaultdict(lambda: {"signals": Counter(), "evidence": []})

    def add(self, a: str, b: str, signal: str, detail: str = "", posts=(), n: int = 1):
        if a == b:
            return
        k = tuple(sorted((a, b)))
        e = self.d[k]
        e["signals"][signal] += n
        if len(e["evidence"]) < 6:
            e["evidence"].append({"signal": signal, "detail": detail, "posts": list(posts)[:3]})


def _hamming(a: str, b: str) -> int:
    if not (a.startswith("a") and b.startswith("a")):
        return 0 if a == b else 64
    return bin(int(a[1:], 16) ^ int(b[1:], 16)).count("1")


def detect(posts: list[Post], sync_window: int = 300, min_sync_events: int = 2,
           dup_threshold: float = 0.80, min_group: int = 3, min_signal_types: int = 2) -> list[Group]:
    accounts: dict[str, Account] = {}
    by_account: dict[str, list[Post]] = defaultdict(list)
    for p in posts:
        accounts[p.account.key] = p.account
        by_account[p.account.key].append(p)
    by_key = {p.key: p for p in posts}
    E = _Edges()

    # 1. near-duplicate text (original posts only)
    orig = [p for p in posts if not p.shared_from and len((p.text or "").split()) >= 6]
    if len(orig) > 1:
        texts = [re.sub(r"\s+", " ", URL_RE.sub("", p.text.lower())).strip() for p in orig]
        X = TfidfVectorizer(analyzer="char_wb", ngram_range=(4, 4), sublinear_tf=True).fit_transform(texts)
        nn = NearestNeighbors(metric="cosine", radius=1 - dup_threshold).fit(X)
        dist, idx = nn.radius_neighbors(X, sort_results=True)
        pair_hits = defaultdict(list)
        for i, (ds, js) in enumerate(zip(dist, idx)):
            for d, j in zip(ds, js):
                if j <= i:
                    continue
                a, b = orig[i], orig[j]
                if a.account.key == b.account.key:
                    continue
                # identical text posted far apart by unrelated accounts (e.g. a quoted headline)
                # counts only if within 6 hours
                if abs((a.created_at - b.created_at).total_seconds()) > 6 * 3600:
                    continue
                pair_hits[tuple(sorted((a.account.key, b.account.key)))].append((i, j, 1 - d))
        # Ignore texts that half the population posts (a headline everyone quotes)
        text_pop = Counter(t[:80] for t in texts)
        for (ka, kb), hits in pair_hits.items():
            hits = [h for h in hits if text_pop[texts[h[0]][:80]] < 25]
            if hits:
                i, j, s = hits[0]
                a, b = orig[i], orig[j]
                E.add(ka, kb, "near_duplicate_text", f"{len(hits)} near-identical post pair(s), similarity {s:.2f}",
                      [a.url, b.url], n=len(hits))

    # 2. synchronized posting on the same narrative
    by_nar = defaultdict(list)
    for p in posts:
        if p.narrative_id is not None and p.narrative_id >= 0:
            by_nar[p.narrative_id].append(p)
    sync = Counter()
    sync_ex = {}
    sync_first = {}
    for nid, ps in by_nar.items():
        ps.sort(key=lambda p: p.created_at)
        j0 = 0
        for i, p in enumerate(ps):
            while (p.created_at - ps[j0].created_at).total_seconds() > sync_window:
                j0 += 1
            for q in ps[j0:i]:
                if q.account.key != p.account.key:
                    k = tuple(sorted((p.account.key, q.account.key)))
                    # count distinct 'occasions' at the window granularity
                    occ = (nid, int(p.created_at.timestamp() // (sync_window * 4)))
                    if (k, occ) not in sync_ex:
                        sync_ex[(k, occ)] = True
                        sync_first.setdefault(k, (q.url, p.url))
                        sync[k] += 1
    for k, c in sync.items():
        if c >= min_sync_events:
            E.add(*k, "synchronized_posting", f"{c} separate bursts within {sync_window // 60} min",
                  sync_first[k], n=c)

    # 3. co-amplification
    shares_of = defaultdict(list)
    for p in posts:
        if p.shared_from:
            shares_of[p.shared_from].append(p)
    co_amp = Counter()
    co_ex = {}
    for src, ss in shares_of.items():
        if len(ss) > 60:          # viral organic share wave: too many sharers to mean anything pairwise
            continue
        ss.sort(key=lambda p: p.created_at)
        for x, y in itertools.combinations(ss, 2):
            if x.account.key != y.account.key and abs((x.created_at - y.created_at).total_seconds()) <= 600:
                k = tuple(sorted((x.account.key, y.account.key)))
                co_amp[k] += 1
                co_ex.setdefault(k, (x.url, y.url))
    direct = Counter()
    fast = Counter()
    for p in posts:
        if p.shared_from in by_key:
            src = by_key[p.shared_from]
            if src.account.key != p.account.key:
                k = tuple(sorted((src.account.key, p.account.key)))
                direct[k] += 1
                if (p.created_at - src.created_at).total_seconds() <= 600 and len(shares_of[src.key]) <= 60:
                    fast[k] += 1
    for k in set(co_amp) | set(direct):
        c, d = co_amp.get(k, 0), direct.get(k, 0)
        if c >= 2 or d >= 2 or fast.get(k, 0) >= 1:
            E.add(*k, "co_amplification", f"{c} co-shares within 10 min, {d} direct shares of each other",
                  co_ex.get(k, ()), n=c + d)

    # 3b. reply / comment bursts: >= 5 distinct accounts hit the same target within 15 minutes
    replies_to = defaultdict(list)
    for p in posts:
        for t in p.mentions:
            replies_to[t].append(p)
    for tgt, rs in replies_to.items():
        if len({r.account.key for r in rs}) > 60:
            continue
        rs.sort(key=lambda p: p.created_at)
        j0 = 0
        in_burst = {}
        for i, r in enumerate(rs):
            while (r.created_at - rs[j0].created_at).total_seconds() > 900:
                j0 += 1
            window = rs[j0:i + 1]
            if len({w.account.key for w in window}) >= 5:
                in_burst.update({w.key: w for w in window})
        ib = sorted(in_burst.values(), key=lambda p: p.created_at)
        for x, y in itertools.combinations(ib, 2):
            if x.account.key != y.account.key and abs((x.created_at - y.created_at).total_seconds()) <= 900:
                E.add(x.account.key, y.account.key, "reply_burst", f"both replied to {tgt} within 15 min",
                      [x.url, y.url])

    # 4. shared rare links
    link_users = defaultdict(set)
    link_posts = defaultdict(list)
    for p in posts:
        if p.shared_from:
            continue
        for l in set(p.outbound_links or URL_RE.findall(p.text or "")):
            link_users[l].add(p.account.key)
            link_posts[l].append(p.url)
    n_acc = max(1, len(accounts))
    for l, users in link_users.items():
        if 2 <= len(users) <= max(15, 0.05 * n_acc):
            for a, b in itertools.combinations(sorted(users), 2):
                E.add(a, b, "shared_rare_link", l, link_posts[l][:2])

    # 5. reused profile photos (skip default avatars)
    hashes = defaultdict(list)
    for k, a in accounts.items():
        if a.profile_image_hash:
            hashes[a.profile_image_hash].append(k)
    hash_keys = [h for h, ks in hashes.items() if len(ks) <= max(10, 0.02 * n_acc)]
    for i, h1 in enumerate(hash_keys):
        for h2 in hash_keys[i:]:
            if h1 == h2:
                group = hashes[h1]
                pairs = itertools.combinations(group, 2)
            elif _hamming(h1, h2) <= 4:
                pairs = itertools.product(hashes[h1], hashes[h2])
            else:
                continue
            for a, b in pairs:
                E.add(a, b, "reused_profile_photo", f"avatar hash {h1}",
                      [accounts[a].profile_image_url, accounts[b].profile_image_url])

    # 6. creation bursts (only strengthen existing edges)
    created = sorted((a.created_at, k) for k, a in accounts.items() if a.created_at)
    burst_members = set()
    window = timedelta(hours=72)
    j = 0
    for i in range(len(created)):
        while created[i][0] - created[j][0] > window:
            j += 1
        if i - j + 1 >= 5:
            burst_members.update(k for _, k in created[j:i + 1])
    if len(burst_members) < 0.3 * n_acc:   # if a third of accounts are "bursty" the signal is meaningless
        for k in list(E.d):
            if k[0] in burst_members and k[1] in burst_members:
                ca, cb = accounts[k[0]].created_at, accounts[k[1]].created_at
                if abs((ca - cb).total_seconds()) <= window.total_seconds():
                    E.add(*k, "creation_burst", f"created {ca:%Y-%m-%d} and {cb:%Y-%m-%d}")

    # ---- build graph from qualifying edges ----
    G = nx.Graph()
    for (a, b), e in E.d.items():
        sig = e["signals"]
        types = [s for s in sig if s != "creation_burst"]
        strong = sig.get("near_duplicate_text", 0) >= 3 or sig.get("synchronized_posting", 0) >= 3
        if (len(set(sig)) >= min_signal_types and types) or strong:
            score = sum(WEIGHTS[s] * min(c, 5) ** 0.5 for s, c in sig.items())
            G.add_edge(a, b, weight=score, signals=sig, evidence=e["evidence"])

    groups = []
    comms = nx.community.louvain_communities(G, weight="weight", seed=0, resolution=0.8) if G.number_of_edges() else []
    for i, members in enumerate(sorted(comms, key=len, reverse=True)):
        if len(members) < min_group:
            continue
        sub = G.subgraph(members)
        sig = Counter()
        evidence = []
        for a, b, d in sub.edges(data=True):
            for s in d["signals"]:
                sig[s] += 1
            for ev in d["evidence"][:2]:
                if len(evidence) < 12:
                    evidence.append({**ev, "a": accounts[a].handle, "b": accounts[b].handle})
        gposts = [p for m in members for p in by_account[m]]
        score = sum(d["weight"] for *_, d in sub.edges(data=True)) / max(1, len(members))
        n_types = len([s for s in sig if s != "creation_burst"])
        density = nx.density(sub)
        conf = "high" if n_types >= 3 and density >= 0.3 else "medium" if n_types >= 2 else "low"
        groups.append(Group(
            id=f"G{i + 1}",
            accounts=sorted(members),
            platforms=dict(Counter(accounts[m].platform for m in members)),
            signals=dict(sig.most_common()),
            reasons=[f"{REASONS[s]} ({c} account pairs)" for s, c in
                     sorted(sig.items(), key=lambda kv: (kv[0] == "creation_burst", -WEIGHTS[kv[0]] * kv[1]))],
            score=round(score, 2), confidence=conf, density=round(density, 2),
            narratives=dict(Counter(p.narrative_id for p in gposts).most_common()),
            first_seen=min(p.created_at for p in gposts).isoformat() if gposts else "",
            last_seen=max(p.created_at for p in gposts).isoformat() if gposts else "",
            post_count=len(gposts), evidence=evidence,
        ))
    # Re-number so G1 is the strongest
    groups.sort(key=lambda g: (-{"high": 2, "medium": 1, "low": 0}[g.confidence], -g.score * len(g.accounts)))
    for i, g in enumerate(groups):
        g.id = f"G{i + 1}"
    return groups
