from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Iterator

from ..models import Post


class Collector(ABC):
    platform: str = ""

    @abstractmethod
    def collect(self, topic: str, since: datetime, until: datetime, limit: int = 2000) -> Iterator[Post]:
        """Yield normalised posts that match `topic` and fall inside [since, until)."""


def matches_topic(text: str, topic: str) -> bool:
    """Client-side guard: platform search is fuzzy, so we re-check every hit.
    A topic of several words matches if all words are present (case-insensitive);
    hashtags match with or without the '#'."""
    t = (text or "").lower()
    words = [w.lstrip("#") for w in topic.lower().split()]
    return all(w in t for w in words)
