"""CLI.

  python -m socmint run --topic "Acme Bank" --since 2026-11-01 --until 2026-11-08 --platforms x,telegram,youtube
  python -m socmint run --topic "#AcmeBankCollapse" --since ... --until ... --demo
  python -m socmint run --topic "Acme Bank" --since ... --until ... --input collected.jsonl
  python -m socmint serve            # small web form for live demos
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone

from .pipeline import run


def _date(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="socmint", description="Coordinated activity & misinformation detection")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--topic", required=True)
    r.add_argument("--since", required=True, type=_date)
    r.add_argument("--until", required=True, type=_date)
    r.add_argument("--platforms", default="x,telegram,youtube")
    r.add_argument("--out", default="out")
    r.add_argument("--demo", action="store_true", help="synthetic scenario with ground truth (no API keys)")
    r.add_argument("--input", help="analyse posts from a JSON/JSONL/CSV file instead of collecting")
    r.add_argument("--limit", type=int, default=3000, help="max posts per platform")
    r.add_argument("--k", type=int, help="force number of narratives")
    r.add_argument("--tg-channels", default="", help="comma-separated Telegram seed channels")
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8765)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    if a.cmd == "serve":
        from .server import serve
        serve(a.port)
        return
    res = run(a.topic, a.since, a.until, [p.strip() for p in a.platforms.split(",") if p.strip()],
              out_dir=a.out, demo=a.demo, input_path=a.input, limit=a.limit, k=a.k,
              tg_channels=[c for c in a.tg_channels.split(",") if c])
    m = res["meta"]
    print(f"{m['post_count']} posts, {m['account_count']} accounts, {len(res['narratives'])} narratives, "
          f"{len(res['groups'])} coordinated groups -> {a.out}/report.html")
    for g in res["groups"]:
        print(f"  {g['id']} [{g['confidence']}] {len(g['accounts'])} accts {g['platforms']}: {g['reasons'][0]}")
    if "evaluation" in res:
        e = res["evaluation"]
        print(f"evaluation: precision={e['precision']} recall={e['recall']} f1={e['f1']} "
              f"FP={len(e['false_positives'])} FN={len(e['false_negatives'])}")
    if m["collector_errors"]:
        print("collector errors:", json.dumps(m["collector_errors"]), file=sys.stderr)


if __name__ == "__main__":
    main()
