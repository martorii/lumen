"""`lumen doctor`: check that the model server is reachable and the embedding model works."""

from __future__ import annotations

from collections.abc import Callable

from .providers import OpenAICompatibleProvider, ProviderError
from .settings import Settings


def run_doctor(settings: Settings, out: Callable[[str], None] = print) -> int:
    provider = OpenAICompatibleProvider(
        settings.base_url, settings.chat_model, settings.embedding_model
    )
    out(f"Model server: {settings.base_url}")
    try:
        models = provider.list_models()
    except ProviderError as exc:
        out(f"FAIL  {exc}")
        return 1
    out(f"OK    reachable, {len(models)} models:")
    for name in models:
        out(f"        - {name}")
    for label, wanted in (("chat", settings.chat_model), ("embedding", settings.embedding_model)):
        mark = "OK  " if wanted in models else "WARN"
        note = "" if wanted in models else " (not in the model list, is it loaded?)"
        out(f"{mark}  {label} model: {wanted}{note}")
    try:
        dimension = provider.dimension
    except ProviderError as exc:
        out(f"FAIL  embedding test: {exc}")
        if "no models loaded" in str(exc).lower() or "not loaded" in str(exc).lower():
            out(
                "      Load it in LM Studio (Developer page) or run: "
                f"lms load {settings.embedding_model}"
            )
        return 1
    out(f"OK    embedding test passed, dimension {dimension}")
    return 0
