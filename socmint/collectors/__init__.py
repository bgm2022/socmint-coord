from .base import Collector, matches_topic
from .demo import DemoCollector


def get_collector(platform: str, demo: bool = False, **kw) -> Collector:
    if demo:
        return DemoCollector(platform)
    if platform == "x":
        from .x import XCollector
        return XCollector()
    if platform == "youtube":
        from .youtube import YouTubeCollector
        return YouTubeCollector()
    if platform == "telegram":
        from .telegram import TelegramCollector
        return TelegramCollector(channels=kw.get("tg_channels"))
    raise ValueError(f"Unsupported platform: {platform} (supported: x, youtube, telegram)")


__all__ = ["Collector", "DemoCollector", "get_collector", "matches_topic"]
