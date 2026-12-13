"""Deterministic provider for tests: no network, no LM Studio."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterator, Sequence
from typing import Literal, overload

from pydantic import BaseModel

from .base import EmbeddingKind, Message, parse_structured

_WORD = re.compile(r"\w+", re.UNICODE)


class FakeProvider:
    """Embeddings are a hashed bag of words, so texts sharing words are close in cosine terms.

    Chat replies are scripted: each call pops the next reply. Every call is recorded.
    """

    def __init__(
        self,
        replies: Sequence[str] = (),
        dimension: int = 64,
        model_id: str = "fake-embed",
        retries: int = 1,
    ) -> None:
        self._replies = list(replies)
        self._dimension = dimension
        self._model_id = model_id
        self.retries = retries
        self.chat_calls: list[list[Message]] = []
        self.embed_calls: list[tuple[list[str], EmbeddingKind]] = []

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dimension(self) -> int:
        return self._dimension

    def queue(self, *replies: str) -> None:
        self._replies.extend(replies)

    def _next(self, convo: Sequence[Message]) -> str:
        self.chat_calls.append(list(convo))
        if not self._replies:
            raise AssertionError("FakeProvider ran out of scripted replies")
        return self._replies.pop(0)

    @overload
    def chat(self, messages: Sequence[Message], stream: Literal[False] = False) -> str: ...
    @overload
    def chat(self, messages: Sequence[Message], stream: Literal[True]) -> Iterator[str]: ...
    def chat(self, messages: Sequence[Message], stream: bool = False) -> str | Iterator[str]:
        reply = self._next(messages)
        if stream:
            return iter(re.findall(r"\S+\s*", reply))
        return reply

    def chat_json[T: BaseModel](self, messages: Sequence[Message], schema: type[T]) -> T:
        return parse_structured(self._next, messages, schema, self.retries)

    def embed(self, texts: Sequence[str], kind: EmbeddingKind) -> list[list[float]]:
        self.embed_calls.append((list(texts), kind))
        return [self._vector(t) for t in texts]

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self._dimension
        for word in _WORD.findall(text.lower()):
            digest = hashlib.sha256(word.encode()).digest()
            vec[int.from_bytes(digest[:4], "big") % self._dimension] += 1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]
