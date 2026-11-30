"""The scheduler's entry point: answers at once, syncs only when due, never twice at once."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.db.models import FeedStatusModel
from app.services import monitor_service as module
from app.services.feed_status_service import FeedOutcome, feed_status_service
from app.services.monitor_service import MonitorService


def synced(db, minutes_ago):
    feed_status_service.record(db, [FeedOutcome(feed="usgs", items=[]), FeedOutcome(feed="gdacs", items=[])])
    for row in db.query(FeedStatusModel).all():
        row.last_attempt_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    db.commit()


def test_with_no_sync_on_record_it_starts_one(db):
    assert MonitorService().tick(db).started is True


def test_a_recent_sync_means_not_due(db):
    synced(db, minutes_ago=10)

    result = MonitorService().tick(db)

    assert result.started is False
    assert result.reason == "Not due for 20 min."


def test_a_tick_slightly_early_still_counts(db):
    # The scheduler's clock and ours drift; 29 minutes is close enough to 30.
    synced(db, minutes_ago=29)

    assert MonitorService().tick(db).started is True


def test_a_second_tick_while_one_runs_does_not_start_another(db):
    monitor = MonitorService()
    assert monitor.tick(db).started is True

    second = monitor.tick(db)

    assert (second.started, second.reason) == (False, "A sync is already running.")


def test_a_cycle_syncs_then_follows_up_and_frees_the_lock(db, monkeypatch):
    calls = []

    async def ingest(session):
        calls.append("sync")
        return SimpleNamespace(message="synced")

    def follow_up(session):
        calls.append("follow-up")
        return SimpleNamespace(message="followed up")

    from app.services.ingestion_service import ingestion_service

    monkeypatch.setattr(ingestion_service, "ingest_public_feeds", ingest)
    monitor = MonitorService()
    monkeypatch.setattr(monitor, "follow_up", follow_up)
    monkeypatch.setattr(module, "SessionLocal", lambda: db)

    assert monitor.tick(db).started is True
    asyncio.run(monitor.run_cycle())

    assert calls == ["sync", "follow-up"]
    assert monitor._running is False


def test_a_failed_cycle_still_frees_the_lock(db, monkeypatch):
    async def broken(session):
        raise RuntimeError("feeds unreachable")

    from app.services.ingestion_service import ingestion_service

    monkeypatch.setattr(ingestion_service, "ingest_public_feeds", broken)
    monkeypatch.setattr(module, "SessionLocal", lambda: db)
    monitor = MonitorService()
    monitor.tick(db)

    asyncio.run(monitor.run_cycle())

    # Otherwise every later tick would answer "already running" until a restart.
    assert monitor._running is False
