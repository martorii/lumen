# CLAUDE.md

Lumen is a personal, LLM-enhanced file explorer for macOS: a local web UI with hybrid RAG search (LanceDB), content-based renaming, folder restructuring and cited chat over your documents.
All models run locally in LM Studio behind a provider interface, so Ollama or Anthropic can be added later.

## Source of truth

- [CONTRACT.md](CONTRACT.md): what Lumen is, scope, non-goals, decisions, architecture. Don't change behavior that contradicts it without asking the user, and update it when a decision changes.
- [PLAN.md](PLAN.md): the ordered steps, their branches and gated tests. Work on exactly one step at a time.

## Stack

- Backend: Python 3.12, FastAPI, uv, LanceDB (pinned), SQLite, PyMuPDF, httpx, Pydantic. Code in `src/lumen/`.
- Frontend: React + TypeScript + Vite in `web/`. Design tokens and specs in `docs/design/` (from Claude Design, step 6).
- Models: LM Studio OpenAI-compatible server (`http://localhost:1234/v1`), chat model `google/gemma-4-e4b`, embeddings `text-embedding-nomic-embed-text-v1.5` (interim; planned: Qwen3-Embedding-0.6B GGUF).

## Commands

- Install: `uv sync` and `cd web && npm install`
- Run: `uv run lumen` (serves the built UI, opens a token URL)
- Dev: `LUMEN_DEV=1 uv run lumen --dev` plus `cd web && npm run dev`
- Check LM Studio: `uv run lumen doctor`
- Test: `uv run pytest`, `uv run ruff check . && uv run mypy src`, `cd web && npm test && npm run typecheck`, `cd web && npx playwright test`

## Conventions

- All model access goes through `ChatProvider` / `EmbeddingProvider` (`src/lumen/providers/`). No feature code imports httpx or a vendor SDK for model calls.
- Tests use `FakeProvider` only. They must never require LM Studio or the network.
- Structured LLM output: JSON schema + Pydantic validation + one retry with the error.
- Every file path from the API goes through `safe_path`. Nothing outside the added roots is read or written.
- File changes (rename, move, mkdir, rmdir of empty folders) go only through the journal, so they can be undone. Never delete files.
- Generated file and folder names are in English. Chat answers use the question's language.
- Never commit credentials. Use environment variables; only `.env.example` (fake values) is tracked. The gitleaks pre-commit hook and CI scan must pass.
- Server binds `127.0.0.1`. Every `/api/*` route requires the token and Origin/Host check.

## Workflow (from PLAN.md)

1. Before starting a step, explain it to the user: what, why, how, and what the tests check.
2. One branch per step (`step-NN-name`), opened as a PR to `main`.
3. Merge to `main` only when the step's gated tests pass locally and in CI.
4. Stop after each step and wait for the user's explicit approval before starting the next.
