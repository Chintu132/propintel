from pathlib import Path

from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import health as ai_records, triage
from app.analytics import Analytics, AnalyticsError, Unavailable
from app.config import Settings
from app.ask import AskService
from app.db import database_ready
from app.recordings import pinned
from app.proposals import ProposalError, Proposals
from app.schemas import Decision, NewProposal, Question, Ticket


ASSETS = Path(__file__).parent
SESSION_COOKIE = "propintel_session"
# Browsers may keep the page files but must ask if they changed. Without this, a returning visitor can get old and new
# scripts mixed after a release, and the page breaks.
CHECK_FIRST = {"Cache-Control": "no-cache"}


class PageFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(CHECK_FIRST)
        return response


def _list(text):
    """Split a comma separated query value into a list."""
    return None if text is None else [part.strip() for part in text.split(",") if part.strip()]


def _scope(level, ids):
    return {"level": level or "portfolio", "ids": _list(ids) or []}


def _clean(values):
    return {k: v for k, v in values.items() if v is not None}


def create_app(settings: Settings | None = None, ask_service: AskService | None = None) -> FastAPI:
    app = FastAPI(title="PropIntel")
    config = Settings.from_env() if settings is None else settings
    analytics = Analytics(config.reader_dsn)
    asking = AskService(config, analytics) if ask_service is None else ask_service
    app.mount("/static", PageFiles(directory=ASSETS / "static", check_dir=False), name="static")

    def answer(function, **arguments):
        try:
            return getattr(analytics, function)(**arguments)
        except AnalyticsError as error:
            raise HTTPException(422, str(error)) from None
        except Unavailable:
            raise HTTPException(503, "The synthetic data is unavailable.") from None

    def session_of(request, response):
        """The visitor's anonymous session id, set as a cookie the first time."""
        try:
            session_id = UUID(request.cookies.get(SESSION_COOKIE, ""))
        except ValueError:
            session_id = uuid4()
        response.set_cookie(
            SESSION_COOKIE, str(session_id), max_age=7 * 86400, httponly=True, samesite="lax",
            secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
        return session_id

    def logged(work):
        try:
            return work(Proposals(config.writer_dsn))
        except ProposalError as error:
            raise HTTPException(error.status, str(error)) from None

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(ASSETS / "static" / "index.html", headers=CHECK_FIRST)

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

    @app.get("/api/peers/{property_id}")
    def peer_group(property_id: str, month: str | None = None):
        return answer("peer_group", **_clean({"property_id": property_id, "month": month}))

    @app.get("/api/actions")
    def recommended_actions(property_id: str | None = None, month: str | None = None):
        return answer("recommended_actions", **_clean({"property_id": property_id, "month": month}))

    @app.get("/api/partners/{property_id}")
    def local_partners(property_id: str, month: str | None = None):
        return answer("local_partners", **_clean({"property_id": property_id, "month": month}))

    @app.get("/api/triage/summary")
    def triage_summary(level: str | None = None, ids: str | None = None, month: str | None = None):
        return answer("triage_summary", **_clean({"scope": _scope(level, ids), "month": month}))

    @app.get("/api/triage/queue")
    def triage_queue(queue: str = "urgent", level: str | None = None, ids: str | None = None,
                     month: str | None = None, limit: int = 25):
        return answer("triage_queue", **_clean({"queue": queue, "scope": _scope(level, ids), "month": month, "limit": limit}))

    @app.get("/api/triage/taxonomy")
    def triage_taxonomy():
        return triage.taxonomy()

    @app.post("/api/triage/try")
    def triage_try(body: Ticket):
        """Rules and trained model only. The text is not stored and no paid model is called."""
        return triage.classify(body.text).as_dict()

    @app.post("/api/ask")
    async def ask(body: Question, request: Request, response: Response):
        """Always answers with a mode: live, unavailable, budget_exhausted or session_limit."""
        return await asking.ask(session_of(request, response), body.question)

    @app.get("/api/proposals")
    def my_proposals(request: Request, response: Response):
        session_id = session_of(request, response)
        return {"rows": logged(lambda log: log.mine(session_id))}

    @app.post("/api/proposals")
    def propose(body: NewProposal, request: Request, response: Response):
        """Draft a recommended action. The evidence comes from the server, never from the browser."""
        plan = answer("recommended_actions", property_id=body.property_id, month=body.month)
        if body.action not in [row["action"] for row in plan["rows"]]:
            raise HTTPException(422, "That action is not recommended for this community and month.")
        session_id = session_of(request, response)
        return logged(lambda log: log.create(session_id, "person", body.action, plan["args"]["property_id"], body.month,
                                             [plan["evidence_id"]]))

    @app.post("/api/proposals/{proposal_id}/decision")
    def decide(proposal_id: UUID, body: Decision, request: Request, response: Response):
        """Records the decision. Nothing outside this app is changed."""
        session_id = session_of(request, response)
        return logged(lambda log: log.decide(session_id, proposal_id, body.decision))

    @app.get("/api/ai-health")
    def ai_health():
        try:
            return ai_records.summary(config.writer_dsn, asking.budget)
        except psycopg.Error:
            raise HTTPException(503, "The AI health data is unavailable.") from None

    @app.get("/api/ask/status")
    def ask_status():
        state = asking.status()
        return {"live": state["live"], "budget": state["budget"]}

    @app.get("/api/recorded")
    def recorded():
        return pinned(config.writer_dsn)

    return app


app = create_app()
