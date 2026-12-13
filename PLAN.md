# Lumen: Implementation Plan

Source of truth for what to build: [CONTRACT.md](CONTRACT.md). This file says in what order.

## Workflow rules

1. **Explain first.** Before starting a step, explain it to the user: what it does, why it comes now, how it will be built, and what the gated tests will check.
2. **One branch per step.** Work on that step's own branch (named below), opened as a PR against `main`.
3. **Tests gate `main`.** Merge or push to `main` only after the step's gated tests pass locally **and** in GitHub Actions CI.
4. **Wait for approval.** Do not begin the next step until the user has explicitly approved moving on.

Every step leaves the app runnable with `uv run lumen`. All automated tests use the **FakeProvider**, so they need no running LM Studio. Steps marked *manual check* also list a check against real LM Studio, which the user runs but which does not gate the merge.

Common commands (set up in step 0):

- Backend tests: `uv run pytest`
- Lint and types: `uv run ruff check . && uv run mypy src`
- Frontend tests: `cd web && npm test` (vitest) and `npm run typecheck`
- E2E smoke: `cd web && npx playwright test`

---

## Step 0: Scaffold, CI and security baseline

**Branch:** `step-00-scaffold`

Sets up the repo so every later step has a home, CI and a safe server from day one. Security comes first because every later endpoint can touch files.

- `pyproject.toml` (Python 3.12, uv), package `src/lumen/`, FastAPI app factory, `lumen` CLI entry point (`uv run lumen`): pick port, generate token, print and open `http://127.0.0.1:<port>/?token=…`.
- Middleware: bind `127.0.0.1`. Require `X-Lumen-Token` (or a token cookie set from the `?token=` URL) on `/api/*`. Reject requests whose `Origin`/`Host` is not the server's own. Allow the Vite origin only when `LUMEN_DEV=1`.
- `web/`: Vite + React + TS app that calls `GET /api/health` and shows "ok". The backend serves `web/dist` in non-dev mode.
- Tooling: ruff, mypy, pytest, vitest, Playwright. GitHub Actions workflow (ubuntu runner; macOS-only calls such as `open` sit behind an interface faked in tests).
- Secrets: `.gitignore` for `.env*`, keys, credentials and local data (only `.env.example` is allowed). A `pre-commit` hook runs gitleaks on staged changes. A CI job runs gitleaks over the PR and is a required check. The user turns on GitHub Secret scanning and Push protection (repo settings).

**Gated tests**

- `GET /api/health` with a valid token → 200. Without a token → 401. Wrong token → 401.
- Request with `Origin: http://evil.example` → 403. `Host: evil.example` → 403.
- With `LUMEN_DEV` unset, the Vite origin is rejected. With `LUMEN_DEV=1`, it is accepted.
- The server binds to `127.0.0.1` only (assert the configured host).
- vitest: the app renders the health status from a mocked fetch.
- Playwright: start the server, open the token URL, see "ok".
- Secrets: a fixture with a fake key makes the gitleaks scan fail, the clean repo passes, and `git check-ignore .env` succeeds.
- CI workflow runs all of the above and is green.

**Done when:** tests pass locally and in CI, and the PR is merged to `main`.

---

## Step 1: Provider layer (LM Studio adapter + fake)

**Branch:** `step-01-providers`

Every feature depends on models, so the abstraction is fixed before any feature uses it. Ollama and Anthropic later become new adapters, not rewrites.

- `providers/base.py`: `ChatProvider` (`chat(messages, stream=False)`, `chat_json(messages, schema: type[BaseModel])`) and `EmbeddingProvider` (`embed(texts, kind: "query"|"document")`, `model_id`, `dimension`).
- `providers/openai_compat.py`: uses `httpx` against `{base_url}/chat/completions` (with `response_format: json_schema`) and `{base_url}/embeddings`. Batches embeddings. Timeouts. Validates with Pydantic, retries once, appending the validation error to the prompt.
- `providers/fake.py`: deterministic embeddings (hashed bag-of-words → fixed-dim vector, so similar texts are close), and scripted chat and JSON responses.
- Settings model (base URL, chat model, embedding model) stored in SQLite with defaults (`http://localhost:1234/v1`, `google/gemma-4-e4b`, `text-embedding-nomic-embed-text-v1.5`).
- `uv run lumen doctor`: checks that LM Studio is reachable, lists models, embeds a test string and reports the dimension.

**Gated tests**

- Adapter against `respx` mocks: chat request shape, streaming chunks are concatenated, `response_format` carries the JSON schema, and embeddings request batches and order are preserved.
- `chat_json`: invalid JSON on the first reply → retried with the error → valid on the second reply → returns the model. Invalid twice → raises `StructuredOutputError`.
- Connection refused → `ProviderUnavailable` with a readable message.
- FakeProvider: same text gives the same vector, and similar texts score higher cosine similarity than unrelated ones.
- *Manual check:* `uv run lumen doctor` against your LM Studio with the Qwen3 embedding model loaded prints the model list and the embedding dimension. **This is the spike for the "embedding model in LM Studio" risk.**

**Done when:** tests pass, the PR is merged to `main`, and the manual doctor check has been reported to the user.

---

## Step 2: Roots, browsing and path safety

**Branch:** `step-02-roots-browse`

The safety boundary for all file operations: nothing outside a root is ever readable or writable. Includes a bare (unstyled) browser UI so the slice is usable.

- SQLite schema and migrations (`roots`, `files`, `settings`).
- API: `GET/POST/DELETE /api/roots`, `GET /api/fs/list?path=`, `GET /api/fs/text?path=`, `POST /api/fs/open`, `POST /api/fs/reveal`.
- `safe_path(root, p)`: resolve, reject `..` escapes and symlinks that point outside the root, and skip hidden and system folders (`.git`, `node_modules`, `.DS_Store`, `__pycache__`, configurable ignore list).
- Bare UI: add a root via a path input, show the tree and listing, open and reveal buttons.

**Gated tests**

- Listing a path inside a root works. `../` escapes, absolute paths outside roots and symlinks that point outside → 403.
- Ignored folders are not listed.
- `open`/`reveal` call the injected opener with the right args (no real `open` in CI).
- Removing a root does not touch files on disk.
- Playwright: add a fixture root, navigate into a subfolder, see the files.

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 3: Extraction and chunking

**Branch:** `step-03-extract-chunk`

Turns files into text with **location metadata**, the basis for both search snippets and precise citations. Kept separate from indexing so it can be tested in isolation.

- Extractors: txt/md/code/csv/json (UTF-8 with a fallback encoding guess), PDF per page via PyMuPDF. A PDF with no text on any page → `no_text`.
- Chunker: about 400–600 tokens, ~15% overlap. Markdown splits on headings (`heading_path`). PDF chunks never cross pages. Text and code split on blank lines with `line_start`/`line_end`. Every chunk has `char_start`/`char_end` into the extracted text.
- Fixture corpus in `tests/fixtures/corpus/`: EN, DE and ES Markdown and text files, a multi-page text PDF, a scanned (image-only) PDF, a CSV and a code file.

**Gated tests**

- Each fixture extracts with the expected status. The scanned PDF → `no_text`.
- PDF chunks carry the correct page numbers, and none spans two pages.
- Markdown chunks carry the correct `heading_path`.
- For every chunk, `extracted_text[char_start:char_end]` equals the chunk text (property test).
- Overlap and size bounds hold. Umlauts, ñ and accents survive extraction.

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 4: Indexing into LanceDB

**Branch:** `step-04-index`

Fills LanceDB with chunks and vectors and keeps the index in sync on rescan, without re-embedding unchanged files.

- LanceDB `chunks` table per CONTRACT.md. Vector dimension from `EmbeddingProvider.dimension`. FTS index on `text` with the simple tokenizer, lowercase, ASCII folding and no stemming. Pin the `lancedb` version.
- `rescan(root)`: walk → compare size/mtime then content hash → extract, chunk and embed new or changed files (`kind="document"`) → upsert. Delete rows for removed files. Rebuild or refresh FTS.
- Runs on "Rescan" and when a root is opened. Progress via `GET /api/index/status` (SSE or polling).
- Embedding model change in settings → mark the index stale → full reindex.
- Bare UI: rescan button and a progress bar.

**Gated tests** (FakeProvider)

- Indexing the fixture root creates chunks for all text files. The scanned PDF has a `files` row with `no_text` and no chunks.
- A second rescan with no changes calls `embed` zero times.
- Editing one file re-embeds only that file. Deleting a file removes its chunks.
- Changing the embedding model setting triggers a full reindex, and the vector dimension follows the new model.
- The FTS index exists and a keyword query returns the expected chunk.

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 5: Hybrid search (thin slice complete)

**Branch:** `step-05-hybrid-search`

Completes the first end-to-end slice: add root → index → search → open the result. After this step the app is useful, and the design step has real data and states to work from.

- `GET /api/search?q=&scope=&k=`: query embedding (`kind="query"`) + FTS → LanceDB hybrid query with the RRF reranker. Scope is a path-prefix prefilter. Returns file, path, snippet, page, heading_path, line range and chunk_id. Results are grouped per file (best chunk first) with a "more in this file" list.
- Bare UI: search box, results list, click → text view at the location (simple scroll for now).

**Gated tests** (FakeProvider)

- A pure keyword query (a rare term such as an invoice number) returns its file first.
- A query sharing no keywords with the target, but close under FakeProvider vectors, still returns it (the vector path works).
- Scope restricts results to the subtree. Results from other roots are excluded.
- With RRF, a doc ranked high in both lists beats one ranked high in only one (fusion is applied).
- DE and ES queries match DE and ES fixture text through FTS (accent folding).
- Playwright: index the fixture root, search, click a result, see the file text.
- *Manual check:* search your own folder with the Qwen3 embedding model in LM Studio.

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 6: UI design in Claude Design

**Branch:** `step-06-ui-design`

Designs the whole UI in Claude Design, now that real states exist (indexing progress, no-text files, empty results, LM Studio down). No product code changes in this step.

- In Claude Design, design: the design system (color, type, spacing, components, light and dark) and these screens:
  1. App shell: roots sidebar, folder tree, file listing, toolbar.
  2. Search results (grouped by file, snippets, location badges).
  3. Preview pane: text with a highlighted passage, and PDF page with a highlighted passage.
  4. Chat panel: scope selector, streamed answer, `[n]` citation chips, source list, conversation history.
  5. Rename review table: template input, current → proposed, per-row edit and checkbox, apply, undo toast.
  6. Restructure: proposal progress, tree diff (new folders, moved files), apply, undo.
  7. Indexing progress and per-file status (indexed / no text / error).
  8. Settings: provider URL, chat and embedding model, roots, reindex warning.
  9. Empty, loading and error states, including "LM Studio not reachable" and "folder too large to restructure (>300 files)".
- Export design tokens and component specs into `docs/design/` (tokens as CSS variables or JSON, screenshots or links per screen) for steps 7–12 to implement.

**Gated checks**

- All 9 screen groups above exist in the design and are linked from `docs/design/README.md`.
- Tokens file committed and parseable (a small test loads it and checks the required keys: colors, type scale, spacing, radius).
- **User sign-off** on the design, recorded in the PR.

**Done when:** checks pass, the user has approved the design, and the PR is merged to `main`.

---

## Step 7: Design system and explorer shell

**Branch:** `step-07-ui-shell`

Replaces the bare UI with the designed app shell, browsing, search and indexing screens.

- Implement tokens and base components (from `docs/design/`). App shell, folder tree (virtualized for large folders), listing, search UI, indexing progress, settings screen, "LM Studio not reachable" banner (from a `/api/health/provider` check).

**Gated tests**

- vitest + Testing Library: tree expand/collapse, listing renders 5,000 entries without rendering them all (virtualization), search results group by file, settings form validates the URL.
- Playwright: full flow add root → rescan → browse → search → open result, using the designed UI.
- Playwright: with the provider endpoint failing, the banner shows and search falls back to FTS-only results with a notice.

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 8: Preview with passage highlighting

**Branch:** `step-08-preview-citations`

Builds the deep-linkable preview that search results and chat citations both open. It comes before chat, so citations have somewhere precise to land.

- Route `?file=<id>&chunk=<chunk_id>`. Text and code preview scroll to `line_start` and highlight `char_start..char_end`. Markdown is rendered, and the highlight is mapped back via source offsets (fallback: raw view).
- PDF preview with pdf.js: go to `page`, match the chunk text against the text layer (normalized whitespace and hyphenation), highlight the matched spans. Fallback: highlight the page and show the passage text in a side box.

**Gated tests**

- vitest: highlight range computation for text, and normalized matching for PDF text-layer fixtures, including a hyphenated line break.
- Playwright: open a deep link to a chunk on page 3 of the fixture PDF → page 3 is visible and a highlight element exists. Open a deep link into a Markdown section → the highlight is in view.
- Fallback path: a chunk whose text cannot be matched → page highlight + passage box shown.

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 9: Talk to your data

**Branch:** `step-09-chat`

Grounded, cited, multi-turn Q&A on top of the search and preview already built.

- Conversations and messages in SQLite. `POST /api/chat/{conversation_id}` streams via SSE.
- Pipeline: (follow-up?) rewrite to a standalone query with the history → hybrid search in scope → top ~8 chunks as numbered sources (token budget ~12k) → system prompt: answer only from the sources, cite `[n]`, answer in the question's language, say so when the sources don't contain the answer → stream → parse citations → drop invalid `[n]` → store cited chunk ids.
- UI per design: scope selector (current folder / all roots), streaming answer, citation chips → preview deep link, source list, conversation list.

**Gated tests** (FakeProvider with scripted replies)

- A follow-up triggers a rewrite call that includes the history. The first question does not.
- The retrieval scope is respected (only chunks from the scoped subtree are in the prompt).
- Prompt token budget is never exceeded (long-chunk fixture).
- A reply citing `[1]` and `[9]` with 8 sources → `[9]` is dropped and `[1]` maps to the right chunk id and deep link.
- Zero hits → the "not found in your documents" path, with no LLM answer call.
- The system prompt contains the language rule. Conversations persist and reload.
- Playwright: ask a question → a streamed answer appears → click a citation → the preview highlights the passage.
- *Manual check:* ask your own folders an EN, a DE and an ES question with LM Studio.

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 10: Operation journal and undo

**Branch:** `step-10-journal`

The shared safety net for rename and restructure, built and tested on its own before any AI touches a file.

- `journal_batches`/`journal_ops`. `apply(batch)`: for each op, check that the source exists with the same hash and the target is absent → `os.rename` (same volume) → record. A failure stops the batch and reports the ops done and skipped. `undo(batch)`: reverse order, same checks. Supports `mkdir`, `move`, `rmdir_empty` (recorded, so undo can recreate the folder).
- After each op, update `files.path` and LanceDB `path`/`rel_path` without re-embedding.
- API: `GET /api/journal`, `POST /api/journal/{id}/undo`.

**Gated tests**

- Apply then undo restores the exact tree (snapshot compare of paths + hashes).
- A target that already exists → that op is skipped, the batch stops, and nothing is overwritten.
- A source changed after the plan was made (hash mismatch) → skipped and reported.
- Undo after the user moved a file elsewhere → that op is reported as not undoable, the rest are undone.
- The index path follows moves, and search still finds a moved file with no re-embedding (embed call count unchanged).
- `rmdir_empty` refuses non-empty folders. Undo recreates the removed folders.
- No code path calls `unlink`/`rmtree` on files (grep-based test over `src/`).

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 11: Rename with templates

**Branch:** `step-11-rename`

Content-based renaming with placeholder templates, review and undo.

- Template parser: `{field}` and `{field:FORMAT}`. Built-ins `title date author doctype` (LLM), `ext mtime orig` (metadata). Any other name is a custom LLM field. Default template `{date}_{title}`.
- A JSON schema is generated per template. The LLM sees the first ~3k tokens of the file and returns the fields in English (`null` if unknown). `{date}` falls back to mtime.
- Formatter: join, sanitize (no `/` `:`, no leading dot, collapse spaces, ≤120 chars), keep the extension, resolve collisions within the batch and on disk (`-2`, `-3`).
- API: `POST /api/rename/propose` (files or folder + template) → proposals. `POST /api/rename/apply` (accepted, possibly edited rows) → journal batch.
- UI per design: template input with placeholder hints, review table (edit, uncheck), apply, undo toast.

**Gated tests** (FakeProvider)

- Parser: built-ins, custom fields, formats, unknown-format error, unbalanced braces error.
- Schema contains exactly the template's LLM fields.
- Sanitizer and collision cases (two files → same name; the name already exists on disk).
- Missing `date` in the content → mtime used. Extension preserved, including `.tar.gz`-style double extensions.
- No-text files: LLM fields are derived from the filename only, and the proposal is flagged.
- Applying edited proposals uses the edited names. Undo restores the originals (via the journal).
- Playwright: select a folder → propose → edit one row → uncheck one → apply → names changed on disk → undo → originals back.

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 12: Restructure

**Branch:** `step-12-restructure`

Proposes and applies a new folder tree for a folder of up to ~300 files, using summaries and the journal.

- Count files in the subtree. More than 300 → refuse with the designed message.
- Per-file one-line English summary from the first ~1.5k tokens (cached in `summaries` by content hash). Name-only for no-text files.
- One LLM call with all summaries + current relative paths → JSON tree `{folders: [{name, files: [rel_path], folders: [...]}]}`. Validation: every input file exactly once, no unknown files, valid and unique folder names, max depth 4. One retry with the errors listed.
- Diff = new folders + moves. Apply via the journal: `mkdir` → `move` → `rmdir_empty` for folders left empty. Undo via the journal.
- UI per design: progress (summarizing n/N), tree diff, apply, undo.

**Gated tests** (FakeProvider)

- 301 files → refused, and no LLM call is made.
- Summaries are cached: a second proposal on unchanged files makes zero summary calls.
- Prompt for 300 synthetic files stays within the 32k budget with room for output.
- Validation catches a missing file, a duplicate file, an unknown file and an invalid folder name. The retry is called with those errors.
- Diff and apply produce the proposed tree, and old empty folders are removed. Undo restores the original tree exactly (paths + hashes).
- Search still finds moved files without re-embedding.
- Playwright: restructure the fixture folder → review the diff → apply → tree changed → undo → original tree.
- *Manual check:* restructure a copy of a real folder with your LM Studio model and judge the result.

**Done when:** tests pass, the PR is merged to `main`.

---

## Step 13: Hardening and README

**Branch:** `step-13-hardening`

Makes v1 dependable for daily use.

- Clear errors and retries in the UI for: provider down, model not loaded, structured output failure, file locked or permission denied.
- Rescan robustness: per-file errors don't abort the scan, and they show as `error` status with the reason.
- README: install (uv, Node, LM Studio, recommended chat and embedding models), `uv run lumen`, dev mode, known limits (iCloud folders, scanned PDFs, 300-file restructure limit).
- Optional: a `lumen` launcher alias / login item instructions.

**Gated tests**

- A file that raises during extraction → status `error`, and the rest of the scan completes.
- Provider timeouts during rename and restructure → a readable error and no partial journal batch.
- Permission denied on move → the batch stops, completed ops are reported, and undo works for them.
- The full Playwright suite passes, and so does the CI workflow on `main`.

**Done when:** tests pass, the PR is merged to `main`, and the user confirms v1 is in daily use.
