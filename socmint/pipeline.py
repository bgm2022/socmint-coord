"""End-to-end run: collect -> narratives -> coordination -> origins -> export -> report."""
from __future__ import annotations

import csv
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from .collectors import DemoCollector, get_collector
from .coordination import detect
from .evaluate import evaluate
from .models import Account, Post
from .narratives import find_narratives
from .origins import trace
from .report import render_html

log = logging.getLogger(__name__)


def _dt(s):
    if isinstance(s, datetime):
        return s
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def load_posts(path: str) -> list[Post]:
    """Load posts collected elsewhere (JSON list / JSONL / CSV). Minimum columns:
    platform, post_id, account_id (or account_handle), created_at, text, url."""
    p = Path(path)
    if p.suffix == ".csv":
        rows = list(csv.DictReader(p.open(encoding="utf-8")))
    elif p.suffix == ".jsonl":
        rows = [json.loads(l) for l in p.open(encoding="utf-8") if l.strip()]
    else:
        data = json.loads(p.read_text(encoding="utf-8"))
        rows = data["posts"] if isinstance(data, dict) else data
    accounts = {}
    if isinstance(data := (json.loads(p.read_text()) if p.suffix == ".json" else None), dict):
        for a in data.get("accounts", []):
            accounts[a["key"]] = a
    out = []
    for r in rows:
        akey = r.get("account_key") or f"{r['platform']}:{r.get('account_id') or r.get('account_handle')}"
        ad = accounts.get(akey, {})
        acc = Account(platform=r["platform"], account_id=akey.split(":", 1)[1],
                      handle=r.get("account_handle") or ad.get("handle") or akey.split(":", 1)[1],
                      display_name=ad.get("display_name", ""),
                      created_at=_dt(ad["created_at"]) if ad.get("created_at") else (
                          _dt(r["account_created_at"]) if r.get("account_created_at") else None),
                      followers=ad.get("followers"), profile_image_url=ad.get("profile_image_url", ""),
                      profile_image_hash=ad.get("profile_image_hash") or r.get("profile_image_hash", ""))
        listy = lambda v: v if isinstance(v, list) else [x for x in str(v or "").split("|") if x]
        out.append(Post(platform=r["platform"], post_id=str(r["post_id"]), account=acc,
                        created_at=_dt(r["created_at"]), text=r.get("text", ""), url=r.get("url", ""),
                        photos=listy(r.get("photos")), videos=listy(r.get("videos")),
                        likes=int(r.get("likes") or 0), shares=int(r.get("shares") or 0),
                        replies=int(r.get("replies") or 0),
                        views=int(r["views"]) if str(r.get("views") or "").isdigit() else None,
                        shared_from=r.get("shared_from") or None, mentions=listy(r.get("mentions")),
                        outbound_links=listy(r.get("outbound_links"))))
    return out


def run(topic: str, since: datetime, until: datetime, platforms: list[str], out_dir: str = "out",
        demo: bool = False, input_path: str | None = None, limit: int = 3000, tg_channels=None,
        k: int | None = None) -> dict:
    since, until = _dt(since), _dt(until)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    errors = {}

    posts: list[Post] = []
    if input_path:
        posts = [p for p in load_posts(input_path) if since <= p.created_at < until and p.platform in platforms]
    else:
        for pf in platforms:
            try:
                c = get_collector(pf, demo=demo, tg_channels=tg_channels)
                got = list(c.collect(topic, since, until, limit=limit))
                log.info("%s: %d posts", pf, len(got))
                posts += got
            except Exception as e:
                log.error("%s collector failed: %s", pf, e)
                errors[pf] = str(e)

    narratives = find_narratives(posts, topic, k=k)
    groups = detect(posts)
    origins = trace(posts, narratives, groups)

    accounts = {p.account.key: p.account for p in posts}
    acc_group = {a: g.id for g in groups for a in g.accounts}
    result = {
        "meta": {"topic": topic, "since": since.isoformat(), "until": until.isoformat(), "platforms": platforms,
                 "mode": "demo (synthetic)" if demo else ("file" if input_path else "live"),
                 "generated_at": datetime.now(timezone.utc).isoformat(), "collector_errors": errors,
                 "post_count": len(posts), "account_count": len(accounts)},
        "narratives": [n.to_dict() for n in narratives],
        "groups": [g.to_dict() for g in groups],
        "origins": origins,
        "accounts": [{**a.to_dict(), "group": acc_group.get(k)} for k, a in accounts.items()],
        "posts": [p.to_dict() for p in posts],
    }
    if demo:
        gt = DemoCollector.ground_truth(topic, since, until)
        result["evaluation"] = evaluate(groups, gt, set(accounts))

    (out / "results.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    _csv(out / "posts.csv", result["posts"])
    _csv(out / "accounts.csv", result["accounts"])
    _csv(out / "narratives.csv", [{k: v for k, v in n.items() if k not in ("post_keys", "timeline", "samples")}
                                  for n in result["narratives"]])
    _csv(out / "narrative_timeline.csv", [{"narrative_id": n["id"], "label": n["label"], **t}
                                          for n in result["narratives"] for t in n["timeline"]])
    _csv(out / "groups.csv", [{k: v for k, v in g.items() if k != "evidence"} for g in result["groups"]])
    _csv(out / "group_members.csv", [{"group": g["id"], "account_key": a, "handle": accounts[a].handle,
                                      "platform": accounts[a].platform,
                                      "created_at": accounts[a].created_at.isoformat() if accounts[a].created_at else ""}
                                     for g in result["groups"] for a in g["accounts"]])
    _csv(out / "origins.csv", [{"narrative_id": o["narrative_id"], "label": o["label"], "rank": i + 1, **fp}
                               for o in result["origins"] for i, fp in enumerate(o["first_posts"])])
    (out / "report.html").write_text(render_html(result), encoding="utf-8")
    return result


def _csv(path: Path, rows: list[dict]):
    if not rows:
        path.write_text("")
        return
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (list, dict)) else v)
                        for k, v in r.items()})
