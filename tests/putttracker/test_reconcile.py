from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from putttracker.putttracker import PuttTracker


@pytest.fixture
def tracker():
    weeks = {}

    @asynccontextmanager
    async def open_weeks():
        yield weeks

    guild = SimpleNamespace(
        me=object(), get_member=lambda _user_id: SimpleNamespace(display_name="Golfer")
    )
    config = SimpleNamespace(
        weeks=open_weeks,
        timezone=AsyncMock(return_value="America/New_York"),
        auto_board=AsyncMock(return_value=True),
    )
    cog = object.__new__(PuttTracker)
    cog.config = SimpleNamespace(guild=Mock(return_value=config))
    ctx = SimpleNamespace(
        guild=guild,
        channel=SimpleNamespace(
            permissions_for=lambda _member: SimpleNamespace(embed_links=True)
        ),
        message=SimpleNamespace(created_at=datetime(2026, 12, 7, 6, tzinfo=timezone.utc)),
        send=AsyncMock(),
    )
    return cog, ctx, weeks


def post(ctx, content, created_at, *, bot=False):
    return SimpleNamespace(
        content=content,
        author=SimpleNamespace(id=10, bot=bot),
        guild=ctx.guild,
        channel=ctx.channel,
        created_at=created_at,
        add_reaction=AsyncMock(),
        reply=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_reconcile_preserves_post_week_and_deduplicates(tracker, monkeypatch):
    cog, ctx, weeks = tracker
    zones = {"America/New_York": timezone(timedelta(hours=-5))}
    monkeypatch.setattr("putttracker.putttracker._resolve_tz", zones.get)
    command_time = ctx.message.created_at
    first_post_time = command_time - timedelta(minutes=90)  # Sunday 11:30 PM in NY
    posted_earlier = post(ctx, "putt.day #207 ⛳ 9/12 Albatross", command_time - timedelta(days=1))
    await cog.on_message(posted_earlier)
    posted_earlier.add_reaction.assert_awaited_once_with("⛳")
    assert posted_earlier.reply.await_args.kwargs["embed"].title == "⛳ Day #207 Leaderboard"

    score = post(ctx, "putt.day #208 ⛳ 10/12 Eagle · 1 restart", first_post_time)
    duplicate = post(ctx, "putt.day #208 ⛳ 8/12 Albatross", command_time - timedelta(minutes=30))
    old_repost = post(ctx, "putt.day #207 ⛳ 8/12 Albatross", command_time - timedelta(minutes=20))
    bot_post = post(ctx, "putt.day #209 ⛳ 4/12 Albatross", command_time - timedelta(minutes=15), bot=True)
    unrelated = post(ctx, "Nice round!", command_time - timedelta(minutes=5))
    messages = (score, duplicate, old_repost, bot_post, unrelated)

    async def history(**kwargs):
        assert kwargs["before"] is ctx.message
        assert kwargs["after"] == command_time - timedelta(hours=48)
        assert kwargs["oldest_first"] is True
        for message in messages:
            yield message

    ctx.channel.history = history
    await cog.putt_reconcile.callback(cog, ctx)

    assert list(weeks) == ["2026-W49"]
    entry = weeks["2026-W49"]["10"]
    assert entry["scores"]["207"]["strokes"] == 9
    assert entry["scores"]["208"] == {
        "strokes": 10,
        "par": 12,
        "relative": -2,
        "restarts": 1,
        "timestamp": first_post_time.isoformat(),
    }
    assert (entry["rounds"], entry["total_strokes"], entry["total_par"]) == (2, 19, 24)
    assert "Imported **1** scores and skipped **2** duplicates" in ctx.send.await_args.args[0]
    for message in messages:
        message.add_reaction.assert_not_awaited()
        message.reply.assert_not_awaited()

    await cog.putt_reconcile.callback(cog, ctx)
    assert entry["rounds"] == 2
    assert "Imported **0** scores and skipped **3** duplicates" in ctx.send.await_args.args[0]
    await cog.on_message(duplicate)
    duplicate.add_reaction.assert_awaited_once_with("🔁")
    assert entry["rounds"] == 2


@pytest.mark.asyncio
async def test_reconcile_saves_nothing_if_history_fails(tracker):
    cog, ctx, weeks = tracker
    score = post(ctx, "putt.day #208 ⛳ 10/12 Eagle", ctx.message.created_at - timedelta(hours=1))

    async def history(**kwargs):
        yield score
        raise discord.HTTPException(SimpleNamespace(status=500, reason="Server Error"), "test")

    ctx.channel.history = history
    await cog.putt_reconcile.callback(cog, ctx)

    assert weeks == {}
    assert "No scores were imported" in ctx.send.await_args.args[0]


@pytest.mark.asyncio
async def test_reconcile_saves_nothing_if_window_exceeds_message_limit(tracker, monkeypatch):
    cog, ctx, weeks = tracker
    monkeypatch.setattr("putttracker.putttracker.RECONCILE_MESSAGE_LIMIT", 1)
    score = post(ctx, "putt.day #208 ⛳ 10/12 Eagle", ctx.message.created_at - timedelta(hours=1))

    async def history(**kwargs):
        assert kwargs["limit"] == 2
        yield score
        yield score

    ctx.channel.history = history
    await cog.putt_reconcile.callback(cog, ctx)

    assert weeks == {}
    assert "Try a shorter lookback" in ctx.send.await_args.args[0]
