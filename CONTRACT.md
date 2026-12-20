# Lumen: Contract

The agreed definition of Lumen v1. If code and this document disagree, this document wins until it is changed on purpose.

## Goal

Lumen is a personal, LLM-enhanced file explorer for macOS. It lets one user (the author) browse chosen folders and:

1. **Search** them with hybrid RAG (keyword + semantic) backed by LanceDB.
2. **Rename** files based on their content, optionally following a filename template.
3. **Restructure** a folder (its subfolders and files) into a meaningful tree.
4. **Talk to the data**: ask questions and get answers grounded in the documents, with citations that open the exact passage.

All model calls go to a **local LLM in LM Studio** (chat and embeddings), behind a provider interface so Ollama or a cloud provider such as Anthropic can be added later without touching feature code.

**Success for v1:** the author uses Lumen on their own folders and can find documents, rename batches and reorganize folders faster than in Finder, without ever losing a file.

## Scope (in)

- Local web UI: Python backend on `127.0.0.1`, React frontend in the browser.
- User-added **root folders**. Only roots and their subtrees can be browsed, indexed or changed.
- File browsing: tree + listing, open file (`open`), reveal in Finder (`open -R`), in-app preview.
- Text extraction for: plain text, Markdown, source code, CSV, JSON, **text-based PDF**. Scanned PDFs with no text layer are indexed by name only and marked "no extractable text".
- Indexing by **manual rescan** or rescan when a root is opened. Files whose content hash is unchanged are skipped. Deleted files are removed from the index.
- **Hybrid search** in LanceDB: vector search + full-text search, fused with **Reciprocal Rank Fusion (RRF)**. Search can be scoped to a folder subtree or all roots.
- **Talk to your data**: multi-turn conversations scoped to a folder subtree or all roots. Follow-ups are rewritten into standalone queries using the conversation history. Answers carry numbered citations, each linking to **file + page/section + highlighted passage**. Conversations are saved locally.
- **Rename**: LLM proposes names from a **placeholder template**. You review, edit and approve per file in a table. Applied batches are journaled and can be undone.
- **Restructure**: LLM reads per-file summaries and proposes a folder tree for a folder of **up to ~300 files** (subtree). The plan may only **create folders and move files**. You review it as a tree diff. Applied plans are journaled and can be undone. Old folders left empty are removed after the move (and recreated on undo).
- Settings: provider base URL, chat model, embedding model, roots.
- Multilingual documents: **English, German, Spanish**.

## Non-goals (v1)

- Windows, Linux, mobile, LAN or remote access, multiple users, cloud sync of the index.
- Native desktop app shell (Tauri/Electron/pywebview). A later wrapper is possible but not planned.
- Office files (DOCX, XLSX, PPTX), images, OCR, audio and video.
- File-system watcher or scheduled rescans.
- Rerankers (LLM or cross-encoder). RRF only.
- Agentic, tool-calling retrieval in chat.
- Restructure of folders with more than ~300 files. Lumen refuses them and asks you to pick a subfolder.
- Restructure that renames, deletes or deduplicates files.
- Browsing outside the added roots.
- Ollama, Anthropic and other providers. The interface leaves room for them; no adapter ships in v1 beyond the OpenAI-compatible one.
- Automated quality gates against real models (retrieval recall, answer quality).

## Users and key flows

One user: the author, on their own Mac, with LM Studio running locally.

1. **Start**: `uv run lumen` starts the server, prints a URL with a one-time token and opens the browser.
2. **Add a root**: pick a folder → Lumen scans it, extracts text, chunks, embeds via LM Studio, builds the FTS index, and shows progress.
3. **Browse**: navigate the tree, preview a file, open it or reveal it in Finder.
4. **Search**: type a query → ranked hits (file, snippet, location) → click opens the preview at the passage.
5. **Chat**: open the chat for a folder (or all roots) → ask → streamed answer with `[1]`-style citations → click a citation → preview scrolled to the highlighted passage. Ask follow-ups.
6. **Rename**: select files (or a folder) → choose or enter a template → review the table of current vs proposed names → edit or uncheck → apply → undo if needed.
7. **Restructure**: select a folder (≤300 files) → Lumen summarizes files and proposes a tree → review the tree diff (moved files per target folder) → apply → undo if needed.
8. **Rescan**: press "Rescan" on a root (also runs when a root is opened).

## Key decisions

| Decision | Rationale | Rejected alternatives |
|---|---|---|
| Personal tool, macOS only | Fastest path; can assume one machine and LM Studio | Open-source distribution, team/internal tool |
| Local web UI | Fastest to build and debug; backend can still `open`/reveal files | Tauri + Python sidecar; web UI with a later desktop wrap |
| Backend: Python 3.12 + FastAPI, managed with `uv` | Best PDF/text parsing libs, mature LanceDB SDK, easy OpenAI-compatible clients | TypeScript/Node, Rust/Axum |
| Frontend: React + TypeScript + Vite | Closest to Claude Design exports, big component ecosystem | Svelte, HTMX |
| Scope: user-added root folders | Bounded index, clear safety boundary for file operations | Browse anywhere, whole home folder |
| File types: text/MD/code/CSV/JSON + text PDF | Covers the main corpus with simple, reliable parsing | Office files, images/OCR |
| Freshness: manual / on-open rescan with hash skip | Simple; no watcher machinery | FSEvents watcher, scheduled rescan |
| Hybrid search: LanceDB vector + FTS, RRF fusion | Built in, no extra model, fast | LLM rerank, cross-encoder rerank |
| FTS tokenizer: language-neutral (simple, lowercase, ASCII folding, no stemming) | Works the same for EN/DE/ES | Per-language stemming |
| Embeddings: LM Studio `/v1/embeddings`, default **text-embedding-embeddinggemma-300m** (multilingual, 768 dims, task prompts added by the adapter); Qwen3-Embedding-0.6B GGUF or bge-m3 as alternatives. The 4B MLX/DWQ build cannot serve embeddings in LM Studio | Must be a GGUF embedding model in LM Studio, small, and multilingual (EN/DE/ES) | nomic-embed-text (English-focused) |
| Changing the embedding model triggers a full reindex | Vectors from different models are not comparable | Mixed-model tables |
| Chat model target: 7–14B instruct, 32k context (the author's current model is the smaller `google/gemma-4-e4b`; see Risks) | Fast on the author's Mac. Drives the context budgets below | 20–35B, 70B+ |
| Structured output: JSON-schema `response_format` + Pydantic validation + one retry with the error | Small local models break JSON sometimes | Free-text parsing |
| Citations: file + page/section + highlighted passage | You can verify each claim in one click | File + page only, file only |
| Chat: multi-turn, scoped to a folder or all roots, query rewrite, saved conversations | Supports follow-ups without agentic tool use | Single-shot Q&A, agentic retrieval |
| Rename flow: preview → approve per file → journal with undo | A local model will sometimes propose bad names | No undo; auto-apply |
| Templates: placeholders filled by LLM-extracted JSON fields | Deterministic, consistent names | Natural-language instruction; both |
| Placeholders: built-ins + custom fields; default `{date}_{title}` | Allows domain fields like `{invoice_no}` | Fixed built-ins only; free-form names |
| Restructure: LLM sees per-file summaries and proposes the whole tree | Best grouping quality at this scale | Embedding clustering + LLM naming; user-given scheme |
| Restructure limit: ~300 files, single pass | Summaries fit a 32k prompt | Batching to 2,000; unlimited map-reduce |
| Restructure operations: create folders + move files only | Easy to review and undo | Also rename; also deduplicate |
| Output language: generated file and folder names in **English**; chat answers in **the question's language** | Consistent names; natural chat | Names following the document's language |
| Provider layer: own thin `ChatProvider` / `EmbeddingProvider` protocols, one OpenAI-compatible adapter in v1 | Full control over JSON quirks, few dependencies; covers LM Studio now and Ollama's `/v1` later | LiteLLM, PydanticAI/LangChain |
| Security: bind `127.0.0.1`, random per-launch token, Origin/Host check | Stops any web page you visit from calling the file-moving API (CSRF, DNS rebinding) | Loopback only, LAN with password |
| UI design in Claude Design, after a thin backend slice | Design is informed by real data and states | Design first, design per feature |
| Testing: unit/integration tests against a fake provider; no gate on real-model quality | Fast, deterministic, CI-friendly | Golden-set retrieval thresholds; manual spot checks only |
| Hosting: GitHub repo, one PR per plan step, GitHub Actions CI must be green before merge to `main` | Enforces the step gates | Local-only git; no CI |
| Name: **Lumen** | Short, neutral | smart-explorer, Sift |

## Architecture

```
Browser (React + TS + Vite)
   │  HTTP + SSE, token header, same origin
   ▼
FastAPI app (127.0.0.1, random port or configured)
   ├── security      token + Origin/Host middleware
   ├── roots         add/remove roots, path safety (resolve, no escape, no symlink escape)
   ├── fs            list, preview text, open / reveal (`open`, `open -R`)
   ├── extract       txt/md/code/csv/json, PDF (per page) → text + location map
   ├── chunk         structure-aware chunks with location metadata
   ├── index         rescan (hash skip), embed via provider, write LanceDB, FTS index
   ├── search        hybrid query (vector + FTS, RRF), path-prefix scope filter
   ├── chat          conversations, query rewrite, retrieve, answer, citation validation, SSE stream
   ├── rename        template parser, field extraction, formatter/sanitizer, proposals
   ├── restructure   per-file summaries (cached by hash), tree proposal, validation, diff
   ├── journal       apply/undo of rename and move batches, conflict checks
   └── providers     ChatProvider / EmbeddingProvider protocols
         ├── OpenAICompatibleProvider (LM Studio, v1)
         └── FakeProvider (tests)
```

**Storage** (all under `~/Library/Application Support/Lumen/`):

- `lancedb/`: table `chunks` with `chunk_id`, `file_id`, `root_id`, `path` (absolute, used for prefix scoping), `rel_path`, `ext`, `text`, `vector` (dimension from the embedding model), `page` (PDF, nullable), `heading_path` (MD, nullable), `line_start`/`line_end` (text, nullable), `char_start`/`char_end` within the extracted text, `content_hash`, `embed_model`. FTS index on `text`.
- `lumen.db` (SQLite): `roots`, `files` (path, size, mtime, content_hash, status such as `indexed` / `no_text` / `unsupported` / `error`, and `chunk_count`), `index_meta` (the embedding model the index was built with), `summaries` (content_hash → summary, model), `conversations`, `messages` (with cited chunk ids), `journal_batches`, `journal_ops` (op type, from, to, status), `settings`.

**Indexing:** a rescan skips a file when its size and mtime match, and re-hashes it otherwise; only changed content is re-embedded. Changing the embedding model rebuilds the whole table (all roots), since vectors from different models don't mix. Progress is polled from `GET /api/index/status`; `POST /api/roots/{id}/rescan` starts a background rescan. Symlinks are not followed.

**Chunking:** chunks target about 400–600 tokens with about 15% overlap. Markdown splits on headings and keeps `heading_path`. PDFs never cross pages, so each chunk has one page. Code and text split on blank lines and record line ranges.

**Retrieval for chat:** follow-ups are rewritten to a standalone query. Hybrid search returns the top ~8 chunks, which go into the prompt as numbered sources within about 12k tokens. The model must cite as `[n]`. The backend maps each `[n]` to a chunk and drops citations to numbers that don't exist. If retrieval finds nothing relevant, the answer says so.

**Rename templates:** `{title} {date} {author} {doctype}` and any other `{name}` are LLM-extracted fields, returned as JSON validated against a schema built from the template. `{ext} {mtime} {orig}` come from file metadata. `{date}` is the document date found in the content, or the file's mtime if none is found, formatted `YYYY-MM-DD` unless the template says otherwise (`{date:YYYY-MM}`). Names are sanitized (no `/`, no `:`, no leading dot, at most 120 characters). Collisions get suffixes `-2`, `-3`. The extension is always kept.

**Restructure:** each file gets a one-line summary, cached by content hash; files with no extractable text are summarized from their name only. The LLM returns a JSON tree in which every input file appears exactly once. Validation rejects unknown, missing or duplicate files and invalid names, and retries once. The diff shows target folders with the files moving into them.

**Journal and undo:** each apply is a batch. Before every op Lumen checks that the source still exists with the same hash and that the target does not exist. Ops run in order and are recorded. Undo replays the batch in reverse with the same checks. After moves and renames, Lumen updates `path` in SQLite and LanceDB without re-embedding.

**Run modes:** `uv run lumen` serves the built frontend and opens `http://127.0.0.1:<port>/?token=…`. Dev mode runs Vite with a proxy to the backend, and its origin is allowed only when `LUMEN_DEV=1`.

## Constraints

- macOS on Apple Silicon. LM Studio running locally with its OpenAI-compatible server (default `http://localhost:1234/v1`).
- Context budget for a 7–14B model with 32k context. Prompts are sized to fit with room for output.
- No network calls except to the configured provider. Documents never leave the machine in v1.
- Lumen never deletes a file. The only removals are of empty folders after a restructure move.
- Single user, no deadline. Quality over speed, but each plan step must be reviewable in one sitting.

## Risks and open questions

- **JSON reliability of small local models** for rename fields and restructure trees. Mitigation: JSON-schema output, validation, one retry, clear error in the UI. If a model is still unreliable, recommend a specific model in the README.
- **Small chat model:** `google/gemma-4-e4b` is smaller than the 7–14B target. Expect weaker JSON reliability and restructure quality, and check its context length in LM Studio. The ~300-file limit and prompt budgets may need lowering. Swapping models is a settings change.
- **Restructure quality and size at ~300 files** on 32k context (about 60 tokens per summary ≈ 18k). The limit may need lowering after real use.
- **Embedding model in LM Studio's embeddings endpoint**: only GGUF embedding models work (an MLX build loads as a chat model and fails with "No models loaded"). Confirm the dimension and max input length with `lumen doctor`. Spike in step 2.
- **PDF passage highlighting**: mapping chunk text to pdf.js text-layer spans can be imperfect (hyphenation, columns). Fallback: highlight the page and show the passage text alongside.
- **LanceDB FTS API changes** between versions. Pin the version.
- **PDF library license**: PyMuPDF is AGPL. That is fine for personal use; switch to `pypdf` or `pdfplumber` if Lumen is ever distributed.
- **Files changed outside Lumen** between preview and apply, or before undo. Covered by hash and existence checks, but the user must see which ops were skipped.
- **iCloud / Dropbox folders**: moves inside synced folders may be slow or conflict. Out of scope; document it.
- **Open:** how a cloud provider (Anthropic) will be gated for privacy (opt-in per root?) once it's added. Decide when that adapter is planned.
