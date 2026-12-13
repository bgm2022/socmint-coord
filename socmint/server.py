"""Tiny stdlib web UI for live demos: a form -> run -> report. No extra dependencies."""
from __future__ import annotations

import html
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .pipeline import run

FORM = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>SOCMINT module</title>
<style>body{font:15px -apple-system,Segoe UI,sans-serif;max-width:640px;margin:48px auto;color:#14181f}
label{display:block;margin:14px 0 4px;font-weight:600}input,select{padding:8px;width:100%;border:1px solid #ccd;border-radius:6px}
button{margin-top:18px;padding:10px 18px;background:#2457d6;color:#fff;border:0;border-radius:6px;font-size:15px}
.row{display:flex;gap:12px}.row>div{flex:1}small{color:#667}</style></head><body>
<h1>Coordinated activity &amp; misinformation detection</h1>
<form action="/run"><label>Topic (keyword, hashtag, person, brand or event)</label><input name="topic" value="Acme Bank" required>
<div class="row"><div><label>From</label><input type="date" name="since" value="2026-11-01" required></div>
<div><label>To</label><input type="date" name="until" value="2026-11-08" required></div></div>
<label>Platforms</label><div><label style="display:inline;font-weight:400"><input type="checkbox" name="p" value="x" checked style="width:auto"> X</label>
<label style="display:inline;font-weight:400"><input type="checkbox" name="p" value="telegram" checked style="width:auto"> Telegram</label>
<label style="display:inline;font-weight:400"><input type="checkbox" name="p" value="youtube" checked style="width:auto"> YouTube</label></div>
<label>Mode</label><select name="mode"><option value="live">Live APIs (needs keys in .env)</option><option value="demo">Synthetic scenario with ground truth</option></select>
<button>Run</button></form><p><small>Results are also written to out/ as JSON and CSV.</small></p></body></html>"""


class H(BaseHTTPRequestHandler):
    def _send(self, body: str, code=200, ctype="text/html"):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self._send(FORM)
        if u.path == "/run":
            q = parse_qs(u.query)
            try:
                d = lambda s: datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
                run(q["topic"][0], d(q["since"][0]), d(q["until"][0]), q.get("p", ["x"]), out_dir="out",
                    demo=q.get("mode", ["live"])[0] == "demo")
                return self._send(Path("out/report.html").read_text(encoding="utf-8"))
            except Exception:
                return self._send(f"<pre>{html.escape(traceback.format_exc())}</pre>", 500)
        for name, ctype in (("results.json", "application/json"), ("posts.csv", "text/csv"), ("groups.csv", "text/csv")):
            if u.path == f"/{name}" and Path(f"out/{name}").exists():
                return self._send(Path(f"out/{name}").read_text(encoding="utf-8"), ctype=ctype)
        self._send("not found", 404, "text/plain")


def serve(port=8765):
    print(f"Open http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
