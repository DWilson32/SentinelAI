import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import require_admin_key
from app.db.database import get_db
from app.schemas.agent import AgentRun
from app.schemas.alert import Alert, AlertsOverview
from app.schemas.analytics import AnalyticsOverview
from app.schemas.chat import ChatRequest, ChatResponse
from app.schemas.feeds import FeedsOverview
from app.schemas.ingestion import ExternalIngestRequest, IngestRequest, IngestResponse
from app.schemas.incident import Incident, IncidentDetail
from app.schemas.report import Report, ReportCreateResponse
from app.schemas.risk import RiskPrediction, RiskPredictionRequest
from app.services.agent_service import agent_service
from app.services.alert_service import alert_service
from app.services.analytics_service import analytics_service
from app.services.feed_status_service import feed_status_service
from app.services.ingestion_service import ingestion_service
from app.services.incident_service import incident_service
from app.services.monitor_service import FollowUp, Tick, monitor_service
from app.services.rag_index_service import rag_index_service
from app.services.rag_service import rag_service
from app.services.report_service import report_service
from app.services.vector_store import vector_store
from app.ml.risk_model import risk_model

router = APIRouter()

# Endpoints that write to the database or spend third-party quota. Reads stay
# public so the dashboard works for anonymous visitors.
admin_only = [Depends(require_admin_key)]


@router.get("/incidents", response_model=list[Incident])
def list_incidents(active_only: bool = False, db: Session = Depends(get_db)) -> list[Incident]:
    return incident_service.list_incidents(db, active_only=active_only)


@router.get("/incidents/{incident_id}", response_model=IncidentDetail)
def get_incident(incident_id: str, db: Session = Depends(get_db)) -> IncidentDetail:
    incident = incident_service.get_incident(db, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident


@router.post("/incidents/ingest", response_model=IngestResponse, dependencies=admin_only)
async def ingest_incidents(request: IngestRequest, db: Session = Depends(get_db)) -> IngestResponse:
    return await ingestion_service.ingest_manual(db, request)


@router.post("/incidents/ingest/mock", response_model=IngestResponse, dependencies=admin_only)
async def ingest_mock_incidents(db: Session = Depends(get_db)) -> IngestResponse:
    return await ingestion_service.ingest_mock(db)


@router.post("/incidents/ingest/real", response_model=IngestResponse, dependencies=admin_only)
async def ingest_real_incidents(db: Session = Depends(get_db)) -> IngestResponse:
    try:
        return await ingestion_service.ingest_public_feeds(db)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Public crisis feed failed: {exc}") from exc


@router.post("/incidents/ingest/external", response_model=IngestResponse, dependencies=admin_only)
async def ingest_external_incidents(request: ExternalIngestRequest, db: Session = Depends(get_db)) -> IngestResponse:
    try:
        return await ingestion_service.ingest_external(db, request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"External ingestion provider failed: {exc}") from exc


@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest, db: Session = Depends(get_db)) -> ChatResponse:
    return rag_service.answer(db, request)


@router.post("/rag/reindex", dependencies=admin_only)
def reindex_rag(force: bool = False, db: Session = Depends(get_db)) -> dict[str, int | str | bool]:
    """Bring the vector index in line with current incidents.

    Incremental by default — only new or changed chunks are embedded.
    ?force=true re-embeds everything, e.g. after changing the chunking rules.
    """
    if not vector_store.available:
        return {
            "ok": False,
            "embedded": 0,
            "unchanged": 0,
            "removed": 0,
            "message": "Semantic search needs Postgres with pgvector; keyword retrieval is active.",
        }
    try:
        result = rag_index_service.sync_all(db, force=force)
    except Exception as exc:
        db.rollback()
        return {
            "ok": False,
            "embedded": 0,
            "unchanged": 0,
            "removed": 0,
            "message": f"Reindex failed; keyword retrieval remains available: {exc}",
        }
    return {
        "ok": True,
        "embedded": result.embedded,
        "unchanged": result.unchanged,
        "removed": result.removed,
        "total": result.total,
    }


@router.post("/ml/risk/predict", response_model=RiskPrediction)
def predict_risk(request: RiskPredictionRequest) -> RiskPrediction:
    return risk_model.predict(request)


@router.post("/agents/investigate/{incident_id}", response_model=list[AgentRun])
def investigate_incident(incident_id: str, db: Session = Depends(get_db)) -> list[AgentRun]:
    incident = incident_service.get_incident(db, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return agent_service.investigate(db, incident.id)


@router.get("/agents/runs/{incident_id}", response_model=list[AgentRun])
def list_agent_runs(incident_id: str, db: Session = Depends(get_db)) -> list[AgentRun]:
    return agent_service.list_runs(db, incident_service.resolve_id(db, incident_id))


@router.get("/reports/{incident_id}", response_model=list[Report])
def list_reports(incident_id: str, db: Session = Depends(get_db)) -> list[Report]:
    incident = incident_service.get_incident(db, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return report_service.list_reports(db, incident.id)


@router.post("/reports/{incident_id}", response_model=ReportCreateResponse)
def generate_report(incident_id: str, db: Session = Depends(get_db)) -> ReportCreateResponse:
    response = report_service.generate_report(db, incident_service.resolve_id(db, incident_id))
    if response is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return response


@router.get("/analytics/overview", response_model=AnalyticsOverview)
def analytics_overview(db: Session = Depends(get_db)) -> AnalyticsOverview:
    return analytics_service.get_overview(db)


@router.post("/monitor/tick", response_model=Tick, status_code=202, dependencies=admin_only)
def tick(background_tasks: BackgroundTasks, response: Response, db: Session = Depends(get_db)) -> Tick:
    """Sync and follow up if due, without waiting for it.

    For an external scheduler: it answers in well under a second, so a
    30-second timeout never cuts it off, and calling it more often than the
    sync interval only keeps the server awake. 202 when a sync was started,
    200 when it was not due or one was already running.
    """
    result = monitor_service.tick(db)
    if result.started:
        background_tasks.add_task(monitor_service.run_cycle)
    else:
        response.status_code = 200
    return result


@router.post("/monitor/follow-up", response_model=FollowUp, dependencies=admin_only)
def follow_up(db: Session = Depends(get_db)) -> FollowUp:
    """Investigate and alert on the active incidents that warrant it.

    Triggered after a sync rather than inside it, so storing reports does not
    wait on model calls and an outbound delivery. Idempotent: it works from
    derived state, so repeating it does nothing the first call already did.
    """
    return monitor_service.follow_up(db)


@router.get("/alerts", response_model=AlertsOverview)
def list_alerts(unacknowledged_only: bool = False, limit: int = 50, db: Session = Depends(get_db)) -> AlertsOverview:
    """Alerts raised by the monitor, newest first, with whether each was delivered."""
    return alert_service.overview(db, limit=min(limit, 200), unacknowledged_only=unacknowledged_only)


@router.post("/alerts/{alert_id}/acknowledge", response_model=Alert, dependencies=admin_only)
def acknowledge_alert(alert_id: str, db: Session = Depends(get_db)) -> Alert:
    alert = alert_service.acknowledge(db, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return alert


@router.get("/feeds/status", response_model=FeedsOverview)
def feeds_status(db: Session = Depends(get_db)) -> FeedsOverview:
    """Health of each public feed, from the most recent ingest attempt."""
    return feed_status_service.overview(db)
