from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .security import SecurityMiddleware

HOST = "127.0.0.1"
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


def create_app(
    token: str, port: int, dev: bool = False, web_dist: Path | None = WEB_DIST
) -> FastAPI:
    app = FastAPI(title="Lumen", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SecurityMiddleware, token=token, port=port, dev=dev)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    if web_dist is not None and web_dist.is_dir():
        app.mount("/", StaticFiles(directory=web_dist, html=True), name="web")
    return app
