"""YouTube via the official Data API v3 (needs YOUTUBE_API_KEY).

Quota (default 10,000 units/day): search.list = 100 units, videos/channels/commentThreads.list = 1.
We therefore page search sparingly and batch video and channel lookups 50 ids at a time.
Videos AND their top-level comments are collected: comment sections are where
coordinated reply campaigns usually show up on YouTube.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Iterator

from ..http import PoliteClient, image_hash
from ..models import Account, Post
from .base import Collector, matches_topic

API = "https://www.googleapis.com/youtube/v3"


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


class YouTubeCollector(Collector):
    platform = "youtube"

    def __init__(self, comments_per_video: int = 100, max_search_pages: int = 4):
        self.key = os.environ.get("YOUTUBE_API_KEY")
        if not self.key:
            raise RuntimeError("YOUTUBE_API_KEY not set")
        self.http = PoliteClient("youtube", rate=5, per=1)
        self.comments_per_video = comments_per_video
        self.max_search_pages = max_search_pages
        self._channels: dict[str, Account] = {}

    def _get(self, path, **params):
        params["key"] = self.key
        return self.http.get_json(f"{API}/{path}", params)

    def _load_channels(self, ids):
        need = [i for i in set(ids) if i and i not in self._channels]
        for i in range(0, len(need), 50):
            data = self._get("channels", part="snippet,statistics", id=",".join(need[i:i + 50]))
            for c in data.get("items", []):
                sn = c["snippet"]
                thumb = sn.get("thumbnails", {}).get("default", {}).get("url", "")
                self._channels[c["id"]] = Account(
                    platform="youtube", account_id=c["id"], handle=sn.get("customUrl", c["id"]),
                    display_name=sn.get("title", ""), created_at=_dt(sn.get("publishedAt")),
                    followers=int(c.get("statistics", {}).get("subscriberCount", 0) or 0),
                    profile_image_url=thumb, profile_image_hash=image_hash(self.http.get_bytes(thumb)) if thumb else "",
                )

    def _acct(self, cid, name=""):
        return self._channels.get(cid) or Account(platform="youtube", account_id=cid, handle=cid, display_name=name)

    def collect(self, topic, since, until, limit=2000) -> Iterator[Post]:
        video_ids, page = [], None
        for _ in range(self.max_search_pages):
            params = dict(part="id", q=topic, type="video", maxResults=50, order="date",
                          publishedAfter=since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                          publishedBefore=until.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
            if page:
                params["pageToken"] = page
            data = self._get("search", **params)
            video_ids += [it["id"]["videoId"] for it in data.get("items", [])]
            page = data.get("nextPageToken")
            if not page:
                break

        n = 0
        for i in range(0, len(video_ids), 50):
            vids = self._get("videos", part="snippet,statistics", id=",".join(video_ids[i:i + 50])).get("items", [])
            self._load_channels([v["snippet"]["channelId"] for v in vids])
            for v in vids:
                sn, st = v["snippet"], v.get("statistics", {})
                text = f"{sn.get('title', '')}\n{sn.get('description', '')}"
                yield Post(
                    platform="youtube", post_id=v["id"], account=self._acct(sn["channelId"], sn.get("channelTitle", "")),
                    created_at=_dt(sn["publishedAt"]), text=text, url=f"https://www.youtube.com/watch?v={v['id']}",
                    photos=[sn.get("thumbnails", {}).get("high", {}).get("url", "")],
                    videos=[f"https://www.youtube.com/watch?v={v['id']}"],
                    likes=int(st.get("likeCount", 0) or 0), replies=int(st.get("commentCount", 0) or 0),
                    views=int(st.get("viewCount", 0) or 0), lang=sn.get("defaultAudioLanguage", ""),
                )
                n += 1
                if self.comments_per_video:
                    for c in self._comments(v["id"], topic, since, until):
                        n += 1
                        yield c
                if n >= limit:
                    return

    def _comments(self, video_id, topic, since, until):
        try:
            data = self._get("commentThreads", part="snippet", videoId=video_id,
                             maxResults=min(100, self.comments_per_video), order="time", textFormat="plainText")
        except PermissionError:   # comments disabled
            return
        items = data.get("items", [])
        self._load_channels([it["snippet"]["topLevelComment"]["snippet"].get("authorChannelId", {}).get("value")
                             for it in items])
        for it in items:
            c = it["snippet"]["topLevelComment"]
            s = c["snippet"]
            ts = _dt(s["publishedAt"])
            if not (since <= ts < until):
                continue
            cid = s.get("authorChannelId", {}).get("value", "")
            yield Post(
                platform="youtube", post_id=c["id"], account=self._acct(cid, s.get("authorDisplayName", "")),
                created_at=ts, text=s.get("textDisplay", ""),
                url=f"https://www.youtube.com/watch?v={video_id}&lc={c['id']}",
                likes=int(s.get("likeCount", 0) or 0), replies=int(it["snippet"].get("totalReplyCount", 0) or 0),
                shared_from=None, mentions=[f"youtube:{video_id}"],
            )
