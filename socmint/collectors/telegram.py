"""Telegram via the MTProto user API (Telethon).

Needs TG_API_ID / TG_API_HASH from https://my.telegram.org and a one-time login
(session file is reused afterwards). Two discovery modes run together:
  * global search (messages.SearchGlobal) over public channels/supergroups, and
  * targeted search inside a seed list of channels (TG_CHANNELS="chan1,chan2" or --tg-channels).
Forwards are recorded in `shared_from`, which is the strongest amplification signal on Telegram.
FloodWaitError is handled by sleeping exactly the number of seconds Telegram asks for.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import timezone
from typing import Iterator

from ..http import image_hash
from ..models import Account, Post
from .base import Collector, matches_topic

log = logging.getLogger(__name__)


class TelegramCollector(Collector):
    platform = "telegram"

    def __init__(self, channels: list[str] | None = None, session: str = "socmint"):
        try:
            import telethon  # noqa: F401
        except ImportError as e:
            raise RuntimeError("pip install telethon to enable Telegram") from e
        self.api_id = int(os.environ["TG_API_ID"])
        self.api_hash = os.environ["TG_API_HASH"]
        env = [c.strip() for c in os.environ.get("TG_CHANNELS", "").split(",") if c.strip()]
        self.channels = (channels or []) + env
        self.session = session

    def collect(self, topic, since, until, limit=2000) -> Iterator[Post]:
        return iter(asyncio.run(self._collect(topic, since, until, limit)))

    async def _collect(self, topic, since, until, limit):
        from telethon import TelegramClient, errors, functions, types

        posts: list[Post] = []
        accounts: dict[int, Account] = {}
        since, until = since.astimezone(timezone.utc), until.astimezone(timezone.utc)

        async with TelegramClient(self.session, self.api_id, self.api_hash) as client:
            async def account_for(entity) -> Account:
                if entity.id in accounts:
                    return accounts[entity.id]
                photo = b""
                try:
                    photo = await client.download_profile_photo(entity, file=bytes) or b""
                except Exception:
                    pass
                handle = getattr(entity, "username", None) or str(entity.id)
                acc = Account(
                    platform="telegram", account_id=str(entity.id), handle=handle,
                    display_name=getattr(entity, "title", None) or " ".join(
                        filter(None, [getattr(entity, "first_name", ""), getattr(entity, "last_name", "")])),
                    created_at=getattr(entity, "date", None),  # channel creation date (users don't expose one)
                    followers=getattr(entity, "participants_count", None),
                    profile_image_hash=image_hash(photo),
                )
                accounts[entity.id] = acc
                return acc

            async def to_post(msg, chat) -> Post | None:
                if not msg.message or not (since <= msg.date < until):
                    return None
                if not matches_topic(msg.message, topic):
                    return None
                sender = chat
                if msg.sender_id and getattr(chat, "megagroup", False):
                    try:
                        sender = await msg.get_sender() or chat
                    except Exception:
                        pass
                acc = await account_for(sender)
                handle = getattr(chat, "username", None)
                fwd = None
                if msg.fwd_from and msg.fwd_from.from_id is not None:
                    pid = getattr(msg.fwd_from.from_id, "channel_id", None) or getattr(msg.fwd_from.from_id, "user_id", None)
                    fwd = f"telegram:{pid}/{msg.fwd_from.channel_post}" if msg.fwd_from.channel_post else f"telegram-account:{pid}"
                photos = ["telegram-photo"] if isinstance(msg.media, types.MessageMediaPhoto) else []
                videos = ["telegram-video"] if getattr(msg, "video", None) else []
                return Post(
                    platform="telegram", post_id=f"{chat.id}/{msg.id}", account=acc, created_at=msg.date,
                    text=msg.message, url=f"https://t.me/{handle}/{msg.id}" if handle else f"tg://chat/{chat.id}/{msg.id}",
                    photos=photos, videos=videos, views=msg.views,
                    shares=msg.forwards or 0,
                    replies=(msg.replies.replies if msg.replies else 0),
                    likes=sum(r.count for r in msg.reactions.results) if msg.reactions else 0,
                    shared_from=fwd,
                )

            async def guarded(coro):
                while True:
                    try:
                        return await coro()
                    except errors.FloodWaitError as e:
                        log.warning("Telegram FloodWait %ss", e.seconds)
                        await asyncio.sleep(e.seconds + 1)

            # 1) global search
            offset_rate, offset_peer, offset_id = 0, types.InputPeerEmpty(), 0
            while len(posts) < limit:
                res = await guarded(lambda: client(functions.messages.SearchGlobalRequest(
                    q=topic, filter=types.InputMessagesFilterEmpty(), min_date=since, max_date=until,
                    offset_rate=offset_rate, offset_peer=offset_peer, offset_id=offset_id, limit=100)))
                if not res.messages:
                    break
                chats = {c.id: c for c in res.chats}
                users = {u.id: u for u in res.users}
                for m in res.messages:
                    pid = getattr(m.peer_id, "channel_id", None) or getattr(m.peer_id, "user_id", None)
                    chat = chats.get(pid) or users.get(pid)
                    if chat is not None:
                        p = await to_post(m, chat)
                        if p:
                            posts.append(p)
                last = res.messages[-1]
                offset_rate = getattr(res, "next_rate", 0) or 0
                offset_id = last.id
                offset_peer = await client.get_input_entity(last.peer_id)
                if len(res.messages) < 100:
                    break
                await asyncio.sleep(1.0)

            # 2) seed channels
            for ch in self.channels:
                try:
                    entity = await client.get_entity(ch)
                except Exception as e:
                    log.warning("Telegram: cannot resolve %s: %s", ch, e)
                    continue
                async for m in client.iter_messages(entity, search=topic, offset_date=until, limit=limit):
                    if m.date < since:
                        break
                    p = await to_post(m, entity)
                    if p:
                        posts.append(p)

        seen, out = set(), []
        for p in posts:
            if p.key not in seen:
                seen.add(p.key)
                out.append(p)
        return out[:limit]
