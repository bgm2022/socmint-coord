"""Synthetic scenario generator with planted ground truth.

Used for (a) offline demos when no API keys are available and (b) measuring precision
and recall of the coordination detector, since real data has no ground truth.

The scenario is parameterised by the topic string, so any topic typed in the demo
produces a coherent story. It contains:

  * organic chatter (complaints, news, jokes), including organic retweet waves of a
    news post -- a deliberate trap for naive "same text at the same time" detectors;
  * G1  X copy-paste network: fresh accounts, shared avatars, near-identical text in bursts;
  * G2  Telegram forward ring: channels that repost each other's posts within minutes;
  * G3  YouTube comment brigade: near-identical comments on one video in a 15-minute window;
  * G4  crypto-scam spam on X: reused avatar + identical link;
  * G5  "slow" paraphrasing network: rewords the message and spaces posts out over hours
        (built to be hard -- this is where false negatives are expected).
"""
from __future__ import annotations

import hashlib
import random
from datetime import datetime, timedelta, timezone
from typing import Iterator

from ..models import Account, Post
from .base import Collector

FIRST = ["amir", "sara", "li", "omar", "fatima", "john", "priya", "chen", "maria", "yusuf", "aisha", "dev",
         "noor", "ravi", "elena", "karim", "zara", "tom", "mei", "hassan", "lucas", "anya", "khalid", "nina"]
LAST = ["k", "m", "_dxb", "_uk", "88", "_real", "_news", "2024", "_ae", "x", "_official", "_in", "77", "_qa"]


def _h(s: str) -> str:
    return "a" + hashlib.md5(s.encode()).hexdigest()[:16]


class DemoCollector(Collector):
    """Produces the same deterministic world for every platform; `platform` filters it."""

    _cache: dict = {}

    def __init__(self, platform: str, seed: int = 7):
        self.platform = platform
        self.seed = seed

    def collect(self, topic, since, until, limit=5000) -> Iterator[Post]:
        key = (topic, since, until, self.seed)
        if key not in DemoCollector._cache:
            DemoCollector._cache[key] = build_world(topic, since, until, self.seed)
        posts, _ = DemoCollector._cache[key]
        for p in posts:
            if p.platform == self.platform:
                yield p

    @staticmethod
    def ground_truth(topic, since, until, seed=7) -> dict:
        key = (topic, since, until, seed)
        if key not in DemoCollector._cache:
            DemoCollector._cache[key] = build_world(topic, since, until, seed)
        return DemoCollector._cache[key][1]


def build_world(topic: str, since: datetime, until: datetime, seed: int = 7):
    rnd = random.Random(seed)
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    span = (until - since).total_seconds()
    T = topic.strip()
    tag = "#" + "".join(w.capitalize() for w in T.lstrip("#").split()) if not T.startswith("#") else T
    name = T.lstrip("#")
    posts: list[Post] = []
    gt: dict[str, str] = {}          # account key -> ground-truth group
    counter = [0]

    def pid():
        counter[0] += 1
        return f"{counter[0]:07d}"

    def acct(platform, handle, created, avatar=None, followers=None, group=None):
        a = Account(platform=platform, account_id=platform[:2] + hashlib.md5(f"{platform}|{handle}".encode()).hexdigest()[:10],
                    handle=handle, display_name=handle.replace("_", " ").title(), created_at=created,
                    followers=followers if followers is not None else rnd.randint(30, 20000),
                    profile_image_url=f"https://img.example/{handle}.jpg",
                    profile_image_hash=avatar or _h(handle))
        if group:
            gt[a.key] = group
        return a

    def url(platform, a, i):
        return {"x": f"https://x.com/{a.handle}/status/{i}",
                "telegram": f"https://t.me/{a.handle}/{i}",
                "youtube": f"https://www.youtube.com/watch?v={i}"}[platform]

    def mk(platform, a, ts, text, **kw):
        i = pid()
        p = Post(platform=platform, post_id=i, account=a, created_at=ts, text=text, url=url(platform, a, i), **kw)
        posts.append(p)
        return p

    def t_at(frac, jitter_min=0):
        return since + timedelta(seconds=span * frac + rnd.uniform(-jitter_min, jitter_min) * 60)

    def old_date():
        return since - timedelta(days=rnd.randint(400, 4000))

    # ---------------- organic population ----------------
    organic = {p: [acct(p, f"{rnd.choice(FIRST)}{rnd.choice(LAST)}{i}", old_date()) for i in range(110)]
               for p in ("x", "telegram", "youtube")}

    # Organic text is assembled from parts so that each theme has a shared vocabulary but
    # almost no two posts are identical (real chatter does not repeat word for word).
    def complaint():
        what = rnd.choice(["the app", "online banking", "the ATM near my office", "card payments", "transfers",
                           "the mobile app login", "the website", "my debit card", "the ATM at the mall"])
        issue = rnd.choice(["has been down all morning", "keeps throwing errors", "is not working again",
                            "failed three times", "is stuck on loading", "declined at the supermarket",
                            "has been pending since yesterday", "logged me out twice"])
        tail = rnd.choice(["", " so annoying", " smh", ". Customer care says it's an upgrade",
                           ". Waited 40 minutes on the helpline", " - anyone else?", f" {tag}", "!!", " 😤"])
        return rnd.choice([f"{name} {what} {issue}{tail}", f"Is {name} {what} working for anyone? It {issue}{tail}",
                           f"Again?? {name} {what} {issue}{tail}"])

    def news_post():
        fact = rnd.choice([f"{name} reports Q3 deposits up {rnd.randint(2, 6)}% and a capital ratio well above the minimum",
                           f"central bank says {name} is solvent and fully compliant",
                           f"{name} CEO says the outage came from a planned core banking migration",
                           f"analysts see limited {name} exposure to commercial real estate",
                           f"{name} confirms app and ATM services restored after system migration",
                           f"rating agency keeps {name} outlook stable"])
        src = rnd.choice(["Reuters", "Bloomberg", "local press", "The National", "Gulf News", "an official statement"])
        return rnd.choice([f"{fact[0].upper() + fact[1:]} ({src})", f"According to {src}, {fact}",
                           f"Update: {fact}. Source: {src}", f"{fact[0].upper() + fact[1:]} - good to know {tag}"])

    def joke():
        return rnd.choice([f"my {name} balance is collapsing faster than my diet lol",
                           f"{name} ATM ate my card so that's my weekend sorted",
                           f"if {name} goes down I'm keeping cash under the mattress like grandma",
                           f"{name} app down again, guess I'm saving money today 😂",
                           f"plot twist: {name} migration was just them counting our money lol",
                           f"me refreshing the {name} app every 5 seconds like it owes me money"]) + rnd.choice(["", " 😂", " lmao", ""])

    for platform, people in organic.items():
        for a in people:
            for _ in range(rnd.randint(1, 4)):
                frac = rnd.random()
                bucket = rnd.random()
                text = complaint() if bucket < 0.45 else news_post() if bucket < 0.75 else joke()
                mk(platform, a, t_at(frac), text, likes=rnd.randint(0, 80), shares=rnd.randint(0, 10),
                   replies=rnd.randint(0, 15), views=rnd.randint(100, 9000) if platform != "x" else None,
                   photos=[f"https://img.example/p{counter[0]}.jpg"] if rnd.random() < 0.15 else [])

    # Organic retweet wave of a big news account: same text, close in time, NOT coordination.
    outlet = acct("x", "gulf_business_news", old_date(), followers=850000)
    src = mk("x", outlet, t_at(0.55), f"Central bank statement: {name} is solvent and fully compliant, withdrawal rumours are false https://news.example/statement",
             likes=4200, shares=1900, replies=300, outbound_links=["https://news.example/statement"])
    for a in rnd.sample(organic["x"], 45):
        mk("x", a, src.created_at + timedelta(minutes=rnd.expovariate(1 / 25)), "RT " + src.text,
           shared_from=src.key, outbound_links=src.outbound_links)

    # ---------------- disinformation narrative: "the bank is collapsing, withdraw now" ----------------
    rumor_variants = [
        f"BREAKING: insiders say {name} has frozen withdrawals. Get your money out before Monday {tag}",
        f"Breaking - insiders say {name} froze withdrawals!! Get your money out before monday {tag}",
        f"BREAKING insiders: {name} has frozen withdrawals. Take your money out before Monday {tag} #bankrun",
        f"Insiders confirm {name} has frozen withdrawals. Get your money out before Monday!!! {tag}",
    ]
    rumor_pic = "https://img.example/fake_memo_letterhead.jpg"

    # G2: Telegram forward ring seeds the rumour first (patient zero).
    tg_creation = since - timedelta(days=12)
    ring = [acct("telegram", h, tg_creation + timedelta(hours=rnd.randint(0, 40)), group="G2_telegram_forward_ring",
                 followers=rnd.randint(2000, 15000))
            for h in ("gulf_finance_leaks", "insider_money_alerts", "bank_truth_now", "mena_market_whispers", "savings_alert_channel")]
    seed_post = mk("telegram", ring[0], t_at(0.30), rumor_variants[0] + "\n\nLeaked internal memo attached 👇",
                   photos=[rumor_pic], views=18000, shares=240, likes=530)
    for wave in range(4):
        base = seed_post.created_at + timedelta(hours=wave * 9)
        for ch in ring[1:]:
            mk("telegram", ch, base + timedelta(minutes=rnd.uniform(1, 6)),
               seed_post.text if wave == 0 else rnd.choice(rumor_variants),
               shared_from=seed_post.key if wave == 0 else None, photos=[rumor_pic] if wave < 2 else [],
               views=rnd.randint(3000, 12000), shares=rnd.randint(20, 200))

    # G1: X copy-paste network, created in a 3-day burst, 4 avatars shared among 14 accounts.
    burst = since - timedelta(days=21)
    avatars = [_h(f"stock_face_{i}") for i in range(4)]
    g1 = [acct("x", f"{rnd.choice(FIRST)}{rnd.randint(1000, 99999)}", burst + timedelta(hours=rnd.uniform(0, 72)),
               avatar=avatars[i % 4], followers=rnd.randint(0, 40), group="G1_x_copypaste_network") for i in range(14)]
    for k in range(5):
        base = seed_post.created_at + timedelta(hours=2 + k * 7)
        for a in rnd.sample(g1, 10):
            mk("x", a, base + timedelta(seconds=rnd.uniform(0, 420)),
               rnd.choice(rumor_variants) + f" https://t.me/{ring[0].handle}/{seed_post.post_id}",
               likes=rnd.randint(0, 6), shares=rnd.randint(0, 4),
               outbound_links=[f"https://t.me/{ring[0].handle}/{seed_post.post_id}"],
               photos=[rumor_pic] if rnd.random() < 0.4 else [])
        # they also retweet each other
        tgt = [p for p in posts if p.account in g1][-3:]
        for p in tgt:
            for a in rnd.sample(g1, 4):
                if a is not p.account:
                    mk("x", a, p.created_at + timedelta(minutes=rnd.uniform(0.5, 4)), "RT " + p.text, shared_from=p.key)

    # A few organic people genuinely pick up the rumour (they are victims, not coordinated).
    for a in rnd.sample(organic["x"], 12):
        mk("x", a, seed_post.created_at + timedelta(hours=rnd.uniform(4, 40)),
           rnd.choice([f"Is it true {name} froze withdrawals?? my salary is there",
                       f"Seeing posts that {name} is collapsing. Should I withdraw?",
                       f"My uncle says {name} is going under, queues at the branch already"]),
           likes=rnd.randint(0, 40), replies=rnd.randint(0, 20))

    # G3: YouTube comment brigade on one video.
    vid_owner = acct("youtube", "MoneyTruthTV", old_date(), followers=120000)
    video = mk("youtube", vid_owner, seed_post.created_at + timedelta(hours=14),
               f"{name} COLLAPSE?! Why insiders are pulling their money out now {tag}",
               videos=["https://www.youtube.com/watch?v=demo123"], views=240000, likes=9100, replies=1300)
    g3 = [acct("youtube", f"{rnd.choice(FIRST)}-{rnd.randint(100, 999)}", burst + timedelta(days=rnd.uniform(0, 5)),
               followers=0, group="G3_youtube_comment_brigade") for _ in range(9)]
    for a in g3:
        mk("youtube", a, video.created_at + timedelta(minutes=rnd.uniform(3, 18)),
           rnd.choice([f"I already pulled everything out of {name}. Do it before Monday!",
                       f"I already pulled all my money out of {name}, do it before monday",
                       f"Already took everything out of {name}. Do it before Monday!!"]),
           likes=rnd.randint(20, 90), mentions=[video.key])
    for a in rnd.sample(organic["youtube"], 25):
        mk("youtube", a, video.created_at + timedelta(hours=rnd.uniform(0.5, 60)),
           rnd.choice(["clickbait, central bank already said it's fine", "source?? this is fear mongering",
                       f"my {name} app works fine, calm down", "thanks for the warning"]),
           likes=rnd.randint(0, 30), mentions=[video.key])

    # G4: crypto-scam spam riding the panic.
    scam_avatar = _h("scam_avatar")
    g4 = [acct("x", f"crypto_{rnd.choice(FIRST)}_{i}", since - timedelta(days=rnd.randint(2, 9)), avatar=scam_avatar,
               followers=rnd.randint(0, 15), group="G4_x_crypto_scam") for i in range(7)]
    for a in g4:
        for _ in range(rnd.randint(3, 6)):
            mk("x", a, t_at(rnd.uniform(0.45, 0.95)),
               f"Don't lose your savings when {name} collapses. Move funds to SAFU-Token now, 10x guaranteed 🚀 https://safu-token.example/claim {tag}",
               outbound_links=["https://safu-token.example/claim"], likes=rnd.randint(0, 3))

    # G5: slow paraphrasing network (hard case).
    g5 = [acct("x", h, old_date(), followers=rnd.randint(300, 3000), group="G5_x_slow_paraphrase")
          for h in ("concerned_depositor", "gulf_saver_mom", "truth_about_banks", "financial_freedom_ae")]
    para = [f"Remember 2008? Banks like {name} always say everything is fine right before the end.",
            f"Not financial advice but I moved my savings out of {name}. Better safe than sorry.",
            f"Why would {name} need a 'migration' the same week insiders talk about withdrawals? Think.",
            f"Regulators said Silicon Valley Bank was fine too. Just saying, {name} customers."]
    for i, a in enumerate(g5):
        for j in range(3):
            mk("x", a, seed_post.created_at + timedelta(hours=6 + j * 10 + i * rnd.uniform(1, 3)),
               para[(i + j) % 4], likes=rnd.randint(5, 60))
        # they amplify each other, but slowly
        for b in g5:
            if b is not a:
                tgt = next((p for p in posts if p.account is b), None)
                if tgt:
                    mk("x", a, tgt.created_at + timedelta(hours=rnd.uniform(1, 5)), "RT " + tgt.text,
                       shared_from=tgt.key)

    posts = [p for p in posts if since <= p.created_at < until]
    posts.sort(key=lambda p: p.created_at)
    return posts, gt
