from datetime import datetime, timedelta, timezone

from socmint.collectors.demo import build_world
from socmint.coordination import detect
from socmint.evaluate import evaluate
from socmint.models import Account, Post
from socmint.narratives import find_narratives
from socmint.origins import trace

T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
T1 = datetime(2026, 11, 8, tzinfo=timezone.utc)


def _world():
    posts, gt = build_world("Acme Bank", T0, T1, seed=7)
    nars = find_narratives(posts, "Acme Bank")
    groups = detect(posts)
    return posts, gt, nars, groups


def test_planted_groups_found_without_false_positives():
    posts, gt, _, groups = _world()
    e = evaluate(groups, gt, {p.account.key for p in posts})
    assert e["precision"] >= 0.9
    for g in ("G1_x_copypaste_network", "G2_telegram_forward_ring", "G3_youtube_comment_brigade", "G4_x_crypto_scam"):
        assert e["per_true_group"][g]["recall"] >= 0.8, g


def test_organic_retweet_wave_is_not_flagged():
    posts, _, _, groups = _world()
    flagged = {a for g in groups for a in g.accounts}
    rts = [p for p in posts if p.shared_from and "gulf_business_news" in p.shared_from or
           (p.shared_from and p.text.startswith("RT Central bank statement"))]
    assert rts, "scenario should contain the organic retweet wave"
    assert not ({p.account.key for p in rts} & flagged)


def test_rumour_origin_is_telegram_seed():
    posts, _, nars, groups = _world()
    origins = trace(posts, nars, groups)
    rumour = next(o for o in origins if any("frozen" in t for t in
                                            next(n for n in nars if n.id == o["narrative_id"]).terms))
    assert rumour["path"][0]["platform"] == "telegram"
    assert rumour["first_posts"][0]["account"] == "gulf_finance_leaks"
    assert any(b["hop"] == "telegram->x" for b in rumour["bridges"])


def test_single_signal_is_not_enough():
    a = Account("x", "1", "a", created_at=T0 - timedelta(days=900), profile_image_hash="a" + "0" * 16)
    b = Account("x", "2", "b", created_at=T0 - timedelta(days=700), profile_image_hash="a" + "f" * 16)
    c = Account("x", "3", "c", created_at=T0 - timedelta(days=500), profile_image_hash="a" + "1" * 16)
    text = "the central bank just said that acme bank is solvent and fully compliant today"
    posts = [Post("x", str(i), acc, T0 + timedelta(hours=i * 5), text, f"u{i}") for i, acc in enumerate((a, b, c))]
    # one near-duplicate occurrence per pair and nothing else -> no group
    assert detect(posts) == []
