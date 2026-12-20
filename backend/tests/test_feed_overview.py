"""The dashboard calls the sync stalled once two scheduled runs in a row are missed."""

from datetime import datetime, timedelta, timezone

from app.db.models import FeedStatusModel
from app.services.feed_status_service import FeedOutcome, feed_status_service


def synced(db, minutes_ago):
    feed_status_service.record(
        db, [FeedOutcome(feed=f, items=[]) for f in ("usgs", "gdacs", "conflict_news")]
    )
    for row in db.query(FeedStatusModel).all():
        row.last_attempt_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    db.commit()


def test_one_missed_run_is_not_yet_stalled(db):
    synced(db, minutes_ago=50)

    assert feed_status_service.overview(db).overall == "healthy"


def test_two_missed_runs_are_stalled(db):
    synced(db, minutes_ago=70)

    assert feed_status_service.overview(db).overall == "stalled"
