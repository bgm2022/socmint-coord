"""X (Twitter) via the official API v2.

Needs X_BEARER_TOKEN. Basic tier can use /2/tweets/search/recent (last 7 days);
Pro/Enterprise can set X_FULL_ARCHIVE=1 to use /2/tweets/search/all for older ranges.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Iterator

from ..http import PoliteClient, image_hash
from ..models import Account, Post
from .base import Collector, matches_topic

log = logging.getLogger(__name__)
API = "https://api.x.com/2"


def _dt(s: str | None):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


class XCollector(Collector):
    platform = "x"

    def __init__(self, fetch_avatars: bool = True):
        token = os.environ.get("X_BEARER_TOKEN")
        if not token:
            raise RuntimeError("X_BEARER_TOKEN not set")
        full = os.environ.get("X_FULL_ARCHIVE") == "1"
        self.endpoint = f"{API}/tweets/search/{'all' if full else 'recent'}"
        # search/recent: 450 req / 15 min app-auth on paid tiers; stay well under it.
        self.http = PoliteClient("x", rate=1 if full else 300, per=1 if full else 900,
                                 headers={"Authorization": f"Bearer {token}"})
        self.fetch_avatars = fetch_avatars
        self._avatar_cache: dict[str, str] = {}

    def collect(self, topic, since, until, limit=2000) -> Iterator[Post]:
        params = {
            "query": topic,  # retweets are kept on purpose: they are amplification evidence
            "start_time": since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_time": until.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "max_results": 100,
            "tweet.fields": "created_at,public_metrics,referenced_tweets,entities,lang,author_id,attachments",
            "expansions": "author_id,attachments.media_keys,referenced_tweets.id",
            "user.fields": "created_at,profile_image_url,public_metrics,verified,username,name",
            "media.fields": "url,preview_image_url,type,variants",
        }
        n = 0
        while n < limit:
            data = self.http.get_json(self.endpoint, params)
            inc = data.get("includes", {})
            users = {u["id"]: u for u in inc.get("users", [])}
            media = {m["media_key"]: m for m in inc.get("media", [])}
            for t in data.get("data", []):
                u = users.get(t["author_id"], {"id": t["author_id"], "username": t["author_id"]})
                acc = Account(
                    platform="x", account_id=u["id"], handle=u.get("username", ""),
                    display_name=u.get("name", ""), created_at=_dt(u.get("created_at")),
                    followers=u.get("public_metrics", {}).get("followers_count"),
                    profile_image_url=u.get("profile_image_url", ""),
                    profile_image_hash=self._avatar(u.get("profile_image_url", "")),
                    verified=u.get("verified", False),
                )
                photos, videos = [], []
                for mk in t.get("attachments", {}).get("media_keys", []):
                    m = media.get(mk, {})
                    if m.get("type") == "photo":
                        photos.append(m.get("url", ""))
                    elif m.get("type") in ("video", "animated_gif"):
                        v = sorted(m.get("variants", []), key=lambda x: x.get("bit_rate", 0))
                        videos.append(v[-1]["url"] if v else m.get("preview_image_url", ""))
                ref = next((r for r in t.get("referenced_tweets", []) if r["type"] in ("retweeted", "quoted")), None)
                ent = t.get("entities", {})
                pm = t.get("public_metrics", {})
                post = Post(
                    platform="x", post_id=t["id"], account=acc, created_at=_dt(t["created_at"]),
                    text=t.get("text", ""), url=f"https://x.com/{acc.handle}/status/{t['id']}",
                    photos=photos, videos=videos, likes=pm.get("like_count", 0),
                    shares=pm.get("retweet_count", 0) + pm.get("quote_count", 0),
                    replies=pm.get("reply_count", 0), views=pm.get("impression_count"),
                    shared_from=f"x:{ref['id']}" if ref else None,
                    mentions=[f"x:{m['id']}" for m in ent.get("mentions", []) if "id" in m],
                    outbound_links=[l.get("expanded_url", "") for l in ent.get("urls", [])],
                    lang=t.get("lang", ""),
                )
                if matches_topic(post.text, topic) or post.shared_from:
                    n += 1
                    yield post
            nt = data.get("meta", {}).get("next_token")
            if not nt:
                break
            params["next_token"] = nt

    def _avatar(self, url: str) -> str:
        if not (self.fetch_avatars and url):
            return ""
        if url not in self._avatar_cache:
            self._avatar_cache[url] = image_hash(self.http.get_bytes(url))
        return self._avatar_cache[url]
