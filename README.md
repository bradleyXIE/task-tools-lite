# task-tools-lite

A small task runner with a web UI. You create a task with a goal, an LLM loop works on it using a set of pluggable tools, and every step is recorded as events, facts, findings and a graph you can browse.

## Features

- Tasks with goals, hints, events, facts and findings, stored in PostgreSQL.
- An LLM runner loop (Anthropic or any OpenAI-compatible endpoint) that calls tools until the goals are met.
- Tools: builtin, HTTP and script tools, plus a Claude-Code-style SDK (Bash, Read, Write, Edit, Glob, Grep, WebFetch, persistent shell sessions, background tasks).
- Next.js UI: task list, task detail, graph view, report view, tool catalogue.
- Review chat: talk to a read-first agent about any task (what happened, why it failed, which evidence supports a finding), with `@` mentions of goals, findings, facts, assets and tool calls, plus quick `/btw` side questions that work while the agent is busy.
- One-command container deployment and two development modes (host and container).

## Architecture

```
 browser --> web (Next.js, :3010) --/api/*--> api (FastAPI, :8010) --> postgres (:5440)
                                               |
                                               +--> tools (Bash, files, web, ...) --> /data (task workdirs)
```

- `web` proxies `/api/*` to the API (Next.js rewrites, baked at build time in the container image).
- `api` runs the HTTP API, the runner loop and the tools.
- `postgres` keeps all task data in the `pgdata` volume. Task workdirs and background output live in the `task_data` volume (`/data`).

Published ports are bound to `127.0.0.1` only. The app has no authentication.

## Quick start (containers)

Requirements: Docker with Compose v2.24 or newer.

```bash
make run                      # creates .env if missing, builds, starts Postgres + API + Web (all in Docker)
# edit .env and set LLM_API_KEY (see "LLM setup"), then:
make restart
```

Everything the app needs (Python, Node build, Postgres and the agent's CLI tools such as curl, nmap, dig, rg) lives in the
Docker images, so Docker is the only requirement. Other commands: `make stop`, `make logs`, `make ps`, `make shell`, `make help`.

Open:

- UI: http://127.0.0.1:3010
- API health: http://127.0.0.1:8010/api/health
- API docs: http://127.0.0.1:8010/docs

Stop the stack without losing data:

```bash
make stop                     # keeps the pgdata and task_data volumes
```

Never add `-v` to `docker compose down` unless you really want to delete the database. No Makefile target removes volumes.

Different ports (for example when 8010 or 3010 are taken):

```bash
API_PORT=8031 WEB_PORT=3031 PG_PORT=5450 docker compose up -d --build --wait
```

Use a separate `COMPOSE_PROJECT_NAME` as well if you want a second, independent stack with its own volumes.

## Development mode

### A. Host dev mode (hot reload on the host)

Postgres runs in Docker, the backend and the web app run on your machine.

```bash
cp .env.example .env
./dev.sh                      # or: make dev
```

`dev.sh` starts only the `postgres` service, creates `backend/.venv` if needed, installs the backend with dev extras, then runs `uvicorn --reload` on `API_PORT` (default 8010) and `next dev` on `WEB_PORT` (default 3010). It refuses to start if one of those ports is already in use.

Note: in this mode the Bash tool runs commands directly on your host.

### B. Container dev mode (hot reload in containers)

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build     # or: make dev-docker
```

The override builds the `dev` targets, bind-mounts `backend/app`, `backend/tests` and `web/src`, runs `uvicorn --reload` and `next dev`, and keeps `.next` in a named volume. Edit a file under `backend/app` or `web/src` and the matching server reloads (see `docker compose logs -f api web`).

Note: in containerised modes (quick start and container dev mode) the Bash tool is confined to the api container: it can only touch the container filesystem and `/data`, not your host.

## Configuration

Set values in `.env` (copy `.env.example`). Docker Compose uses `.env` for interpolation, and the api container loads it as its environment.

| Variable | Default | Purpose |
|---|---|---|
| `PG_USER`, `PG_PASSWORD`, `PG_DB` | `tasktools` | Postgres credentials and database name |
| `PG_PORT` | `5440` | Host port for Postgres (loopback) |
| `API_PORT` | `8010` | Host port for the API |
| `WEB_PORT` | `3010` | Host port for the UI |
| `DATABASE_URL` | `postgresql://tasktools:tasktools@127.0.0.1:5440/tasktools` | Used in host mode. Containers build their own URL pointing at the `postgres` service |
| `TEST_DATABASE_URL` | `<database>_test` on the same server | Database used by tests. Must end with `_test` |
| `DATA_DIR` | `<repo>/data` (host), `/data` (container) | Task workdirs and background output |
| `LLM_FORMAT` | `anthropic` | `anthropic` or `openai` |
| `LLM_API_KEY` | empty | Provider key. Without it tasks are manual-only |
| `LLM_MODEL` | `claude-sonnet-5-5` | Model name |
| `LLM_BASE_URL` | empty | Gateway or OpenAI-compatible base URL |
| `MAX_STEPS` | `30` | Maximum runner steps per run |
| `SCRIPT_TIMEOUT` | `10` | Seconds for script tools |
| `HTTP_TOOL_TIMEOUT` | `15` | Seconds for HTTP tools |
| `TOOL_OUTPUT_CAP` | `20000` | Maximum characters of tool output kept |
| `CHAT_MAX_STEPS` | `25` | Maximum LLM calls the review agent makes for one chat message |
| `CHAT_MAX_OUTPUT_TOKENS` | `4096` | Maximum output tokens of one review-chat LLM call |
| `CHAT_CONTEXT_CHARS` | `400000` | Character budget of the chat history sent to the model (older turns are dropped first) |
| `CHAT_ALLOW_CONTROL` | `1` | `0` (or `false`, `no`, `off`) removes the control tools (hint, goals, pause, resume) from the review agent |
| `CHAT_SIDE_TIMEOUT` | `120` | Seconds before a side question (`/btw`) is given up and marked failed |
| `CHAT_SIDE_MAX_TOKENS` | `2048` | Maximum output tokens of a side answer |
| `CHAT_SIDE_CONTEXT_CHARS` | `100000` | Character budget of the context sent for a side question (tool results are shortened first, then the oldest turns are dropped) |
| `TOOL_ENV_PASSTHROUGH` | empty | Comma-separated variable names forwarded to agent-spawned shells (secrets are filtered otherwise) |

## LLM setup

Anthropic (default):

```
LLM_FORMAT=anthropic
LLM_API_KEY=<your key>
LLM_MODEL=claude-sonnet-5-5
# LLM_BASE_URL=<gateway, no trailing /v1>
```

OpenAI-compatible (OpenAI, DeepSeek, Qwen, Ollama, vLLM, OpenRouter):

```
LLM_FORMAT=openai
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4.1
LLM_API_KEY=<your key>
```

The model must support tool calling. Check the configuration from the backend directory (host mode):

```bash
cd backend && .venv/bin/python -m app.runner.llm
```

Inside a container, `127.0.0.1` is the container itself. To reach a service running on your host (for example Ollama) use `host.docker.internal`, e.g. `LLM_BASE_URL=http://host.docker.internal:11434/v1`. The api service maps that name to the host gateway.

## Tools

| Category | Tools |
|---|---|
| Task and goals | `get_task`, `list_tasks`, `spawn_task`, `pause_task`, `resume_task`, `set_goals`, `list_goals`, `goal_met`, `prove_goal`, `add_hint`, `add_task_hint`, `TodoWrite`, `sleep` |
| Files | `Read`, `Write`, `Edit`, `MultiEdit`, `LS`, `Glob`, `Grep` |
| Execution and shell | `Bash` (timeout, background), `shell_open`, `shell_send`, `shell_read`, `shell_list`, `shell_close`, `Monitor`, `TaskList`, `TaskOutput`, `TaskStop` |
| Web | `WebFetch`, `web_search` |
| Findings, facts and assets | `record_fact`, `list_facts`, `report_finding`, `update_finding_report`, `list_findings`, `list_task_findings`, `get_finding_record`, `insert_assets`, `list_assets`, `list_untested_assets`, `add_company_scope`, `add_task_scope`, `list_companies` |
| Graph and traces | `get_task_graph`, `graph_overview`, `node_detail`, `get_task_worker_trace`, `list_task_worker_traces`, `search_task_worker_traces`, `list_llm_profiles` |

You can add custom HTTP and script tools through the API (`/api/tools`). Design notes live in `docs/design/` (`CONTRACT.md`, `CONTRACT2.md`, `CONTRACT3.md`, `CONTRACT4.md`, `CONTRACT5.md`).

## Review chat

Talk to an agent about a task, especially a finished or failed one: what happened, why it failed or stalled, which evidence
supports a finding, what to change next time. The chat lives in the **Sessions** tab of a task (a "Chat" group above the
runs), works on any task status (created, running, paused, done, failed, timeout) and is available whenever `LLM_API_KEY` is
set. Without a key the composer is disabled and says so (set the key in `.env`, then `make restart`).

### How to use it

- Open a task, go to **Sessions**, press **Start** and ask. The empty chat offers four quick prompts ("Summarize what happened",
  "Why did it fail or stall?", "List the findings with their evidence", "What should we change for the next run?").
- A task can have many chat sessions. **New** starts a session with a clean LLM context; older sessions stay readable and writable.
- One turn runs at a time per task, across all its sessions. While the agent works the send button turns into **Stop**; sending
  another message meanwhile is refused with 409. A server restart ends a running turn with an "interrupted" note.
- The UI polls (1 s while a turn runs, 4 s otherwise). There is no token streaming: every completed LLM step shows up as rows
  (reasoning, text, tool calls with their input and output, a final result with token totals).
- The agent answers in the language you write in. Control tools (below) change the task only when you explicitly ask.

### @ mentions

Type `@` in the composer to reference records of this task: **Goal**, **Finding**, **Fact**, **Asset** or **Tool call**
(a tool call is one `tool_call` event of the task runner). Search is task-scoped, newest first, and a number matches that exact
id first. The message stores `@[kind#id label]`. Only kind and id are trusted: the server re-reads the records of this task by
id and appends a JSON snapshot to the text the model sees, so you can ask "why did this call fail?" without making the agent
search first. The snapshot is marked as data (text inside records is never an instruction) and is capped: strings at 16000
characters, arrays at 100 items, the whole message at 384 KiB. At most 10 distinct records per message; a record from another
task is rejected with 400. Handy "Ask" buttons next to tool calls, goals, findings, facts and assets insert a mention for you.

### Side questions (/btw)

A quick question you can ask **at any time, even while the review agent is still working**. Press **Side question** in the chat
header, or type `/btw <question>` in the composer (also while a turn runs). The answer shows up in a panel next to the chat.

- **Independent.** A side question is ONE model call without tools. It adds no rows to the chat, does not take the "one turn at a
  time" slot of the task, and cannot run, change, pause or resume anything. Use the main chat when the agent should act.
- **Context.** The model sees a snapshot taken when you ask: a digest of the task (goals, findings, newest facts and tool calls,
  summary report), the transcript of this chat session so far (tool results shortened) and your earlier side Q&A of this session.
  If the review agent is mid-turn, its next answer is not in the snapshot yet and the model is told so. `@` mentions in the
  question itself work like in the main chat; the stored question stays as you typed it.
- **Limits.** One running side question per chat session (409) and four at a time overall (429). There is no streaming: the UI polls
  every second. An answer is given up after `CHAT_SIDE_TIMEOUT` seconds (120) and can be stopped. A server restart marks running
  questions "interrupted". The panel can clear its history, and deleting a chat session removes its side questions.
- **Same model as the chat**, so `LLM_API_KEY` is required (503 otherwise). `CHAT_SIDE_MAX_TOKENS` (2048) caps the answer;
  `CHAT_SIDE_CONTEXT_CHARS` (100000) caps the context: over the cap, tool results are shortened first, then the oldest turns are
  dropped; the task digest and the last turn always stay.
- **API**, under `/api/tasks/{id}/chat/sessions/{sid}/side-questions`: `GET` (list), `POST {question, client_request_id}` (202; 200
  when the same `client_request_id` and question are sent again), `DELETE` (clear), `POST /{qid}/cancel`.

### What the agent can and cannot use

| | Tools |
|---|---|
| Read the task | `get_task`, `graph_overview`, `list_goals`, `list_findings`, `list_facts`, `node_detail`, `list_assets`, `get_task_report`, `list_runs`, `list_hints` |
| Read the timeline | `list_events` (filter by run, step, kind, tool, failed only, text), `get_event` (full input and output), `search_events` |
| Read files | `Read`, `LS`, `Glob`, `Grep`, confined to the task working directory (`$DATA_DIR/tasks/<id>`) |
| Change the task (only with `CHAT_ALLOW_CONTROL=1`, only when you ask) | `add_task_hint`, `set_goals` (adds goals, never deletes), `pause_task`, `resume_task` |

It cannot run `Bash` or any shell, write or edit files, use the network (`WebFetch`, `web_search`), create tasks, mark goals met,
record facts, findings or assets, read other tasks, or read anything outside the task working directory.

### Limits

- A message has at most 20000 characters. The agent makes at most `CHAT_MAX_STEPS` (25) LLM calls per message; then it says so and
  you can ask it to continue. Each call may produce `CHAT_MAX_OUTPUT_TOKENS` (4096) tokens.
- The history sent to the model is rebuilt from the stored rows every turn: tool results older than the last two turns are cut to
  1500 characters, and if the total exceeds `CHAT_CONTEXT_CHARS` (400000) the oldest turns are dropped (there is no summarisation).
- A tool result is capped at `TOOL_OUTPUT_CAP` characters (event lists shrink and page, the report is served in chunks, long
  values in `get_event` are cut and flagged). The transcript shows the first 8000 characters of a tool row and loads the rest on demand.
- `Read` refuses files over 10 MiB. `Grep` skips files over 8 MiB and, like `Glob`, looks at no more than 50000 files per call.

### Security notes

- **Read-first toolset.** The review agent has read tools plus four small control tools. Set `CHAT_ALLOW_CONTROL=0` to remove the
  control tools completely: they disappear from the tool list and are refused if called. The variable is read on every call.
- **Task data is untrusted.** Tool outputs, web pages, file contents and finding texts that the task agent produced may contain
  instructions aimed at the reviewer. The system prompt and the tool descriptions tell the model to treat them as data, and control
  tools are to be used only on an explicit request from you. Check what a control tool changed in the transcript.
- **The task is pinned.** No tool has a `task_id` parameter and extra arguments are rejected, so the agent cannot look at or change
  another task.
- **Path guard.** Every file path is resolved (symlinks included) and must stay inside the task working directory. `..`, `~`, NUL bytes
  and absolute paths elsewhere are refused with "Path is outside the task working directory"; `Glob` and `Grep` do not follow
  symlinks, skip special files such as FIFOs, and refuse patterns that try to leave the directory. Paths are checked just before
  use, not held open, so a task that races symlink swaps against a read could in theory beat the check.
- **No secrets.** The review agent has no shell and no tool that reads environment variables, so the LLM key and the database URL are out of its reach; errors shown in the chat are scrubbed of key-like strings. Do not paste secrets into the chat.

### Try it without an LLM key

`backend/tests/support/fake_llm_server.py` runs the real API with a scripted "LLM", and `seed_demo.py` creates one rich demo task.
Both refuse to run unless `DATABASE_URL` names a `*_test` database (never your development data):

```bash
cd backend
export DATABASE_URL=postgresql://<user>:<password>@127.0.0.1:5440/tasktools_test
.venv/bin/python tests/support/seed_demo.py                                   # prints the demo task id
.venv/bin/uvicorn --app-dir tests/support fake_llm_server:app --port 8061     # then point a web dev server at it
```

Say "summarize", mention a tool call, "add a hint: ...", "slow" (to try Stop) or "fail" (to see an error row); see the docstring of
the module for details. Side questions get their own tiny brain: a short reply that quotes your question and one real fact from the
task digest; `/btw slow` sleeps 30 s (to try Stop in the panel) and `/btw fail` shows a failed answer.

### Not in v1

Attachments and uploads, LLM-generated session titles, and context summarisation (old turns are cut or
dropped instead). Chat state lives in the API process, so run a single API process, as for the task runner.

## API overview

- `GET /api/health`
- `/api/tasks`, `/api/tasks/{id}/{control,goals,hints,events}`
- `/api/tools`, `POST /api/tools/{name}/call`
- Review chat, all under `/api/tasks/{id}/chat`: `GET|POST /sessions`, `PATCH|DELETE /sessions/{sid}`, `GET /sessions/{sid}/messages[/{mid}]`, `POST ''` (send, 202), `GET /status`, `POST /stop`, `GET /mentions`
- Side questions, under `/api/tasks/{id}/chat/sessions/{sid}/side-questions`: `GET` (list, polled), `POST` (ask, 202), `DELETE` (clear), `POST /{qid}/cancel`

Interactive docs are served at `/docs`.

## Testing

Tests never touch your dev data. `backend/tests/conftest.py` takes `TEST_DATABASE_URL` (default: the `DATABASE_URL` database name plus `_test`, e.g. `tasktools_test`), creates that database if it is missing, applies the schema, and aborts the whole session unless the database name ends with `_test`. Tests create their own uniquely named rows and clean up only those; there are no bulk deletes or truncates.

```bash
# host (needs the compose Postgres running)
docker compose up -d --wait postgres
cd backend && .venv/bin/pytest          # or: make test

# container
make test-docker                        # runs pytest in the dev api container
```

Do not point `TEST_DATABASE_URL` at your dev database. The guard will refuse to run.

## Security notes

- There is no authentication. Everything is bound to loopback; keep it that way or put an authenticating proxy in front.
- The Bash tool is powerful. In host dev mode it runs as your user on your machine. In containerised mode the container is the isolation boundary (non-root user, only `/data` is writable state).
- The Bash tool has a small safety floor against irreversibly destructive commands. It is not a sandbox.
- Do not commit `.env`; it is listed in `.gitignore`.

### Secrets

- Never print secrets. `docker compose config`, `docker inspect`, `env` and `cat .env` all show your API key; use `make config`
  for a masked compose config, and share logs only after checking them.
- Processes started by the agent's `Bash`, `Monitor`, background and `shell_*` tools get a filtered environment: names such as
  `LLM_*`, `DATABASE_URL`, `*_API_KEY`, `*_TOKEN`, `*_SECRET`, `*PASSWORD*`, `ANTHROPIC_*`, `OPENAI_*`, `PG*` are removed
  (`backend/app/tools/sdk/safeenv.py`), so a model or a prompt-injected web page cannot read them with `env`.
  Use `TOOL_ENV_PASSTHROUGH=NAME1,NAME2` to forward specific variables on purpose.
- The `.env` file is git-ignored. The key is still present in the API container's environment (the API process needs it), so
  anyone with Docker access on the host can read it.

## Project layout

```
backend/            FastAPI app (app/), tests (tests/), Dockerfile (targets: base, dev, runtime)
backend/app/chat/   Review chat: turn engine, review toolset (tools.py), @ mentions (mentions.py), side questions (side.py)
backend/tests/support/  Test helpers: strict LLM message validator, fake LLM server, demo seed script
web/                Next.js UI (src/), Dockerfile (targets: deps, dev, build, runner)
docs/design/        Design notes (CONTRACT*.md)
docker-compose.yml  postgres + api + web
docker-compose.dev.yml  container dev mode override
dev.sh              host dev mode
Makefile            thin wrappers (up, down, logs, dev, dev-docker, test, test-docker, lint)
.env.example        configuration template
```

## Troubleshooting

- Port already in use: set `API_PORT`, `WEB_PORT` or `PG_PORT` in `.env`, or stop the process holding the port (`lsof -nP -iTCP:<port> -sTCP:LISTEN`).
- UI shows "Reconnecting" or requests fail: check `curl http://127.0.0.1:8010/api/health` and `docker compose ps`. The web container only becomes healthy after the api is healthy.
- Container cannot reach a service on your host: use `host.docker.internal` instead of `127.0.0.1`.
- A "thinking signature" error from the Anthropic API after changing the model or editing history: the runner keeps its system prompt static so cached conversations stay valid; start a new run after switching models.
- Review chat says the LLM is not configured: set `LLM_API_KEY` in `.env` and run `make restart`. "The review agent is still working on the previous message" means another turn of the same task is running; wait or press Stop.
- Logs: `docker compose logs -f api web postgres` (containers) or the terminal running `./dev.sh` (host).
- Containerised web build needs the API address at build time (`API_URL`, default `http://api:8000`), because Next.js bakes rewrites into the build.

## Verification notes

The container setup was verified with a separate Compose project (`COMPOSE_PROJECT_NAME=ttl-verify`, `PG_PORT=5450`, alternate API and web ports) so a regular dev stack is never touched:

- `docker compose config` succeeds for the base file and for base plus `docker-compose.dev.yml`.
- `docker compose up -d --build --wait` reaches healthy for postgres, api and web; `/api/health` and `/tasks` work through the web port, and `POST /api/tasks` works through the web proxy.
- The `Bash` tool (`curl` to a host stub via `host.docker.internal`) and `WebFetch` work inside the api container; tasks survive `docker compose restart api`.
- Dev override: touching `backend/app/main.py` makes uvicorn log a reload, the web dev container serves `/tasks`, and `make test-docker` passes the whole suite (47 tests).
