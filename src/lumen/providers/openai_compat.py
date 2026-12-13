"""Adapter for any OpenAI-compatible server (LM Studio in v1, Ollama's /v1 later)."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from typing import Any, Literal, overload

import httpx
from pydantic import BaseModel

from .base import (
    EmbeddingKind,
    Message,
    ProviderError,
    ProviderUnavailable,
    parse_structured,
)

# Some embedding models want a task prefix. bge-m3 needs none.
E5_PREFIXES: dict[EmbeddingKind, str] = {"query": "query: ", "document": "passage: "}
# Qwen3-Embedding: queries carry an instruction, documents are embedded as they are.
QWEN3_QUERY_PREFIX = (
    "Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery: "
)


# nomic-embed-text requires these task prefixes.
NOMIC_PREFIXES: dict[EmbeddingKind, str] = {
    "query": "search_query: ",
    "document": "search_document: ",
}


# EmbeddingGemma task prompts (from the model card).
GEMMA_QUERY_PREFIX = "task: search result | query: "
GEMMA_DOCUMENT_PREFIX = "title: none | text: "


def embedding_prefix(model: str, kind: EmbeddingKind) -> str:
    name = model.lower()
    if "qwen3-embedding" in name:
        return QWEN3_QUERY_PREFIX if kind == "query" else ""
    if "embeddinggemma" in name:
        return GEMMA_QUERY_PREFIX if kind == "query" else GEMMA_DOCUMENT_PREFIX
    if "nomic-embed" in name:
        return NOMIC_PREFIXES[kind]
    if "e5" in name:
        return E5_PREFIXES[kind]
    return ""


class OpenAICompatibleProvider:
    def __init__(
        self,
        base_url: str,
        chat_model: str,
        embedding_model: str,
        timeout: float = 120.0,
        embed_batch_size: int = 32,
        retries: int = 1,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.chat_model = chat_model
        self.embedding_model = embedding_model
        self.embed_batch_size = embed_batch_size
        self.retries = retries
        self._client = httpx.Client(timeout=timeout, transport=transport)
        self._dimension: int | None = None

    # -- HTTP plumbing -------------------------------------------------------------------

    def _unavailable(self, exc: Exception) -> ProviderUnavailable:
        return ProviderUnavailable(
            f"Cannot reach the model server at {self.base_url} ({type(exc).__name__}). "
            "Is LM Studio running with its server started?"
        )

    @staticmethod
    def _check(response: httpx.Response) -> None:
        if response.is_success:
            return
        detail = response.text[:300]
        raise ProviderError(f"The model server answered {response.status_code}: {detail}")

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(f"{self.base_url}{path}", json=payload)
        except httpx.TransportError as exc:
            raise self._unavailable(exc) from exc
        self._check(response)
        data: dict[str, Any] = response.json()
        return data

    # -- Chat ----------------------------------------------------------------------------

    @overload
    def chat(self, messages: Sequence[Message], stream: Literal[False] = False) -> str: ...
    @overload
    def chat(self, messages: Sequence[Message], stream: Literal[True]) -> Iterator[str]: ...
    def chat(self, messages: Sequence[Message], stream: bool = False) -> str | Iterator[str]:
        if stream:
            return self._chat_stream(messages)
        data = self._post("/chat/completions", self._chat_payload(messages))
        return str(data["choices"][0]["message"]["content"])

    def _chat_payload(self, messages: Sequence[Message], **extra: Any) -> dict[str, Any]:
        return {"model": self.chat_model, "messages": list(messages), "temperature": 0.2, **extra}

    def _chat_stream(self, messages: Sequence[Message]) -> Iterator[str]:
        url = f"{self.base_url}/chat/completions"
        payload = self._chat_payload(messages, stream=True)
        try:
            with self._client.stream("POST", url, json=payload) as response:
                if not response.is_success:
                    response.read()
                    self._check(response)
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    body = line.removeprefix("data:").strip()
                    if body == "[DONE]":
                        return
                    delta = json.loads(body)["choices"][0].get("delta", {})
                    if delta.get("content"):
                        yield str(delta["content"])
        except httpx.TransportError as exc:
            raise self._unavailable(exc) from exc

    def chat_json[T: BaseModel](self, messages: Sequence[Message], schema: type[T]) -> T:
        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": schema.__name__,
                "strict": True,
                "schema": schema.model_json_schema(),
            },
        }

        def ask(convo: Sequence[Message]) -> str:
            payload = self._chat_payload(convo, response_format=response_format)
            data = self._post("/chat/completions", payload)
            return str(data["choices"][0]["message"]["content"])

        return parse_structured(ask, messages, schema, self.retries)

    # -- Embeddings ----------------------------------------------------------------------

    @property
    def model_id(self) -> str:
        return self.embedding_model

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            self._dimension = len(self.embed(["dimension probe"], "document")[0])
        return self._dimension

    def embed(self, texts: Sequence[str], kind: EmbeddingKind) -> list[list[float]]:
        prefix = embedding_prefix(self.embedding_model, kind)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.embed_batch_size):
            batch = [prefix + t for t in texts[start : start + self.embed_batch_size]]
            data = self._post("/embeddings", {"model": self.embedding_model, "input": batch})
            rows = sorted(data["data"], key=lambda row: row["index"])
            vectors.extend([float(x) for x in row["embedding"]] for row in rows)
        if vectors:
            self._dimension = len(vectors[0])
        return vectors

    # -- Diagnostics ---------------------------------------------------------------------

    def list_models(self) -> list[str]:
        try:
            response = self._client.get(f"{self.base_url}/models")
        except httpx.TransportError as exc:
            raise self._unavailable(exc) from exc
        self._check(response)
        return [str(m["id"]) for m in response.json()["data"]]
