"""Provider protocols. Feature code depends on these, never on a vendor SDK or httpx."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from typing import Literal, Protocol, TypedDict, overload

from pydantic import BaseModel, ValidationError

EmbeddingKind = Literal["query", "document"]


class Message(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


class ProviderError(Exception):
    """The provider answered, but with an error (for example a model that is not loaded)."""


class ProviderUnavailable(ProviderError):
    """The provider could not be reached (connection refused, timeout)."""


class StructuredOutputError(ProviderError):
    """The model did not return valid JSON for the schema, even after the retry."""


class ChatProvider(Protocol):
    @overload
    def chat(self, messages: Sequence[Message], stream: Literal[False] = False) -> str: ...
    @overload
    def chat(self, messages: Sequence[Message], stream: Literal[True]) -> Iterator[str]: ...

    def chat_json[T: BaseModel](self, messages: Sequence[Message], schema: type[T]) -> T: ...


class EmbeddingProvider(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: Sequence[str], kind: EmbeddingKind) -> list[list[float]]: ...


def parse_structured[T: BaseModel](
    ask: Callable[[Sequence[Message]], str],
    messages: Sequence[Message],
    schema: type[T],
    retries: int = 1,
) -> T:
    """Ask for JSON, validate it, and retry with the validation error appended.

    Small local models break JSON now and then; one retry with the error fixes most cases.
    """
    convo: list[Message] = list(messages)
    last_error = ""
    for attempt in range(retries + 1):
        reply = ask(convo)
        try:
            return schema.model_validate_json(reply)
        except ValidationError as exc:
            last_error = str(exc)
            if attempt < retries:
                convo = [
                    *convo,
                    {"role": "assistant", "content": reply},
                    {
                        "role": "user",
                        "content": "Your reply was not valid for the required JSON schema:\n"
                        f"{last_error}\nReply again with only the corrected JSON.",
                    },
                ]
    raise StructuredOutputError(
        f"The model did not return valid JSON for {schema.__name__} "
        f"after {retries + 1} attempts: {last_error}"
    )
