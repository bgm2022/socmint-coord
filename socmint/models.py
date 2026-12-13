"""Common data model shared by every collector and analysis step.

Every platform is normalised into the same two records so the analysis code never
needs to know where a post came from.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional


@dataclass
class Account:
    platform: str
    account_id: str
    handle: str
    display_name: str = ""
    created_at: Optional[datetime] = None
    followers: Optional[int] = None
    profile_image_url: str = ""
    profile_image_hash: str = ""   # perceptual (aHash) or sha1 of the image bytes
    verified: bool = False

    @property
    def key(self) -> str:
        return f"{self.platform}:{self.account_id}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["created_at"] = self.created_at.isoformat() if self.created_at else None
        d["key"] = self.key
        return d


@dataclass
class Post:
    platform: str
    post_id: str
    account: Account
    created_at: datetime
    text: str
    url: str
    photos: list[str] = field(default_factory=list)
    videos: list[str] = field(default_factory=list)
    likes: int = 0
    shares: int = 0          # retweets / forwards / reposts
    replies: int = 0
    views: Optional[int] = None
    # If this post is a share/forward/quote of another post, its key ("platform:post_id")
    shared_from: Optional[str] = None
    # Accounts this post mentions or replies to (account keys)
    mentions: list[str] = field(default_factory=list)
    outbound_links: list[str] = field(default_factory=list)
    lang: str = ""
    # Filled in by the pipeline
    narrative_id: Optional[int] = None

    @property
    def key(self) -> str:
        return f"{self.platform}:{self.post_id}"

    @property
    def engagement(self) -> int:
        return (self.likes or 0) + (self.shares or 0) + (self.replies or 0)

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "platform": self.platform,
            "post_id": self.post_id,
            "account_key": self.account.key,
            "account_handle": self.account.handle,
            "created_at": self.created_at.isoformat(),
            "text": self.text,
            "url": self.url,
            "photos": self.photos,
            "videos": self.videos,
            "likes": self.likes,
            "shares": self.shares,
            "replies": self.replies,
            "views": self.views,
            "engagement": self.engagement,
            "shared_from": self.shared_from,
            "mentions": self.mentions,
            "outbound_links": self.outbound_links,
            "lang": self.lang,
            "narrative_id": self.narrative_id,
        }
