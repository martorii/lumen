from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .db import Database
from .index import EmbedderFactory, Indexer
from .opener import Opener, SystemOpener
from .providers import EmbeddingProvider, OpenAICompatibleProvider
from .routes import router
from .security import SecurityMiddleware
from .settings import Settings
from .vectorstore import VectorStore

HOST = "127.0.0.1"
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


def lm_studio_embedder() -> EmbedderFactory:
    """Build the embedding provider from Settings, reusing one client per configuration."""
    cache: dict[tuple[str, str, str], EmbeddingProvider] = {}

    def factory(settings: Settings) -> EmbeddingProvider:
        key = (settings.base_url, settings.chat_model, settings.embedding_model)
        if key not in cache:
            cache[key] = OpenAICompatibleProvider(*key)
        return cache[key]

    return factory


def create_app(
    token: str,
    port: int,
    dev: bool = False,
    web_dist: Path | None = WEB_DIST,
    database: Database | None = None,
    opener: Opener | None = None,
    embedder: EmbeddingProvider | None = None,
) -> FastAPI:
    app = FastAPI(title="Lumen", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SecurityMiddleware, token=token, port=port, dev=dev)
    database = database or Database()  # connects lazily, only when a route needs it
    app.state.db = database
    app.state.store = VectorStore(database.data_dir / "lancedb")
    factory: EmbedderFactory = (lambda _settings: embedder) if embedder else lm_studio_embedder()
    app.state.indexer = Indexer(database, app.state.store, factory)
    app.state.opener = opener or SystemOpener()
    app.include_router(router)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    if web_dist is not None and web_dist.is_dir():
        app.mount("/", StaticFiles(directory=web_dist, html=True), name="web")
    return app
