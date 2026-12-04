from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.config import Settings
from app.db import database_ready


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="PropIntel")
    config = Settings.from_env() if settings is None else settings

    @app.get("/health")
    def health() -> JSONResponse:
        if database_ready(config):
            return JSONResponse({"status": "ready"})
        return JSONResponse({"status": "not_ready"}, status_code=503)

    return app


app = create_app()
