from pathlib import Path

from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import psycopg

from app import ops, proposals as queue
from app.analytics import Analytics, AnalyticsError, Unavailable
from app.config import Settings
from app.ask import AskService
from app.budget import utc_now
from app.db import database_ready
from app.recordings import pinned
from app.schemas import Decision, Question


ASSETS = Path(__file__).parent
SESSION_COOKIE = "propintel_session"


def _list(text):
    """Split a comma separated query value into a list."""
    return None if text is None else [part.strip() for part in text.split(",") if part.strip()]


def _scope(level, ids):
    return {"level": level or "portfolio", "ids": _list(ids) or []}


def _clean(values):
    return {k: v for k, v in values.items() if v is not None}


def _session(request):
    """The visitor's session id from the cookie, or None when there isn't a valid one."""
    try:
        return UUID(request.cookies.get(SESSION_COOKIE, ""))
    except ValueError:
        return None


def create_app(settings: Settings | None = None, ask_service: AskService | None = None) -> FastAPI:
    app = FastAPI(title="PropIntel")
    config = Settings.from_env() if settings is None else settings
    analytics = Analytics(config.reader_dsn)
    asking = AskService(config, analytics) if ask_service is None else ask_service
    app.mount("/static", StaticFiles(directory=ASSETS / "static", check_dir=False), name="static")

    def answer(function, **arguments):
        try:
            return getattr(analytics, function)(**arguments)
        except AnalyticsError as error:
            raise HTTPException(422, str(error)) from None
        except Unavailable:
            raise HTTPException(503, "The synthetic data is unavailable.") from None

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(ASSETS / "static" / "index.html")

    @app.get("/health")
    def health() -> JSONResponse:
        if database_ready(config):
            return JSONResponse({"status": "ready"})
        return JSONResponse({"status": "not_ready"}, status_code=503)

    @app.get("/api/catalog")
    def catalog():
        return answer("catalog")

    @app.get("/api/metrics")
    def metrics(metric_ids: str, level: str | None = None, ids: str | None = None,
                month: str | None = None, start: str | None = None, end: str | None = None,
                group_by: str = "none", by_month: bool = False, components: bool = False):
        return answer("metrics", **_clean({
            "metric_ids": _list(metric_ids), "scope": _scope(level, ids), "month": month,
            "start": start, "end": end, "group_by": group_by, "by_month": by_month,
            "components": components}))

    @app.get("/api/rank")
    def rank(metric_id: str, level: str = "property", month: str | None = None,
             order: str = "worst", limit: int = 5):
        return answer("rank", **_clean({"metric_id": metric_id, "level": level, "month": month,
                                        "order": order, "limit": limit}))

    @app.get("/api/trend")
    def trend(metric_ids: str, level: str | None = None, ids: str | None = None,
              start: str | None = None, end: str | None = None):
        return answer("trend", **_clean({"metric_ids": _list(metric_ids), "scope": _scope(level, ids),
                                         "start": start, "end": end}))

    @app.get("/api/compare")
    def compare(metric_ids: str, scopes: str | None = None, month: str | None = None,
                months: str | None = None, level: str | None = None, ids: str | None = None):
        """scopes looks like 'portfolio,region:lakeshore,property:harbor-point'."""
        items = None
        if scopes is not None:
            items = []
            for token in _list(scopes):
                kind, _, name = token.partition(":")
                items.append({"level": kind, "ids": [name] if name else []})
        return answer("compare", **_clean({
            "metric_ids": _list(metric_ids), "scopes": items, "month": month, "months": _list(months),
            "scope": _scope(level, ids)}))

    @app.get("/api/what-changed")
    def what_changed(from_month: str, to_month: str, level: str | None = None, ids: str | None = None):
        return answer("what_changed", scope=_scope(level, ids), from_month=from_month, to_month=to_month)

    @app.get("/api/watchlist")
    def watchlist(month: str | None = None):
        return answer("watchlist", **_clean({"month": month}))

    @app.get("/api/property/{property_id}")
    def property_profile(property_id: str, month: str | None = None):
        return answer("property_profile", **_clean({"property_id": property_id, "month": month}))

    @app.get("/api/expirations")
    def expirations(level: str | None = None, ids: str | None = None, month: str | None = None,
                    days: int = 90):
        return answer("upcoming_expirations", **_clean({"scope": _scope(level, ids), "month": month,
                                                         "days": days}))

    @app.post("/api/ask")
    async def ask(body: Question, request: Request, response: Response):
        """Always answers with a mode: live, unavailable, budget_exhausted or session_limit."""
        session_id = _session(request) or uuid4()
        response.set_cookie(
            SESSION_COOKIE, str(session_id), max_age=7 * 86400, httponly=True, samesite="lax",
            secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
        return await asking.ask(session_id, body.question)

    @app.get("/api/ask/status")
    def ask_status():
        state = asking.status()
        return {"live": state["live"], "budget": state["budget"]}

    @app.get("/api/recorded")
    def recorded():
        return pinned(config.writer_dsn)

    @app.get("/api/proposals")
    def proposals(request: Request):
        """Follow-ups the analyst proposed in this session, newest first."""
        session_id = _session(request)
        if session_id is None or not config.writer_dsn:
            return {"proposals": []}
        try:
            return {"proposals": queue.for_session(config.writer_dsn, session_id)}
        except psycopg.Error:
            raise HTTPException(503, "The approval queue is unavailable.") from None

    @app.post("/api/proposals/{proposal_id}/decision")
    def decide(proposal_id: UUID, body: Decision, request: Request):
        """Approve or reject a pending proposal from this session. It only records the decision."""
        session_id = _session(request)
        if session_id is None or not config.writer_dsn:
            raise HTTPException(404, "No pending proposal with that id in this session")
        try:
            return queue.decide(config.writer_dsn, session_id, proposal_id, body.decision, body.note)
        except queue.ProposalError as error:
            raise HTTPException(404, str(error)) from None
        except psycopg.Error:
            raise HTTPException(503, "The approval queue is unavailable.") from None

    @app.get("/api/ops")
    def ops_summary():
        """AI runs today and this month: cost against the caps, latency, outcomes and the most used tools."""
        if not config.writer_dsn:
            raise HTTPException(503, "Run tracking is not configured.")
        try:
            return ops.summary(config.writer_dsn, asking.config, utc_now())
        except psycopg.Error:
            raise HTTPException(503, "Run tracking is unavailable.") from None

    return app


app = create_app()
