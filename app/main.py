import asyncio
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.agent import Agent
from app.config import Settings
from app.db import database_ready
from app.metrics import MetricReader, MetricUnavailable
from app.model_client import ModelFailure, open_model
from app.schemas import Answer, MetricFilters, Question
from app.tool_contracts import TOOL_TYPES
from app.trace import TraceStore, TraceUnavailable


ASSETS = Path(__file__).parent


def create_app(settings: Settings | None = None, *, model_factory=open_model) -> FastAPI:
    app = FastAPI(title="PropIntel")
    config = Settings.from_env() if settings is None else settings
    app.mount("/static", StaticFiles(directory=ASSETS / "static", check_dir=False), name="static")

    @app.get("/", include_in_schema=False)
    def dashboard_page():
        return FileResponse(ASSETS / "static" / "index.html")

    @app.get("/api/catalog")
    def catalog():
        try:
            dataset, properties = MetricReader(config.reader_dsn).catalog()
        except MetricUnavailable:
            raise HTTPException(503, "The synthetic data catalog is unavailable.") from None
        return {"dataset": dataset, "properties": [
            {"id": property_id, "region": region} for property_id, region in sorted(properties.items())
        ]}

    @app.get("/api/dashboard")
    def dashboard(filters: Annotated[MetricFilters, Query()]):
        reader = MetricReader(config.reader_dsn)
        try:
            metrics = [reader.call(name, filters.model_dump(mode="json")) for name in TOOL_TYPES]
        except MetricUnavailable:
            raise HTTPException(503, "The synthetic dashboard data is unavailable.") from None
        return {"metrics": metrics}

    @app.get("/api/recordings", include_in_schema=False)
    def recordings():
        return FileResponse(ASSETS / "recordings.json", media_type="application/json")

    @app.get("/health")
    def health() -> JSONResponse:
        if database_ready(config):
            return JSONResponse({"status": "ready"})
        return JSONResponse({"status": "not_ready"}, status_code=503)

    @app.post("/question", response_model=Answer)
    async def question(body: Question, response: Response) -> Answer:
        reader = MetricReader(config.reader_dsn)
        trace = TraceStore(config.writer_dsn)
        try:
            async with model_factory() as model:
                await asyncio.to_thread(reader.fixture_identity)
                answer = await Agent(reader, trace, model).run(body.question)
        except ModelFailure as failure:
            answer = Answer(status="model_unavailable", reason=str(failure))
        except TraceUnavailable:
            answer = Answer(status="trace_unavailable", reason="trace_database_unavailable")
        except MetricUnavailable:
            answer = Answer(status="insufficient_data", reason="data_unavailable")
            response.status_code = 503
        if answer.status in ("model_unavailable", "trace_unavailable"):
            response.status_code = 503
        return answer

    return app


app = create_app()
