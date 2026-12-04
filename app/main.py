import asyncio

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse

from app.agent import Agent
from app.config import Settings
from app.db import database_ready
from app.metrics import MetricReader, MetricUnavailable
from app.model_client import ModelFailure, open_model
from app.schemas import Answer, Question
from app.trace import TraceStore, TraceUnavailable


def create_app(settings: Settings | None = None, *, model_factory=open_model) -> FastAPI:
    app = FastAPI(title="PropIntel")
    config = Settings.from_env() if settings is None else settings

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
