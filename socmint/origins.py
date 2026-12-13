"""Where did each narrative start, and how did it move across platforms?

For every narrative:
  * first_posts     the earliest original posts (patient zero candidates);
  * first_by_platform  first appearance on each platform, in order -> the cross-platform path;
  * bridges         explicit hops: posts on platform A that link to content on platform B
                    (e.g. an X post linking a t.me message), which is stronger evidence than timing;
  * coordinated_share  share of the narrative's first 50 posts that came from flagged groups.
"""
from __future__ import annotations

from collections import defaultdict

from .models import Post

PLATFORM_HOSTS = {"t.me": "telegram", "telegram.me": "telegram", "x.com": "x", "twitter.com": "x",
                  "youtube.com": "youtube", "youtu.be": "youtube", "tiktok.com": "tiktok",
                  "instagram.com": "instagram", "facebook.com": "facebook"}


def _platform_of(url: str) -> str | None:
    for host, pf in PLATFORM_HOSTS.items():
        if f"//{host}" in url or f".{host}" in url:
            return pf
    return None


def trace(posts: list[Post], narratives, groups, first_n: int = 5) -> list[dict]:
    acc_group = {a: g.id for g in groups for a in g.accounts}
    by_nar = defaultdict(list)
    for p in posts:
        by_nar[p.narrative_id].append(p)
    out = []
    for n in narratives:
        ps = sorted(by_nar.get(n.id, []), key=lambda p: p.created_at)
        if not ps:
            continue
        originals = [p for p in ps if not p.shared_from] or ps
        first_posts = [{
            "time": p.created_at.isoformat(), "platform": p.platform, "account": p.account.handle,
            "account_key": p.account.key, "group": acc_group.get(p.account.key), "text": p.text[:200],
            "url": p.url, "engagement": p.engagement} for p in originals[:first_n]]
        first_by_platform = {}
        for p in ps:
            first_by_platform.setdefault(p.platform, {"time": p.created_at.isoformat(), "account": p.account.handle,
                                                      "url": p.url, "group": acc_group.get(p.account.key)})
        path = sorted(first_by_platform.items(), key=lambda kv: kv[1]["time"])
        bridges = defaultdict(lambda: {"count": 0, "first": None, "example": None})
        for p in ps:
            for l in p.outbound_links:
                tgt = _platform_of(l)
                if tgt and tgt != p.platform:
                    b = bridges[f"{tgt}->{p.platform}"]
                    b["count"] += 1
                    if b["first"] is None:
                        b["first"], b["example"] = p.created_at.isoformat(), p.url
        early = ps[:50]
        coord = sum(1 for p in early if p.account.key in acc_group)
        top_pushers = defaultdict(int)
        for p in ps[:100]:
            top_pushers[p.account.handle] += 1
        out.append({
            "narrative_id": n.id, "label": n.label,
            "first_posts": first_posts,
            "path": [{"platform": k, **v} for k, v in path],
            "bridges": [{"hop": k, **v} for k, v in sorted(bridges.items(), key=lambda kv: -kv[1]["count"])],
            "coordinated_share_of_first_50": round(coord / max(1, len(early)), 2),
            "early_amplifiers": sorted(top_pushers.items(), key=lambda kv: -kv[1])[:5],
        })
    return out
