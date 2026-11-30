"""The work that follows an ingest, as its own operation.

Storing a sync's reports is quick. Investigating what it turned up and
delivering alerts is not: three investigations are model calls, and delivery is
an HTTP round trip to someone else's endpoint. Both ran inside the sync request,
which made a request that only needed to store reports wait on all of it.

They are now one call, triggered after the sync rather than inside it, and they
work from derived state rather than a queue: what needs investigating is "active,
severe, no investigation on file", and what needs alerting is the same question
asked of the alerts table. That means the call is idempotent and safe to repeat,
nothing is lost if it fails, and the sync no longer depends on it.

It is also the seam a separate worker would take: the follow-up already has its
own entry point and its own trigger, so moving it off this process is a
deployment change rather than a code change.
"""

import logging
import threading
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.db.database import SessionLocal
from app.services.agent_service import agent_service
from app.services.alert_service import alert_service
from app.services.feed_status_service import feed_status_service
from app.services.incident_service import incident_service

logger = logging.getLogger(__name__)


class FollowUp(BaseModel):
    considered: int
    investigated: int
    alerted: int
    delivered: int
    delivery_configured: bool
    message: str


class Tick(BaseModel):
    started: bool
    reason: str
    last_sync_at: datetime | None
    next_due_at: datetime | None


# A tick arriving a little early still counts: the scheduler's clock and ours
# drift, and missing by seconds would push the sync back a whole tick.
EARLY_TOLERANCE = timedelta(minutes=2)


class MonitorService:
    """The schedule as well as the follow-up.

    GitHub's scheduled workflow was meant to sync every 30 minutes and in
    practice ran every 6-12 hours (median 8.6 in late November), because
    GitHub delays schedules on quiet repositories. An external scheduler can
    keep time, but it gives up on a request after 30 seconds, and a sync takes
    about 35 plus up to a minute for the free server to wake. So tick() answers
    at once and the sync runs after the response.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False

    def tick(self, db: Session) -> Tick:
        """Start a sync if one is due and none is running. Returns immediately.

        Due is measured from the last recorded feed attempt, which lives in the
        database, so it survives restarts and is shared with every caller.
        """
        last = feed_status_service.overview(db).last_sync_at
        interval = timedelta(minutes=settings.sync_interval_minutes)
        due_at = last + interval if last else None
        now = datetime.now(timezone.utc)
        with self._lock:
            if self._running:
                return Tick(started=False, reason="A sync is already running.", last_sync_at=last, next_due_at=due_at)
            if due_at and now < due_at - EARLY_TOLERANCE:
                minutes = max(1, round((due_at - now).total_seconds() / 60))
                return Tick(started=False, reason=f"Not due for {minutes} min.", last_sync_at=last, next_due_at=due_at)
            self._running = True
        return Tick(started=True, reason="Sync started.", last_sync_at=last, next_due_at=now + interval)

    async def run_cycle(self) -> None:
        """Sync the feeds, then follow up. Runs after tick() has answered."""
        from app.services.ingestion_service import ingestion_service

        try:
            with SessionLocal() as db:
                synced = await ingestion_service.ingest_public_feeds(db)
                logger.info("Scheduled sync: %s", synced.message)
                followed = await run_in_threadpool(self.follow_up, db)
                logger.info("Scheduled follow-up: %s", followed.message)
        except Exception:  # noqa: BLE001 - logged; the next tick retries
            logger.exception("Scheduled sync failed")
        finally:
            with self._lock:
                self._running = False

    def follow_up(self, db: Session) -> FollowUp:
        """Investigate and alert on the incidents that warrant it. Idempotent."""
        active = incident_service.active_ids(db)

        investigated: list[str] = []
        try:
            investigated = agent_service.investigate_priorities(db, active)
        except Exception as exc:  # noqa: BLE001 - alerting must still run
            logger.warning("Follow-up investigation failed: %s", exc)
            db.rollback()

        alerted = delivered = 0
        try:
            raised = alert_service.raise_for(db, active)
            alerted = len(raised)
            delivered = alert_service.deliver(db, raised)
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            logger.warning("Follow-up alerting failed: %s", exc)
            db.rollback()

        overview_configured = alert_service.overview(db, limit=1).delivery_configured
        return FollowUp(
            considered=len(active),
            investigated=len(investigated),
            alerted=alerted,
            delivered=delivered,
            delivery_configured=overview_configured,
            message=(
                f"Considered {len(active)} active incident(s); investigated {len(investigated)}; "
                f"raised {alerted} alert(s), delivered {delivered}."
            ),
        )


monitor_service = MonitorService()
