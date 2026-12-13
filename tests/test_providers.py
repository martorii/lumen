import json
import math
from collections.abc import Iterator

import httpx
import pytest
import respx
from pydantic import BaseModel

from lumen.doctor import run_doctor
from lumen.providers import (
    FakeProvider,
    Message,
    OpenAICompatibleProvider,
    ProviderError,
    ProviderUnavailable,
    StructuredOutputError,
)
from lumen.settings import Settings, SettingsStore

BASE = "http://lm.test/v1"
HELLO: list[Message] = [{"role": "user", "content": "hi"}]


class Invoice(BaseModel):
    number: str
    total: float


def provider(**kw: object) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(BASE, "chat-m", "embed-m", **kw)  # type: ignore[arg-type]


def completion(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


# -- Adapter -----------------------------------------------------------------------------


@respx.mock
def test_chat_request_shape() -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=completion("hello"))
    assert provider().chat(HELLO) == "hello"
    body = json.loads(route.calls[0].request.content)
    assert body["model"] == "chat-m"
    assert body["messages"] == HELLO
    assert "stream" not in body


@respx.mock
def test_streaming_chunks_are_concatenated() -> None:
    def sse(*parts: str) -> str:
        lines = [f"data: {json.dumps({'choices': [{'delta': {'content': p}}]})}\n\n" for p in parts]
        return "".join(lines) + "data: [DONE]\n\n"

    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, text=sse("Hel", "lo ", "world"))
    )
    chunks = provider().chat(HELLO, stream=True)
    assert isinstance(chunks, Iterator)
    assert "".join(chunks) == "Hello world"
    assert json.loads(route.calls[0].request.content)["stream"] is True


@respx.mock
def test_response_format_carries_json_schema() -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=completion('{"number": "A-1", "total": 9.5}')
    )
    assert provider().chat_json(HELLO, Invoice) == Invoice(number="A-1", total=9.5)
    fmt = json.loads(route.calls[0].request.content)["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["schema"]["properties"].keys() == {"number", "total"}


@respx.mock
def test_embeddings_batch_and_keep_order() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        # Return rows out of order to prove the adapter sorts by index.
        rows = [{"index": i, "embedding": [float(t)]} for i, t in enumerate(texts)]
        return httpx.Response(200, json={"data": list(reversed(rows))})

    route = respx.post(f"{BASE}/embeddings").mock(side_effect=handler)
    vectors = provider(embed_batch_size=2).embed(["1", "2", "3", "4", "5"], "document")
    assert vectors == [[1.0], [2.0], [3.0], [4.0], [5.0]]
    assert len(route.calls) == 3


@respx.mock
def test_e5_models_get_task_prefixes() -> None:
    route = respx.post(f"{BASE}/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.0]}]})
    )
    OpenAICompatibleProvider(BASE, "c", "multilingual-e5-large").embed(["x"], "query")
    assert json.loads(route.calls[0].request.content)["input"] == ["query: x"]


@respx.mock
def test_qwen3_embedding_prefixes_queries_only() -> None:
    route = respx.post(f"{BASE}/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.0]}]})
    )
    qwen = OpenAICompatibleProvider(BASE, "c", "qwen3-embedding-4b-dwq")
    qwen.embed(["rent"], "query")
    qwen.embed(["rent"], "document")
    query, document = (json.loads(c.request.content)["input"][0] for c in route.calls)
    assert query.startswith("Instruct: ") and query.endswith("Query: rent")
    assert document == "rent"


@respx.mock
def test_nomic_embeddings_get_search_prefixes() -> None:
    route = respx.post(f"{BASE}/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.0]}]})
    )
    nomic = OpenAICompatibleProvider(BASE, "c", "text-embedding-nomic-embed-text-v1.5")
    nomic.embed(["rent"], "query")
    nomic.embed(["rent"], "document")
    query, document = (json.loads(c.request.content)["input"][0] for c in route.calls)
    assert query == "search_query: rent"
    assert document == "search_document: rent"


@respx.mock
def test_embeddinggemma_gets_task_prompts() -> None:
    route = respx.post(f"{BASE}/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.0]}]})
    )
    gemma = OpenAICompatibleProvider(BASE, "c", "text-embedding-embeddinggemma-300m")
    gemma.embed(["rent"], "query")
    gemma.embed(["rent"], "document")
    query, document = (json.loads(c.request.content)["input"][0] for c in route.calls)
    assert query == "task: search result | query: rent"
    assert document == "title: none | text: rent"


# -- chat_json retry ---------------------------------------------------------------------


@respx.mock
def test_chat_json_retries_once_with_the_error() -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(
        side_effect=[completion("not json"), completion('{"number": "B", "total": 1}')]
    )
    assert provider().chat_json(HELLO, Invoice).number == "B"
    second = json.loads(route.calls[1].request.content)["messages"]
    assert second[-2] == {"role": "assistant", "content": "not json"}
    assert "not valid" in second[-1]["content"]


@respx.mock
def test_chat_json_raises_after_second_failure() -> None:
    respx.post(f"{BASE}/chat/completions").mock(side_effect=[completion("x"), completion("y")])
    with pytest.raises(StructuredOutputError):
        provider().chat_json(HELLO, Invoice)


# -- Errors ------------------------------------------------------------------------------


@respx.mock
def test_connection_refused_is_readable() -> None:
    respx.post(f"{BASE}/chat/completions").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ProviderUnavailable, match="Is LM Studio running"):
        provider().chat(HELLO)


@respx.mock
def test_server_error_is_reported() -> None:
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(400, json={"error": "model not loaded"})
    )
    with pytest.raises(ProviderError, match="model not loaded"):
        provider().chat(HELLO)


# -- FakeProvider ------------------------------------------------------------------------


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.hypot(*a) * math.hypot(*b))


def test_fake_embeddings_are_deterministic_and_semantic() -> None:
    fake = FakeProvider()
    a, a2, near, far = fake.embed(
        [
            "invoice for office rent",
            "invoice for office rent",
            "office rent invoice march",
            "banana bread recipe",
        ],
        "document",
    )
    assert a == a2
    assert cosine(a, near) > cosine(a, far)
    assert len(a) == fake.dimension


def test_fake_scripted_json_uses_the_same_retry() -> None:
    fake = FakeProvider(["oops", '{"number": "C", "total": 2}'])
    assert fake.chat_json(HELLO, Invoice).number == "C"
    assert len(fake.chat_calls) == 2


# -- Settings and doctor -----------------------------------------------------------------


def test_settings_default_and_roundtrip(tmp_path: object) -> None:
    store = SettingsStore.open(tmp_path)  # type: ignore[arg-type]
    assert store.load().base_url == "http://localhost:1234/v1"
    store.save(Settings(chat_model="other"))
    assert store.load().chat_model == "other"


@respx.mock
def test_doctor_reports_models_and_dimension() -> None:
    respx.get(f"{BASE}/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "chat-m"}, {"id": "embed-m"}]})
    )
    respx.post(f"{BASE}/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1] * 1024}]})
    )
    lines: list[str] = []
    code = run_doctor(
        Settings(base_url=BASE, chat_model="chat-m", embedding_model="embed-m"), lines.append
    )
    assert code == 0
    assert any("dimension 1024" in line for line in lines)


@respx.mock
def test_doctor_fails_readably_when_server_is_down() -> None:
    respx.get(f"{BASE}/models").mock(side_effect=httpx.ConnectError("refused"))
    lines: list[str] = []
    assert run_doctor(Settings(base_url=BASE), lines.append) == 1
    assert "FAIL" in lines[-1]


@respx.mock
def test_doctor_hints_to_load_the_model() -> None:
    respx.get(f"{BASE}/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "embed-m"}]})
    )
    respx.post(f"{BASE}/embeddings").mock(
        return_value=httpx.Response(400, json={"error": "No models loaded."})
    )
    lines: list[str] = []
    assert run_doctor(Settings(base_url=BASE, embedding_model="embed-m"), lines.append) == 1
    assert "lms load embed-m" in lines[-1]
