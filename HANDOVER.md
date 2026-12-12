# opencloddie handover — 2026-12-12

This is the working handover for the current chat session. Read this before
clearing context. It records the current deployment, what was built and fixed,
the traps we hit, and the next steps.

## Handover snapshot (2026-12-12)

- **You can clear context.**  Production is healthy on **0.6.23**; both
  in-container `/healthz` listeners return `0.6.23`.
- **Source:** `main` is clean and matches both remotes at this handover
  commit.  The release commit is `f6c3a93`, tag `v0.6.23` on both remotes.
- **Tests:** 191 passed / 2 skipped for the release.  The release, CI and
  CodeQL workflows are green.
- **Deployed image:** local registry `:latest` = `:0.6.23` = `:f6c3a93`
  (`51c5cdabe115`); GHCR has multi-arch amd64/arm64.
- **Live feature:** subagent board plus quick-send macros.  The current
  session's runner/agent predate 0.6.23 and keep their process until
  restarted; this does not affect the hub or web board.
- **First action after clearing:** read “Current state” and
  “Subagent board”; test the board in the live chat.  Do not release or
  deploy again without an explicit request.

## Current state

- **Production**: https://oc.dustify.com, container `opencloddie-opencloddie-1`,
  image `r.dustify.com/opencloddie:latest` (the 0.6.23 build `51c5cdabe115`,
  also tagged `:0.6.23` and `:f6c3a93`), healthy (`/healthz` via the
  container → `{"ok":true,"version":"0.6.23","mode":"web"}`).  opencode chat
  is still off in production because `chat.clients` keeps its default
  `["claude"]`; enabling it is a config change plus a restart.
- **Source**: `~/src/opencloddie`, branch `main`.  Release `f6c3a93` (tag
  `v0.6.23`) is pushed to both remotes; `main` matches `origin` and `github`.
  The release includes the subagent board (`88de769`), quick-send macros
  (`34217d2`) and the pre-release handover (`80a892b`) on top of the 0.6.22
  release `28419a4` (tag `v0.6.22`).  Older release commits are `0517c77`
  (`0.6.21`), `11ed552` (`0.6.20`) and `9421541` (`0.6.19`).
- **Working tree**: clean after the post-deploy handover commit.  0.6.23
  ships the **subagent board** and the quick-send macro buttons; it also
  retains per-user **custom chat macros** (server store, schema v5, header
  Macros control) and **whole-number OpenCode quota labels** from 0.6.22.
  **Tier 3 v1** (opencode native structured web chat) shipped in 0.6.21.
  Tier 1 + 2 (`ddd7267`) shipped in 0.6.19; 0.6.20 is the client-switch
  ordering fix.
- **Tests**: full suite **191 passed, 2 skipped** (~114–119s), run for the
  0.6.23 release and again by the release helper.  The new
  `test_chat_subagents.py` covers the derived index, names, nested records,
  status transitions, reset, pagination and owner checks.  The suite still
  includes the Tier 3 SSE/normalization/contract/gating tests,
  `StreamShutdownTest`, and the opencode chat end-to-end test.  Browser QA
  for the board ran in headless Chromium at 1400×900 and 390×844 (auto-open,
  tiles, inline labels, mobile list/detail and no JS errors); there is no
  automated JS test harness.  The 0.6.21 release run was 182 passed /
  2 skipped.
- **Release**: `v0.6.19` failed its GitHub Release workflow in the test step
  (`test_opencode_env_and_run` assumed `claude` was on PATH); no 0.6.19
  assets/GHCR were published and the tag remains.  `v0.6.20` fixed the
  ordering and made that assertion deterministic.  `v0.6.21`, `v0.6.22` and
  `v0.6.23` are green across Release, CI and CodeQL.  `v0.6.23` has the
  client, wheel and sdist on the GitHub Release; GHCR published multi-arch
  amd64/arm64 with provenance.
- **Compose**: `~/compose/opencloddie/compose.yml` is pinned to
  `r.dustify.com/opencloddie:latest`. Deploys retag `:latest` to the newly built
  image and recreate; the compose file does not need editing per release.
- **Local client**: `~/.local/bin/opencloddie` is **0.6.23**, installed from
  the deployed `/install/opencloddie`.  The current session's live runner and
  agent were started before this release and keep their 0.6.22 process until
  restarted; the hub and web assets are 0.6.23, so the board is live.  Other
  sessions' client versions may differ.
- **Session**: the current chat session; cwd `~/src/opencloddie`.  Current mode
  is **chat**; chat history is preserved in the hub and permission mode is
  `auto`.
- **Next action**: use the subagent board in the live chat.  The desktop rail
  auto-opens when the preference is on; the activity badge opens it after
  completion, and inline `Task`/`Agent` blocks have **Open**.  Mobile uses the
  full-screen list/detail view.  The 2026-12-01 manual-matrix pass covered
  text/tool, all three mailbox MCP tools, image rejection, project/shared
  isolation, private-serve crash recovery, TUI detach/reattach, a 20-turn
  soak and key revocation (results below); no code change was required.
  Remaining optional items: multi-model families need additional production
  keys, a multi-hour (not just 20-turn) memory soak, and message-history
  reconciliation after an SSE reconnect (durable-log gap replay is not
  viable; see “Tier 3 v1 durable-log finding”).  Do not bump the version,
  tag, release or deploy again without an explicit request.

### Resume checklist for the next session

1. `cd ~/src/opencloddie && git status` — expect a clean tree and `main`
   matching both remotes at this handover commit; `v0.6.23` points at
   `f6c3a93`.  The release includes `88de769` (subagent board), `34217d2`
   (quick-send macros) and `80a892b` (pre-release handover).
2. Read the “Subagent board”, “Quick-send macro buttons”, “Tier 3 v1” and
   “0.6.23” sections below, then run `./scripts/test.sh` (191 passed /
   2 skipped; the tmux kill test may need one rerun).
3. Quick sanity check of the board surface:
   `python3 -m unittest tests.test_chat_subagents tests.test_chat_assets -v`.
   In the live app, open a session with a `Task`/`Agent` call and check the
   desktop rail, inline **Open**, mobile list/detail, finished collapse and
   `/clear`.
4. Live QA for opencode is done (round 2): text/tool, permission,
   form/cancel, interrupt, 10-turn memory soak and browser QA all passed; the
   image-attach gating gap is fixed.  To reproduce the harness, see
   “Reproduce the live-QA harness” below.  To try it by hand, set
   `"chat": {"clients": ["claude", "opencode"]}` in the server config,
   restart, install the client, then
   `opencloddie run --chat --client opencode -n <name>` and open the web chat.
5. Production is **0.6.23** with opencode chat **off** by default, running
   image `51c5cdabe115` (tagged `:latest`, `:0.6.23` and `:f6c3a93`).
   `/healthz` reports 0.6.23 and `/subagents.js` is served.  The former open
   item, `GET /api/experimental/session/{id}/log` replay semantics, is
   resolved (endpoint inactive under `opencode serve`; see the finding
   section) and recorded in `docs/OPENCODE-CLIENT.md` § 3.9.  Enabling opencode
   chat, a further release, or another deploy needs the user's explicit
   request.

## Subagent board (released and deployed 2026-12-12)

Commit `88de769`, included in release `f6c3a93` / tag `v0.6.23`.  No schema
migration.  The hub projects `Task`/`Agent` tool-use blocks and their child
events (`parent_tool_use_id`) from `chat_events`; the name prefers the Task
`description`, then `subagent_type`.  The matching parent `tool_result` closes
a subagent; an unfinished subagent from a previous turn or an idle/offline
session is shown as `interrupted`.

- **Endpoints:** `GET /api/sessions/<id>/chat/subagents` returns
  `{subagents, active_count, total, last_seq}`.  `GET
  /api/sessions/<id>/chat/subagents/<id>?limit=200&before_seq=N` returns the
  prompt, direct child events, `has_more` and `oldest_seq`.  Both are
  owner-only and go through the existing chat-client gate.
- **Desktop:** the main conversation stays in the left pane and the subagent
  rail is on the right (35%, 320–460px).  Active subagents get boxes; the
  first four are expanded, finished boxes collapse to their header.  Boxes
  can be expanded or focused.  Nested subagents stay as an inline row inside
  the parent and get a box only when opened/focused.
- **Mobile/narrow (<980px):** the same view becomes a full-screen overlay;
  list of boxes, tap for detail, back/close.  No auto-open on narrow; the
  header badge is the entry point.
- **Entry points:** the existing activity badge is now a button and remains
  after completion (`1 subagent` / `N subagents`); inline subagent blocks add
  a name/type/status row with **Open**.  The open/closed preference persists
  in `localStorage`; desktop auto-opens when the preference is on.
- **Files:** `opencloddie/chat.py` (derived index), `opencloddie/db.py`
  (`chat_events_all`), `opencloddie/httpd.py` (routes/static),
  `opencloddie/web/subagents.js` (new board), `chat.js`, `chat.css`,
  `index.html`, `tests/test_chat_subagents.py`, `tests/test_chat_assets.py`,
  docs/CHANGELOG/README.
- **Verification:** 191 passed / 2 skipped; headless Chromium at 1400×900 and
  390×844 exercised auto-open, one expanded active slot, finished collapse,
  inline labels, mobile list/detail and no JS errors.  No JS test harness
  exists; the browser pass is manual/reproducible with a fake ChatView/API
  page.  Deployed as 0.6.23; production `/healthz` reports 0.6.23 and serves
  `/subagents.js` (42,715 bytes), `/chat.js` (contains `SubagentBoard`) and
  `/chat.css` (contains `.chat-subagents`).

## Quick-send macro buttons (deployed 2026-12-02, committed 2026-12-12)

Commit `34217d2`.  Built from the working tree on top of 0.6.22 (image
`261e5bd12d24`, tagged `:latest` and `:0.6.22`; container recreated; both
health endpoints report 0.6.22).

- The chat header now renders one small pill button per macro — the built-in
  `clear` first, then each saved macro — immediately before the **Macros**
  management link.
- First click **arms** the pill (accent border/background,
  `aria-pressed="true"`, tooltip “Click again to send”); the second click
  sends the macro body directly through the same WebSocket/REST path as the
  composer (`dispatchContent`).  The composer, its draft and attachments are
  untouched, and there is no pre-fill.
- Arming one macro replaces any other armed macro.  Arming is cleared by a
  normal send, a session switch, or opening the Macros manager.
- Macros auto-load when a chat session renders (deduped, quiet on failure,
  retried when the manager opens) so the header pills appear without opening
  the dialog.  The dialog **Insert** action still fills the composer for
  review, as in 0.6.22.
- Files: `opencloddie/web/chat.js`, `opencloddie/web/chat.css`,
  `CHANGELOG.md` (`[Unreleased]`) and this handover.  No server/schema
  changes.
- Verification: full suite 185 passed / 2 skipped; the macro click flow was
  not browser-tested at deploy time (the later board browser pass was
  separate).  After deploy, the in-container `/healthz` endpoints were
  healthy and the served `/chat.js` and `/chat.css` contain
  `chat-macro-quick`; assets are served `Cache-Control: no-cache`.
- Live check to do: in the web chat, click `clear`/`handover` once (pill
  turns green), click again (message sends, composer draft unchanged); open
  **Macros** and confirm Insert still fills the composer.

## 0.6.23 — subagent board and quick-send macros (released 2026-12-12)

Release commit `f6c3a93`, tag `v0.6.23` on both remotes.  Release, CI and
CodeQL green.  GitHub Release has the client (`287,605` bytes), wheel
(`opencloddie-0.6.23-py3-none-any.whl`) and sdist
(`opencloddie-0.6.23.tar.gz`); GHCR published multi-arch amd64/arm64 with
provenance (`sha256:136293…` index).  The local registry image is
`r.dustify.com/opencloddie:latest` = `:0.6.23` = `:f6c3a93`
(`51c5cdabe115`, registry digest `sha256:8c164c…`).

- **Subagent board** (`88de769`): see the section above.  Claude
  `Task`/`Agent` calls get a desktop main+rail board, a mobile list/detail
  sheet, inline named/status headers with **Open**, a persistent activity
  badge after completion, and owner-only derived endpoints.  No schema
  change.
- **Quick-send macros** (`34217d2`): header pills arm on first click and send
  on second without touching the composer.  This was previously deployed on
  top of 0.6.22; 0.6.23 is the first tagged release containing it.
- **Verification:** 191 passed / 2 skipped (release run and helper run).
  Production container `opencloddie-opencloddie-1` is healthy; in-container
  `/healthz` on both listeners returns `{"ok":true,"version":"0.6.23"}`.
  `/subagents.js`, `/chat.js` and `/chat.css` contain the board; the local
  client was updated to 0.6.23 from `/install/opencloddie`.
- **Deployment:** compose remains pinned to `r.dustify.com/opencloddie:latest`
  and was recreated; no compose edit.  The current session's running
  runner/agent remain on their pre-update process until restarted, but the
  hub and served web assets are 0.6.23, so the board is live.  opencode chat
  remains off by default.

## 0.6.22 — custom chat macros and quota labels (released 2026-12-01)

Released in `28419a4` (tag `v0.6.22`) and deployed.  Both are web-side; the
hub and schema changes are live in the 0.6.22 container (schema v5).

- **Custom chat macros (v1).**  Per-user saved prompts in a new
  `chat_macros` table (schema **v5**, additive).  Endpoints `GET/POST
  /api/macros` and `PATCH/DELETE /api/macros/<id>`; names are trimmed, a
  leading `/` is stripped, names are unique per user case-insensitively, and
  limits are 64 chars/name, 20,000/body, 100/user.  The chat header gained a
  **Macros** control that lists saved macros plus the native **`/clear`**
  built-in.  Selecting a macro only fills the composer (confirming before it
  replaces a draft); nothing is sent until Enter.  No auto-send, action
  macros, chained sequences, MCP/shell calls, or slash autocomplete.  The
  2026-12-02 follow-up above later added header arm-then-send buttons,
  deployed without a release.
- **Usage labels.**  OpenCode quota percentages now render as whole numbers
  (`28%`), with `<1%` for a nonzero value under 0.5%, instead of one decimal.
  The label, tooltip and accessible name use the same format.

Files touched in `a892aec`: `opencloddie/db.py`, `opencloddie/httpd.py`,
`opencloddie/web/app.js`, `opencloddie/web/chat.js`,
`opencloddie/web/chat.css`, `tests/test_api.py`, `tests/test_chat_db.py`,
`tests/test_db.py`, plus `CHANGELOG.md`, `docs/API.md`,
`docs/ARCHITECTURE.md`, `docs/BACKLOG.md`, `docs/DEVELOPMENT.md`,
`docs/RELEASE.md` and this handover.  The feature landed in `a892aec` and the
release commit is `28419a4` (tag `v0.6.22`).

Verification: full suite **185 passed, 2 skipped** (~110s; three new tests
cover macro DB scope/CRUD, API CRUD/validation/per-user isolation, and CSRF).
The macros UI was exercised in headless Chromium (Playwright's cached
`headless_shell` under a transient `systemd-run --user` service with
`LimitAS=infinity`): 18 checks passed for header button, list, built-in
`/clear`, insert-only behavior, new/edit/delete, duplicate-name error, and
replace-draft confirmation.  The usage formatter was not browser-tested (no
server page was run); it is a small pure function in `app.js` and the API
tests still assert the unchanged numeric payload.  The browser harness is
`/tmp/oc-macro-qa/harness.html` (may be lost on reboot); it loads the real
`web/chat.js` with stubbed deps and was run as
`systemd-run --user --property=LimitAS=infinity --property=StandardOutput=file:...
--wait --collect -- <playwright headless_shell> --no-sandbox --disable-gpu
--disable-dev-shm-usage --allow-file-access-from-files --dump-dom
--virtual-time-budget=15000 file:///tmp/oc-macro-qa/harness.html`.

## OpenCode CLI compatibility — spec and Phase 0 (2026-11-30)

**Request:** spec out adding compatibility for the **opencode CLI**
(`sst/opencode`), distinct from the **OpenCode Go** inference upstream that
opencloddie already proxies.

**Decisions (locked by the user):**

1. Implement **all three tiers**: gateway-only config, managed TUI relay, and
   native structured web chat.
2. Target **opencode 2.x only**; 1.x is out of scope.
3. Tier 2 may use **`--continue`** (per-directory resume); precise session-id
   resume is not required for the TUI.

**Deliverable:** `docs/OPENCODE-CLIENT.md` (tracked in `ddd7267`) — full spec
with tier breakdown, file-level client/server work, security, test matrix,
risks, estimates and a reproduction appendix.  **Tier 1 + 2 are implemented
and released in 0.6.19** (0.6.20 fixes a client-switch ordering bug found by
CI).  **Tier 3 v1 is released in 0.6.21** behind `chat.clients`; see
“Tier 3 v1” below.

### Phase 0 spike — completed against opencode 2.4.3

The user installed the CLI at `~/.opencode/bin/opencode` (it is **not** on
`PATH`).  Verified, not assumed:

- **Config shape (2.4.3):** `providers` (plural), custom provider
  `package: "@opencode/ai/providers/anthropic-compatible"`, `settings.baseURL`
  ending in `/v1`, `models.<id>.modelID`, `limit.context/output`, and
  `capabilities`.
- **Gotcha:** `capabilities.reasoning` must be an **object**
  (`{"supported": false}`), not a boolean.  A boolean makes opencode drop the
  provider with `configuration normalization diagnostic ... kind=invalid` and
  the model reports `Model unavailable`.
- **Injection:** `OPENCODE_CONFIG=/path/config.json` works.
  `OPENCODE_CONFIG_CONTENT` (used by the 1.x SDK) is **not** recognized by
  2.4.3.  Source order is global dir → `OPENCODE_CONFIG` → project
  `opencode.json`, so set `OPENCODE_CONFIG_PROJECT_DISABLE=1` to stop a repo
  from overriding the provider/key.
- **Force the gateway:** `enabled_providers: ["opencloddie"]` plus
  `OPENCODE_DISABLE_FREE_MODELS=1` leaves only the gateway model in
  `opencode models`; otherwise opencode also offers its own free models.
- **Request shape:** `POST /v1/messages`, `x-api-key`,
  `anthropic-version: 2023-06-01`,
  `anthropic-beta: interleaved-thinking-2025-05-14`,
  `User-Agent: opencode/latest/2.4.3/cli`, `system` list, 12 built-in tools,
  `max_tokens` from the model limit.  opencode sets `x-opencode-session`
  automatically; the gateway uses it for affinity.  One user turn sends
  **two** upstream requests (title generation + the real turn).
- **Live gateway:** a prompt through `settings.baseURL =
  https://oc.dustify.com/v1` returned `gateway-ok` from OpenCode Go.  The beta
  header and opencode User-Agent were accepted.
- **TUI relay:** `opencode --standalone` renders in tmux under the existing
  16 GiB `ulimit -v`; it spawns `opencode serve --stdio --port 0`, and
  `tmux kill-session` reaps it.  `--continue` reused the same session id.
  `--standalone` is valid for the TUI but is rejected by `opencode serve`.
- **Mailbox MCP:** the 2.x `mcp.servers.<name>` local-server config works with
  the existing `__mcp` shim.  opencode exposed the tools through its code-mode
  `execute` tool and `tools.opencloddie.list_sessions({})` returned the real
  session list.  No shim change is needed.
- **Tier 3 server:** `opencode serve --hostname --port` uses HTTP Basic auth
  (username `opencode`, password from `OPENCODE_PASSWORD`) and publishes
  `/openapi.json` (520 KB, OpenAPI 3.1.0).  Verified `POST /api/session`,
  `POST /api/session/{id}/prompt`, `GET /api/event` SSE,
  `GET /api/session/{id}/message`, and the event sequence
  `session.execution.started` → `session.step.*` → `session.text.*` →
  `session.usage.updated` → `session.execution.succeeded` → `session.idle`.
  Permissions/replies, forms, revert, interrupt and the durable session log
  are documented in the OpenAPI and mapped in the spec.

### Tier 1 + 2 implementation (released in 0.6.19; 0.6.20 follow-up)

**Tier 1 (gateway-only config).**  `opencloddie env --client opencode` writes a
0600 `~/.config/opencloddie/opencode.json` and prints the `OPENCODE_*` env;
`opencloddie exec --client opencode -- ...` runs opencode with `--standalone`.
The config shape is the verified 2.4.3 one: `providers` (plural),
`@opencode/ai/providers/anthropic-compatible`, `settings.baseURL` ending `/v1`,
only the key's model, `limit` from the catalogue (`max_output_tokens`, default
32000), and `capabilities.reasoning` as an **object**.  The provider references
`OPENCLODDIE_API_KEY` via `env`; the key is never in the JSON.

**Tier 2 (managed TUI relay).**  `opencloddie run --client opencode`:

- `--client` is persisted in `sessions.json`; the fingerprint includes it;
  `ls` shows a CLIENT column.  A bare `opencloddie run` reuses the mapped
  session's client.  Explicitly switching a running session's client is refused
  with a stop-and-recreate message; a stopped mapping may switch and clears the
  old conversation marker.
- Binary resolution: `opencode_bin`, then `PATH`, then
  `~/.opencode/bin/opencode`; version gate requires opencode 2.x >= 2.4.3.
- A separate `write_opencode_runner` writes
  `~/.cache/opencloddie/opencode-<sid>.json` (0600, with `mcp.servers` using
  the existing `__mcp` shim) and a TUI-only runner:
  `opencode --standalone --model opencloddie/<model>` with `--continue` on
  restart; user `--continue`/`--session`/`--model` win.
- The runner exports `OPENCODE_CONFIG`, `OPENCODE_CONFIG_PROJECT_DISABLE=1`,
  `OPENCODE_DISABLE_MODELS_FETCH=1`, `OPENCODE_DISABLE_FREE_MODELS=1`,
  `OPENCODE_DISABLE_AUTOUPDATE=1`, and the opencloddie key.
- The agent sends `client`/`client_version` in hello; the server stores them in
  `sessions.metadata` (and `_update_meta` now merges instead of overwriting).
  `_public_session` exposes `client`/`client_version`.
- **Structured chat was Claude-only in the 0.6.19/0.6.20 release.**  Tier 3
  v1 now adds an opt-in opencode backend (`chat.clients`); the released
  servers still advertise `chat_clients=["claude"]` and return `chat: null`
  for opencode sessions.
- Server `/client/me` adds `features.clients`, `features.chat_clients` and
  `gateway_anthropic_base_url`; the model catalogue gains `tool_call`,
  `reasoning`, `attachment`, `max_output_tokens`.
- Runner marker is **v4**, so existing sessions upgrade once on next
  `opencloddie run` (Claude session id and mode survive).
- Web: a `tab-mode is-client` badge for non-Claude sessions; no chat toggle or
  chat-only metrics for opencode.

**Validated against the real binary** (`~/.opencode/bin/opencode` v2.4.3):
`opencode --standalone debug config` accepts the generated file (no
normalization diagnostics; `capabilities.reasoning` stays an object, provider
active, `enabled_providers` becomes a provider.use allow-list) and
`opencode --standalone models` lists only `opencloddie/deepseek-v4.1-flash`.
This was a config-only check; no gateway request or tokens were spent.

Tests added in `tests/test_client.py`: config shape/limits/capabilities, the
reasoning-object rule, base-URL fallback, config permissions, env, runner
generation (`--standalone`, `--continue`, user session override), version gate,
chat refusal, and a full CLI end-to-end opencode run against the test server
(session metadata `client=opencode`, `client_version=2.4.3`, `chat=null`).
Full suite: **164 passed, 2 skipped**.

### Tier 3 v1 — opencode native web chat (2026-12-01, released in 0.6.21)

**Flag.**  `chat.clients` (server config, default `["claude"]`); add
`"opencode"` to enable.  It drives `features.chat_clients`, the chat route
gate, and the session serializer.  With the flag off, every Claude behaviour
and the opencode TUI badge are unchanged.

**Design.**  The existing `__chat` command dispatches on the launch file's
`client`: Claude keeps `ChatRunner`; opencode uses `OpenCodeChatRunner`
(subclasses `ChatRunner`, reuses the socket/agent/durable-event plumbing).
The opencode pane supervisor gets a chat branch; the TUI branch remains
`opencode --standalone --continue`.  The chat runner:

- starts a private `opencode serve --hostname 127.0.0.1 --port <free>` with a
  random in-memory `OPENCODE_PASSWORD`, per-session `XDG_*` dirs, and 0600
  logs; waits for `/api/info`; creates/resumes a `ses_...` session and stores
  it as `client_session_id` in the launch (also mirrored to the historical
  `claude_session_id` field; no schema migration);
- consumes `/api/event` SSE with a stdlib parser (CRLF, multi-line data,
  double-encoded `Encoded` payloads) and reconnects with backoff;
- normalizes text/reasoning deltas and blocks, tool input/called/success/
  failed into `assistant_block`/`tool_result`; `execution.*`/`step.ended`/
  `idle` into `result`/`message_stop`/status; `permission.asked` into an
  auto-`once` reply plus a durable `notice`; forms into a notice plus DELETE;
  compaction into a notice.  Durable outputs use stable `oc:<event-id>` ids so
  replay cannot duplicate rows;
- supports `/clear` (creates a new opencode session and emits
  `conversation_reset` + a `result` with `local_command:"clear"`), interrupt,
  and text-only input (images rejected).  No approvals/forms/images/usage UI,
  rewind, or chat↔TUI handoff; the web hides those controls for opencode.

**Gating.**  `httpd._public_session` advertises opencode chat only when the
persisted `chat_state.mode != "tui"` (one-way; the TUI session keeps
`chat:null`).  `_require_chat_client` accepts configured clients and requires
chat mode for opencode.  The broker rejects `request_mode`, `request_config`
and `request_rewind` for opencode with 409.  The agent advertises
`features.chat` for opencode only in chat mode and refuses handoff.  A running
opencode TUI session cannot be switched to chat in place; use a different
`--name`.  The runner marker stays **v4** so existing Claude/opencode sessions
do not upgrade.

**Tests.**  `tests/test_opencode_chat.py` (SSE decoder, normalization,
contract against `tests/fixtures/opencode-2.4.3-openapi.json`, gating, and
`StreamShutdownTest` for the SSE close path) and
`tests/test_opencode_chat_e2e.py` (real client + `tests/fake_opencode_serve.py`
+ tmux + hub + chat WS: text/tool/permission notice, `/clear`, handoff 409,
runner/launch inspection).  `TestServer` gained an `overrides` argument.
Full suite 182 passed / 2 skipped.

**Verified against the real 2.4.3 binary on 2026-12-01 (no prompts, dummy
key):** `opencode debug paths` honours the per-session `XDG_*` overrides;
`opencode serve` starts on a loopback port and `/api/info` reports 2.4.3; the
raw `/api/event` frames are **data-only** (`data: {...}\n\n`, no `event:` line)
with `: heartbeat` comments, and the JSON is a plain object (not
double-encoded) — the parser handles both; `POST /api/session` accepts
`{id, model:{providerID:"opencloddie", id}}` and returns the session, the same
id is idempotent on retry, and `GET /api/session/{id}` works; SIGTERM stops the
private server.  Live-QA results are in “Tier 3 v1 live QA” below; the live
form/cancel, memory soak and browser QA were then covered in “live QA round 2”.

### Tier 3 v1 live QA — 2026-12-01 (real opencode 2.4.3)

Run against a separate working-tree server on loopback with
`chat.clients=["claude","opencode"]`; production was not read, reconfigured or
restarted.  Inference was chained through the production `/v1` using this
host's existing client key as the test user's upstream credential, so the
turns below were real model turns.

- **Text/tool turn**: a prompt returned the exact requested string; a shell
  tool call created a file and returned its contents.
- **Permission round-trip**: with a generated-config `permission` rule
  (`bash`/`shell: ask`), a tool call produced a real `permission.asked`; the
  runner replied `once`, emitted the durable “Auto-approved …” `notice`, and
  the tool continued and succeeded.  opencode 2.4.3's defaults allowed
  shell/write without asking, so the rule was needed to exercise the path.
- **Usage**: opencode recorded real upstream usage in its session messages
  (e.g. input 7784 / output 7 / cache read 384).  Tier 3 v1 ignores it
  (`capabilities.usage:false`, `result.usage:{}`) as designed.
- **Restart/resume**: killing the tmux pane and running
  `opencloddie run --chat --client opencode` again resumed the same `ses_…`
  id and answered a follow-up from the prior conversation.  The persisted
  launch file's `claude_session_id` mirror stays empty (only
  `client_session_id` is updated by `_persist_session_id`); resume uses the
  latter, so this is cosmetic but contradicts the “mirrored” wording.
- **Process-tree reaping**: `kill -TERM` to the pane process group during an
  active `sleep` turn reaped `__chat`, `opencode serve`, the pty daemon and the
  in-flight command in **5.6s**; the command did not complete.  Timing depends
  on the SSE close path below.
- **Not exercised in the first pass** (covered in round 2): a live form/cancel,
  a memory soak under the 16 GiB cap, and a browser pass over the
  notice/gating UI.

**Bug found and fixed: idle-shutdown SSE close could hang.**  The private SSE
connection is opened with `timeout=None`, and `_close_sse()` called
`resp.close()` while the reader thread was blocked in `read1(8192)`; `close()`
waited on the buffered reader's lock, so it returned only when the next SSE
bytes (a heartbeat) arrived.  Against the real server a SIGTERM to an idle
`__chat` took ~35s to log “chat runner stopped”, with the tree alive in the
interim.  With a silent stream (the fake E2E server sends no heartbeats) it
never returned, so **every E2E run leaked one `__chat` + fake `opencode serve`
+ pty tree**; 12 stale trees had accumulated here before cleanup (a fresh
isolated run added one more).  Confirmed with a stdlib micro-repro (`read1`
blocked + `resp.close()` never returns) and by SIGTERMing a real idle runner.

Fix: `OpencodeClient.stream()` now captures and returns the raw socket (the
connection clears `conn.sock` in `getresponse()`), and a new module-level
`shutdown_stream()` calls `shutdown(SHUT_RDWR)` before closing the response and
connection.  `_close_sse()` uses it, and the SSE loop only clears its slots if
they still hold that generation's objects.  Regression test:
`tests.test_opencode_chat.StreamShutdownTest` (silent SSE server + blocked
reader + shutdown must return in <2s).  Verified: the E2E run twice in a row
leaves zero `__chat`/fake-serve processes and no temp dirs; full suite **182
passed, 2 skipped**.  No version bump, release or deploy.

### Tier 3 v1 live QA round 2 — 2026-12-01 (form/cancel, interrupt, soak, browser)

Run on the same isolated loopback hub with `chat.clients=["claude","opencode"]`
and inference chained through production `/v1`; production was not
reconfigured.  (The hub's `gateway.upstream` must be the host root,
`https://oc.dustify.com`: the gateway appends the request path, so a `/v1`
suffix produced `/v1/v1/messages` and 404s.)

- **Text/tool turn**: real opencode 2.4.3 returned `QA-TEXT-OK` through
  client → hub → production `/v1`; `result.usage` stayed `{}` as designed.
- **Form/cancel**: a real form (`frm_…`) created through the private
  `opencode serve` API produced the durable notice “Interactive form … is not
  supported yet; cancelled”; the runner's DELETE left
  `GET /api/session/{ses}/form` empty.
- **Interrupt**: a `sleep 90` shell turn interrupted from the hub posted
  `/interrupt?resume=false`; the hub got `error: interrupted` and idle status,
  opencode reported “Command interrupted by the user” with an error
  tool_result, and no `sleep` process remained.
- **Memory soak**: 10 live turns, including large shell/read tool payloads.
  `opencode serve` stayed at ~6.3 GiB VSZ (9.8 GiB historical peak) and
  ~0.3 GB RSS; `__chat` ~0.49 GiB VSZ / 36 MB RSS; `__agent` ~0.27 GiB VSZ /
  36 MB RSS.  The 16 GiB `ulimit -v` was confirmed on the live tree.  This is
  a 10-turn soak, not a multi-hour one; opencode's `VmPeak` leaves less
  headroom than `VmSize` suggests.
- **Tool-result cap**: opencode's `shell` tool redirects large stdout to a file
  and its `read` tool pages output, so the runner's 64 KiB cap was not
  reachable through the default tools; it remains covered by unit tests.
- **Browser QA**: headless Chromium (Playwright's cached `headless_shell`) run
  under a transient `systemd-run --user` service with `LimitAS=infinity`,
  because the session's 16 GiB hard cap makes it trap in-process.  At 390×844
  and 1280×900 the opencode session showed OPENCODE + CHAT badges, a header
  without permission selector / Clear history / rewind / cost/ctx metrics, no
  handoff control, and a non-pulsing `.chat-status-row.is-notice` row (only
  `.is-status` animates).  The notice rendered at the top of a form-only
  session.
- **Gap found and fixed: image attachments were offered for opencode.**  The
  composer's “+ Image” button and file input were enabled for a non-Claude
  client; sending an image produced
  `error: opencode chat currently supports text only`.  `chat.js` now hides
  and disables the attach control for non-Claude clients and rejects
  pasted/dropped images with a toast.  Re-checked in the browser: the control
  is `hidden`, the transcript still renders, and the composer shows only Send.
  No JS test runner exists, so this is browser-verified rather than unit-tested.

#### Reproduce the live-QA harness

The round-2 harness used scratch files under `/tmp/oc-qa-tier3/` (may be gone
after a reboot); the recipe below is enough to rebuild it.

1. **Hub** (`start_hub.py`): `build_default_config(dev=True)`, bind web/api to
   `127.0.0.1:0`, then set:
   - `cfg["gateway"]["upstream"] = "https://oc.dustify.com"` — the **host
     root**: the gateway appends the request path, so a `/v1` suffix becomes
     `/v1/v1/messages` (404).  `auth_style` stays `bearer`.
   - `cfg["chat"]["clients"] = ["claude", "opencode"]`.
   - `cfg["web"]["dev_user"] = "<name>"` (loopback dev auth).
   - `ensure_user(name)`, then `set_opencode_key(user, encrypt_secret(api_key,
     cfg["secrets"]["master"]))` where `api_key` is this host's
     `~/.config/opencloddie/config.json` api key; then
     `create_api_key(user, "qa", "deepseek-v4.1-flash")`.
   - After binding, set `public_api_url`/`public_web_url` to the loopback
     ports.  Write a client config with **`server` = the API port** (that is
     where `/client/me` and `/agent/ws` live) and `web_url` = the web port,
     plus the generated api key, model and `opencode_bin`.
2. **Client**: run the **working-tree** script directly (the installed
   `~/.local/bin/opencloddie` is 0.6.22 and now has Tier 3, but the working
   tree keeps QA reproducible):
   `OPENCLODDIE_CONFIG=... XDG_STATE_HOME=... XDG_CACHE_HOME=... python3
   ~/src/opencloddie/opencloddie/client/opencloddie run --chat --client
   opencode -n <name> --no-attach -C <cwd>`.  The isolated `XDG_*` dirs keep
   launch/socket/cache files out of the real session's state.
3. **Web/API calls**: send `Remote-User: <name>` and, for state-changing
   calls, `X-OpenCloddie-Client: web` (the CSRF check rejects otherwise).
   Drive turns with `POST /api/sessions/<sid>/chat/input`, interrupt with
   `.../chat/interrupt`, and read events with `GET .../chat?after_seq=N`.
4. **Forms**: read `OPENCODE_PASSWORD` from `/proc/<opencode serve pid>/environ`
   (the pid/port are in `chat-<sid>.log`), use HTTP Basic
   `opencode:<password>`, and `POST /api/session/<ses>/form` with
   `{title, fields:[{key,title,type:"string"}]}`.
5. **Browser**: the session's 16 GiB hard rlimit makes Chromium trap
   in-process and `systemd-run --scope` inherits it.  Use a transient
   **service** instead: `systemd-run --user --unit=... --property=LimitAS=
   infinity --property=StandardOutput=file:... --wait --collect -- <headless
   shell> --no-sandbox --disable-gpu --disable-dev-shm-usage --dump-dom
   --virtual-time-budget=9000 <url>` (or `--screenshot=...`).  The cached
   binary is
   `~/.cache/ms-playwright/chromium_headless_shell-1200/chrome-linux/headless_shell`.

### Tier 3 v1 durable-log finding — 2026-12-01

The last open engineering question was the replay semantics of
`GET /api/experimental/session/{id}/log` (probe earlier returned only
`log.synced`).  **Resolved: the endpoint cannot replay events under
`opencode serve` in 2.4.3, so Tier 3 does not use it.**

- **Documented semantics** (`packages/core/src/bus.ts` and
  `packages/core/test/session-log.test.ts` at `v2.4.3`): replay durable
  events with `seq > after` in aggregate order, emit one `log.synced` marker
  with the captured watermark (which may exceed the last emitted seq because
  other durable events share the aggregate's sequence space), then continue
  live when `follow=true`; `follow=false` is a finite read.
- **Why it is empty under `serve`:** durable event *content* is written to
  `EventTable` only when the bus is configured with `persist: true`.
  `EventSequenceTable` is updated regardless.  The CLI's `ServerProcess.run`
  passes no `events` option (`packages/cli/src/server-process.ts`), so
  persistence is off; only embedded modes (e.g. `workerd`) pass
  `events: { persist: true }`.  There is no CLI flag or env var to enable it.
- **Empirical confirmation against real 2.4.3** (private loopback `serve`,
  isolated `XDG_*`, no prompts): `session.renamed` and
  `session.inbox.enqueued` reached `durable.seq` 1–3 on `/api/event`;
  `log?follow=false` with no `after`, `after=0`, `after=1` and `after=999`
  each returned only `log.synced` (with the correct watermark), and
  `follow=true` delivered no live events while new durable events were
  committed.
- **Consequence:** keep `/api/event` for live streaming and reconcile missed
  events from `GET /api/session/{id}/message` if gap recovery is ever needed.
  Durable-log gap replay is not viable in 2.4.x.  Documented in
  `docs/OPENCODE-CLIENT.md` § 3.9 item 2 and § 7.2.  No code change, version
  bump, release or deploy.

### Manual matrix pass — 2026-12-01 (real opencode 2.4.3)

Run against an isolated loopback hub with `chat.clients=["claude","opencode"]`
and the working-tree client; production was not reconfigured.  Results:

- **Text/tool**: exact text turn returned `QA-MATRIX-OK`; a shell tool wrote
  `qa-tool.txt` and a Read tool returned `QA-TOOL-OK`; normalized
  `assistant_block`/`tool_result` rows and the final result matched.
- **MCP**: all three mailbox tools worked through opencode's `execute` bridge —
  `check_mailbox` returned “Mailbox empty.”, `list_sessions` listed the QA
  sessions, and `send_session_message` queued a message to an offline session.
- **Image input**: the chat path is text-only by design; submitting an image
  content block produced a durable error (“opencode chat currently supports
  text only; image attachments are not available yet”).  The web hides the
  attach control for opencode (browser QA earlier).
- **Project-config isolation**: a hostile project `opencode.json` was present;
  the private server ran with `OPENCODE_CONFIG_PROJECT_DISABLE=1`, per-session
  `XDG_CONFIG_HOME`/data/state/cache, and a generated config exposing only the
  gateway provider/model.  A real turn still returned `QA-ISO-OK`; the hostile
  provider was not loaded.
- **Shared-service isolation**: a global `opencode serve --service` remained
  untouched; each chat session had its own private server on its own loopback
  port with its own XDG dirs/password.
- **Private-serve crash/restart**: SIGTERM to a private server caused the runner
  to start a new one on a new port, resume the same opencode session id, and
  answer `QA-RESTART-OK`.
- **TUI detach/reattach**: a TUI opencode session survived tmux attach, detach
  and reattach; the agent and session stayed online.
- **Longer soak**: 20/20 turns passed.  The private server stayed at ~6.6 GiB
  VSZ / ~10.2 GiB VmPeak / ~0.35 GiB RSS, under the 16 GiB cap.
- **Key revocation**: after revoking the QA client key, the next turn failed
  cleanly with “invalid or revoked opencloddie API key” and returned to idle;
  no hang or process leak.
- **Not covered**: the other model families (only the key's installed model is
  available; additional production keys would be required), a multi-hour soak,
  and message-history reconciliation after an SSE reconnect.  MCP listing
  remains lazy/UI-only; tool calls themselves are verified.

No code changes resulted from this pass; production remained 0.6.21 at the
time of the pass and is now 0.6.22, still with opencode chat off by default.

### Remaining open items (Tier 3 / manual QA)

- The live **approval round-trip**, **form/cancel**, **interrupt**,
  **10-turn memory soak** and **browser QA** are exercised (see the live-QA
  sections).  The image-attach gating gap found in browser QA is fixed.
- **Idle-shutdown SSE close hang**: found in the live QA pass and **fixed**
  (socket shutdown before close + `StreamShutdownTest`); the E2E no longer
  leaks a process tree.  See the live-QA section.
- `GET /api/experimental/session/{id}/log` replay semantics: **resolved**
  (2026-12-01) — the endpoint is inactive under `opencode serve`, so it is not
  used for gap recovery.  See “Tier 3 v1 durable-log finding”.
- Long-session memory: a 20-turn soak passed on 2026-12-01 (private server
  ~6.6 GiB VSZ, ~10.2 GiB VmPeak, ~0.35 GiB RSS, under the 16 GiB cap).  A
  multi-hour session remains worth checking before a long production run.
  `opencode mcp list` / `GET /api/mcp` returned no servers in the isolated
  probe even though the config loaded and tool calls worked; treat listing as
  lazy/UI-only and investigate only if the web UI needs it.
- Manual matrix against real opencode 2.4.3: the testable axes passed on
  2026-12-01 — text/tool, all three MCP tools, image rejection, project-config
  and shared-service isolation, private-serve crash recovery, TUI
  detach/reattach, a 20-turn soak and key revocation (see “Manual matrix pass”
  above).  Remaining: the other model families need additional production
  keys; a multi-hour soak is still worthwhile; SSE-reconnect message-history
  reconciliation is an optional code follow-up, not implemented.
- Tier 3 v1 (native structured chat) is **released in 0.6.21** behind
  `chat.clients`; see the dedicated section above for limits.
- **0.6.22 is released and deployed** with the macros and quota-label changes;
  Tier 3 v1 (default off) remains as released in 0.6.21.  The release commits
  and deploy are recorded in “Current state” above.

**Backlog:** the **Custom chat macros** item in `docs/BACKLOG.md` is now
implemented as v1 (released in 0.6.22); action/auto-send/chained macros and
slash autocomplete remain follow-ups.

## 0.6.17 — 2026-11-30

Two chat fixes were released in 0.6.17 and deployed. They touch:

- `opencloddie/web/chat.js`
- `opencloddie/web/chat.css`
- `opencloddie/web/chat-render.js`
- `opencloddie/client/opencloddie`
- `docs/CHAT-PROTOCOL.md` (result payload)
- `CHANGELOG.md` (Unreleased → Fixed)

### 1. CLI status rows are a live-only indicator

The symptom was a dashed `requesting` pill whose dot kept pulsing after the
turn finished, and old copies of it remained in the transcript (and returned
pulsing after reload).

Root cause: the CLI's `system/status` message is forwarded as a durable
`status` event and persisted in the JSONL log; the web appended every
non-`idle` status as a new row, and `.chat-status-row.is-status` has an
infinite `chat-pulse` animation. Nothing removed the row on completion.

Fix:

- `showLiveStatus()` keeps exactly one `.chat-status-row.is-status.is-live`
  row, updates its text in place, and moves it to the bottom.
- `clearLiveStatus()` removes it on `result`, `error`, a terminal
  (`idle`/`offline`/`error`) `state` frame, and `hello` when the turn already
  finished.
- Historical/replayed `status` events are skipped, so old pulsing rows do not
  come back.
- Durable informational rows (rate limit, compaction boundary, unsupported
  block) now use `kind: 'notice'`; their dot does not pulse. Handoff/rewind
  rows are unchanged.

### 2. “Turn complete” cost is the turn's cost, not the session total

The screenshot showed `$23.40 · 2,838 in · 1,791 out`. The token counts were
per-turn, but the cost was the CLI's cumulative session estimate.

Confirmed from the Claude Code 2.1.332 binary's embedded schema:

- `result.total_cost_usd` — *"Cumulative estimated cost in USD for this
  query() call … cumulative across turns in streaming-input sessions"*.
- `result.usage` — per-turn, main-agent-loop only.
- `result.model_usage_since_last_result` — per-result delta, keyed by model,
  each entry has `costUSD`. This is the correct per-turn cost.

Fix:

- `ChatRunner._on_result` forwards `model_usage_since_last_result`.
- `resultRow()` sums the entries' `costUSD` and uses that for the $ meta.
- Old stored events without the field show no turn cost rather than the
  session total.
- The header still shows the cumulative session cost, now with the tooltip
  “Estimated total cost for this session”.
- Caveat: for non-Anthropic gateway model IDs (`deepseek-v4.1-flash`,
  `qwen3.8-flash`, `glm-5.3-flash`, …) the CLI has no price row
  (`costBasis: "unknown"`) and guesses a default rate, so even per-turn costs
  are estimates there.

### Verification / state

- Full suite: **152 passed, 2 skipped** (94s) after these changes.
- `python3 -m py_compile opencloddie/client/opencloddie` passes.
- No node/deno/bun runtime in this environment, so the JS/UI behaviour was
  **not browser-tested**.
- Working tree was committed as `655b623`, tagged `v0.6.17`, pushed to both
  remotes, and deployed; production reports **0.6.17**.

## 0.6.18 — 2026-11-30

Release commit `382e40f`, tag `v0.6.18`; web-only changes:

- **Header activity badge** next to the model shows active subagent
  count/labels (including subagent output whose parent Task card is outside the
  loaded page) or the running tool (`tool: Bash`).  It clears on tool/turn
  completion, error, idle, new turn, handover and `/clear`, and survives session
  tab switches.
- **Timeline rows keep their height**: `.chat-timeline > * { flex: 0 0 auto; }`
  stops tall subagent/nested blocks from squeezing overflow-hidden cards into
  thin strips.
- **Orphan tool results** (subagent output whose parent tool card is outside the
  page) are real `<details open>` cards with a working summary, not unclickable
  thin divs.

Verification: 152 tests; production 0.6.18 healthy; the live session snapshot at
390×844 showed the activity badge, an orphan result as a 85 px open details row,
zero thin timeline children, no header/page overflow and no page errors.  The
release, CI and CodeQL workflows are green; GitHub Release and GHCR multi-arch
assets are published.

## Important: the “handover” mix-up

“Handover” was interpreted as the project's chat↔TUI mode handoff, and a
detached job ran:

```
POST /api/sessions/<session-id>/chat/mode
{"mode":"tui","force":true}
```

That switched the session from chat to the terminal at 19:43 UTC. It was then
switched back to chat. Nothing was lost: the same Claude conversation was
resumed throughout. The intended meaning was this written handover document.
Log: `/tmp/oc-handover-tui.log`. This document was included in the 0.6.13
release and refreshed through 0.6.18 on `main`.

If you want the web chat back, use the **Chat** toggle in the web UI, or call
the same endpoint with `{"mode":"chat","force":true}` (headers:
`Remote-User: <user>` and `X-OpenCloddie-Client: web`). Do not repeat the
chat→TUI call unless you actually want the terminal.

## What shipped in 0.6.6 – 0.6.22

The work in this session was the native web chat UI and its reliability.

- **0.6.6** — Reload no longer scrolls to an old resolved approval; pending
  badge clears on resolve/expiry; default `chat.permission_timeout_seconds`
  raised 300 → 3600 (hub and client fallback).
- **0.6.7** — The “N pending” chip always opens the approval modal (Allow
  once / Deny, AskUserQuestion and plan forms), instead of only flashing the
  inline card; live permissions reveal their action row.
- **0.6.8** — Refresh rollback fixed. The chat WebSocket `hello` replay was
  sending an older page of events, which the client appended below the newest
  messages. Replay events with `seq <= snapshot.last_seq` are now ignored;
  snapshot rendering catches per-event failures; `loadOlder` prepends via a
  DocumentFragment; auto-paging requires a real reader gesture; reload/scroll
  restoration re-pins. Inline approvals are reconciled over REST. Added the
  “↑ Your last message” jump.
- **0.6.9** — Duplicate/lost streamed text fixed for the CLI's real order
  (stream-level `message_stop` arrives before the durable assistant blocks):
  the stream group stays migratable and only groups with final blocks are
  finalized; interrupted turns keep their partial text. Search/scroll jumps
  set `userScrolled`.
- **0.6.10** — REST pending reconciliation is bounded to ids captured before
  the request, so a live approval created during the fetch is not killed; a
  resolved-id map keeps dead cards from reviving or counting as pending.
- **0.6.11** — Internal harness/subagent instructions (for example
  `[handback-send-enforce] ...`, `[subagent-handback]`, `[task-notification]`)
  are filtered out of user bubbles, checkpoints, the last-user target and the
  jump; the client runner also stops persisting them. Real user messages that
  merely quote the prefix are not filtered (only leading prefixes match).
- **0.6.12** — Jump controls moved from the floating layer into the chat
  header's right side, after status/metrics/“Clear history”: **↑ Last msg** and
  **↓ Latest**. They keep conditional visibility and cannot overlap the
  composer.
- **0.6.13** — Duplicate assistant text fixed for the CLI reporting final
  blocks with `block_index: 0` while deltas use the real content index: the
  UI consumes the oldest unconsumed stream of the same kind, and the runner
  tracks per-message block indices. Mobile image attachments fixed by
  snapshotting the selected `FileList` before clearing the input (it was
  live and became empty).
- **0.6.14** — Flaky kill E2E fixed: `Pty.close()` closed the PTY master twice
  and could close an fd reused by the concurrent `tmux kill-session`
  subprocess (EBADF), so the agent exited while tmux survived. Close is now
  idempotent with fd locking, and `tmux_kill` retries and verifies. Duplicate
  assistant text is suppressed on three paths (repeated final block, visible
  duplicate stream, and the “Turn complete” row repeating the final message).
  Empty assistant groups and orphan subagent containers are pruned, which
  removes the thin empty strip left after a result when subagent output's
  parent Agent card is outside the loaded history. Chat code is collapsed by
  default behind an expandable “language · N lines” header.
- **0.6.15** — Per-session memory cap. The generated pane runner sets
  `ulimit -v` (default 16384 MiB, `memory_limit_mb` /
  `OPENCLODDIE_MEMORY_LIMIT_MB`, `0` disables) so Claude and every tool it
  spawns fail with `MemoryError` instead of exhausting the host. Motivated by
  a 2026-11-28 host OOM in another session: a subagent Python `walk()` without a visited set
  grew to ~118 GB and the kernel OOM tore down the whole `tmux-spawn` scope.
  The runner marker is v3; existing sessions upgrade once on the next
  `opencloddie run` (the session is recreated and Claude resumes).
- **0.6.16** — Permission and metric defaults. `chat.permission_mode` now
  defaults to `auto` (empty still defers to Claude Code's
  `permissions.defaultMode`). The chat header's `ctx` metric now uses the latest
  main-agent per-response usage instead of the cumulative `result.usage` that
  could show millions of tokens; subagent responses are ignored and `/clear`
  resets it. Client-side, so a runner restart is needed to pick it up.
- **0.6.17** — Chat status rows are a live-only indicator: one row updated in
  place, cleared on `result`/`error`/idle; replayed statuses do not resurrect
  old pulsing rows; informational rows (rate limits, compaction, unsupported
  blocks) no longer pulse. “Turn complete” now shows the turn's own cost summed
  from the CLI's per-result `model_usage_since_last_result` instead of the
  cumulative session `total_cost_usd`; the header session total is labelled as
  such. The runner forwards the new field, so a runner restart is needed for
  the cost change; the status-row change is web-only and live immediately.
- **0.6.18** — Header activity badge (active subagent count/labels or running
  tool) next to the model; transcript rows no longer flex-shrink into thin
  strips when tall subagent/nested blocks are present; orphan tool results are
  expandable `<details open>` cards instead of unclickable thin divs.  Web-only,
  so live without a runner restart.
- **0.6.19** — opencode CLI relay support (tiers 1–2): `env`/`exec --client
  opencode`, managed TUI sessions in tmux via the gateway, client-aware session
  registry/CLIENT column/web badge, `/client/me` client advertisement, runner
  marker v4, and structured chat kept Claude-only.  Not deployed from this tag
  alone: its GitHub Release workflow failed in the test step (see 0.6.20).
- **0.6.20** — Client-switch conflict is reported before the target client's
  binary is resolved, so switching a running opencode session back to Claude
  no longer fails with a misleading missing-`claude` error; the CLI test now
  removes `claude` from PATH to exercise that path deterministically.
- **0.6.21** — opencode native structured web chat (Tier 3 v1), opt-in via
  `chat.clients` (default Claude-only).  Adds `OpenCodeChatRunner` and the
  text/tool/permission/notice normalization over a private loopback
  `opencode serve`, the SSE shutdown fix, and hidden image attachments for
  non-Claude clients.  Also records that opencode's durable session log is
  inactive under `serve`, so gap replay is not offered.
- **0.6.22** — Custom chat macros: per-user saved prompts in `chat_macros`
  (schema v5) with `GET/POST /api/macros` and `PATCH/DELETE
  /api/macros/<id>`, plus a header **Macros** control that fills the composer
  (and lists the built-in `/clear`).  OpenCode quota percentages render as
  whole numbers (`28%`, `<1%`).  Released and deployed.  A 2026-12-02
  follow-up (deployed, committed in `34217d2`) adds header quick-send pills:
  the first click arms, the second sends directly and leaves the composer
  alone.  The 2026-12-12 subagent board (`88de769`) is committed but not
  deployed.

## Key files

- `opencloddie/web/chat.js` — ChatView controller: event application, scroll
  pinning, approvals, pending reconciliation, jump controls, session cache.
- `opencloddie/web/subagents.js` — SubagentBoard: derived list, desktop rail,
  mobile list/detail, per-box transcripts, inline labels.
- `opencloddie/web/chat-render.js` — Markdown, tool cards, permission cards,
  question forms, diffs.
- `opencloddie/web/app.js` — app shell, tabs, topbar, session list, modals.
- `opencloddie/web/index.html`, `chat.css`, `style.css`.
- `opencloddie/chat.py` — hub chat broker: event seq/dedupe, permissions,
  approvals, mode handoff, retention.
- `opencloddie/httpd.py` — web/API listeners, auth/CSRF, chat routes,
  `/client/me` feature advertisement, session client metadata.
- `opencloddie/client/opencloddie` — tmux runner, `__chat`, `__agent`, mode
  supervisor, permission MCP shim, internal-message filter; opencode binary
  lookup, config writer, `write_opencode_runner`, `--client` CLI.
- `opencloddie/sessions.py` — agent hello (`client`/`client_version`) and
  metadata merge on later `meta` updates.
- `opencloddie/models.py` — model catalogue; optional `tool_call`,
  `reasoning`, `attachment`, `max_output_tokens`.
- `opencloddie/db.py` — schema v5 (`chat_events`, `chat_permissions`,
  `chat_state`, `chat_inputs`, `chat_macros`, ...).
- `tests/` — `test_chat_db.py`, `test_chat_broker.py`, `test_chat_web.py`,
  `test_chat_client_e2e.py`, `test_agent_e2e.py`, `fake_chat_claude.py`,
  `harness.py`.
- `docs/OPENCODE-CLIENT.md` — OpenCode CLI compatibility spec (tiers, Phase 0
  findings, client/server work, tests, reproduction commands).
- `docs/BACKLOG.md` — backlog; now includes **Custom chat macros**.

## How to run / verify

```
cd ~/src/opencloddie
./scripts/test.sh              # 185 tests, 2 skipped; ~110s
# known flaky: test_terminal_roundtrip_and_kill (tmux teardown); rerun first
```

OpenCode CLI Phase 0 commands (version/help, config sources, model list, live
run, TUI-in-tmux, private `serve`) are in the Appendix of
`docs/OPENCODE-CLIENT.md`.  The installed binary is
`~/.opencode/bin/opencode` (not on `PATH`).  Tier 1+2 and Tier 3 are validated
with the automated suite (185 passed, 2 skipped for 0.6.22) and against the real opencode
2.4.3 binary (config normalization, model list, `/api/info`, raw SSE frames,
session create/idempotency, XDG paths).  The CLI/E2E tests use a fake opencode
2.4.3 binary + server so CI needs no binary.  The web UI changes were not
browser-tested in this environment (no JS runtime).

Production deploy (web change):

```
cd ~/src/opencloddie
docker build -f deploy/Dockerfile \
  -t r.dustify.com/opencloddie:latest \
  -t r.dustify.com/opencloddie:<version> .
# compose pins :latest, so no compose edit; recreate to pick up the new image
docker compose -f ~/compose/opencloddie/compose.yml up -d --force-recreate
curl -s http://<container-ip>:8787/healthz
curl -fsSL -H 'Remote-User: <user>' \
  http://<container-ip>:8787/install/opencloddie \
  -o ~/.local/bin/opencloddie && chmod +x ~/.local/bin/opencloddie
```

The compose pin is `:latest`; each deploy must retag `:latest` to the image
just built (and keep the version tag), then recreate. Do not pin compose to a
version or commit id.

Release: bump `opencloddie/__init__.py` and the client `VERSION`, add a
CHANGELOG entry, run the tests, commit, tag `vX.Y.Z`, push to both remotes. The
GitHub Release workflow runs on the tag and publishes GHCR + assets. See
`docs/RELEASE.md`.

## Known issues / next steps

- **OpenCode CLI compatibility (Tier 1+2 released 0.6.19, Tier 3 v1 released
  in 0.6.21, deployed with opencode chat off)**: Tier 3 v1 (native web chat)
  is behind `chat.clients`, tested (182 passed / 2 skipped at release; 185
  in the 0.6.22 suite), and live-QA'd against real 2.4.3
  (text/tool turn, permission round-trip, form/cancel, interrupt,
  restart/resume, during-turn reaping, 10- and 20-turn memory soaks, browser
  QA; the idle-shutdown SSE hang and the image-attach gating gap were found and
  fixed).  Open items: a multi-hour memory soak and an optional
  message-history reconciliation on SSE reconnect.  Durable-log replay is
  resolved as not viable under `opencode serve` (see “Tier 3 v1 durable-log
  finding”).
  The 2.4.3 `/openapi.json` is now vendored at
  `tests/fixtures/opencode-2.4.3-openapi.json`.  The spec and
  Phase 0 findings are in `docs/OPENCODE-CLIENT.md` (config shape,
  `OPENCODE_CONFIG` / `OPENCODE_CONFIG_PROJECT_DISABLE`, the
  `capabilities.reasoning` object gotcha, the live gateway result, the Tier 3
  contract).
- **Custom chat macros**: v1 is released in 0.6.22 and live (`a892aec`,
  release `28419a4`): per-user saved text prompts plus the built-in `/clear`,
  managed from the chat header.  Action/auto-send/chained macros remain
  backlog.
- **Remote sessions after a container recreation**: sessions whose agents run on
  other hosts may be absent from the hub until those agents reconnect or are
  restarted.  Their stored histories and Claude transcripts are unaffected;
  check the live session list rather than treating absence as data loss.
- **Runner version**: this session's runner/agent were started before the
  0.6.23 release and keep their previous process until the session is
  restarted; the local client binary and production are 0.6.23, so later
  client changes apply to new or restarted sessions.  If a future session shows stale client
  behaviour, use the controlled upgrade: delete both
  `~/.cache/opencloddie/runner-<sid>.sh` and
  `~/.local/state/opencloddie/runner-<sid>.sh`, then `opencloddie run --name ...
  --chat --no-attach`.  A session cannot restart its own hosting pane in-turn.
- **Cost estimate for gateway models**: the CLI's price table covers Anthropic
  models. Custom gateway model IDs are priced as `costBasis: "unknown"` (a
  guess), so treat per-turn $ as indicative for those models.
- **Client versions**: the local client binary and production are 0.6.23;
  this session's runner/agent predate the release and keep their previous
  process until restarted, so later client behaviour applies to new or
  restarted sessions.  Other sessions are out of
  scope for this handover.
- **Session memory cap**: default 16384 MiB, set `memory_limit_mb` in the
  client config or `OPENCLODDIE_MEMORY_LIMIT_MB`, `0` disables. Existing
  sessions pick it up on the next `opencloddie run` (the runner marker is v4;
  an upgrade recreates the pane and resumes Claude). `opencloddie exec` is not
  capped.
- **Host OOM hardening not applied**: a 2026-11-28 host OOM in another session
  was caused by a subagent Python script (no visited set) inside a `tmux-spawn-*.scope` with
  systemd's default `OOMPolicy=stop`. opencloddie was collateral. Setting
  `DefaultOOMPolicy=continue`/`MemoryMax` on the host scope was explicitly
  deferred; see `docs/TROUBLESHOOTING.md` § Host memory / runaway sessions.
- **Kill E2E**: the former flake (`test_terminal_roundtrip_and_kill`, tmux
  surviving the API kill) is fixed in 0.6.14: `Pty.close()` is idempotent and
  `tmux_kill` verifies with a retry. Re-run the loop if it ever flakes again.
- **Old internal message rows**: the UI hides internal instructions, but rows
  such as seq 43121 remain in the DB. Clearing chat history (in chat mode) or
  the `/clear` boundary removes them from the visible transcript.
- **Mode**: the current session is in **chat**. To use the TUI, use the
  Terminal toggle or `POST /chat/mode` with `{"mode":"tui","force":true}`.
- **Permissions**: chat is in `auto` mode. The TUI may use its own Claude
  permission settings.

## Where else to look

- `~/.claude/projects/-home-user-src-opencloddie/memory/MEMORY.md`
- `~/.claude/projects/-home-user-src-opencloddie/memory/opencloddie-production.md`
  (deploy history, release tags, current production notes)
- `CHANGELOG.md` (0.6.0–0.6.23 plus the Unreleased section)
- `docs/ARCHITECTURE.md`, `docs/API.md`, `docs/CLIENT.md`,
  `docs/CHAT-PROTOCOL.md`, `docs/TROUBLESHOOTING.md`, `docs/RELEASE.md`
- `docs/OPENCODE-CLIENT.md` (OpenCode CLI compatibility spec + Phase 0
  findings) and `docs/BACKLOG.md` (custom chat macros)

## Verification snapshot

- Production `0.6.23` healthy (2026-12-12, in-container `/healthz` →
  `{"ok":true,"version":"0.6.23","mode":"web"}` and `"mode":"api"`); the image
  is `51c5cdabe115` (tagged `:latest`, `:0.6.23` and `:f6c3a93`), and the
  served `/subagents.js`, `/chat.js` and `/chat.css` contain the board.
  `/install/opencloddie` serves a 0.6.23 client.  Release, CI and CodeQL are
  green for `f6c3a93`; the GitHub Release has client/wheel/sdist and GHCR
  `0.6.23` has amd64 and arm64.  The public edge returns a
  302 for `/healthz` (nginx/Authelia), so health was checked through the
  container address.  (The 0.6.21 release was green and has client/wheel/sdist
  assets plus GHCR amd64/arm64; 0.6.22's artifacts follow the same workflow.)
- Verification (2026-12-01, Tier 3 v1): full suite **182 passed, 2 skipped**
  (~108s), including the SSE/normalization/contract/gating tests and the
  opencode chat end-to-end test.  Real 2.4.3 checks (no prompts): XDG
  isolation, `/api/info`, data-only SSE frames with heartbeats, Model.Ref
  session create, idempotent create, and GET.  Tier 3 v1 ships in 0.6.21.
- Live QA (2026-12-01, Tier 3 v1, real 2.4.3): real text and tool turns,
  `permission.asked` → `once` reply → notice → tool success, upstream usage
  recorded, restart resumed the same `ses_` id with prior context, and
  during-turn `kill -TERM` reaped the whole tree in 5.6s.  The same pass found
  the idle-shutdown SSE close hang (an idle SIGTERM took ~35s; the silent fake
  E2E server leaked a process tree per run; 12 stale trees plus one from a
  fresh isolated run were cleaned up).  It is now fixed: `shutdown_stream()`
  shuts the raw socket down before close, `StreamShutdownTest` covers it, and
  two consecutive E2E runs left zero child processes.  Full suite after the
  fix: **182 passed, 2 skipped**.
- Live QA round 2 (2026-12-01, Tier 3 v1, real 2.4.3): text/tool turn,
  form create → notice → DELETE, `sleep 90` interrupt → “Command interrupted by
  the user” with no shell left, a 10-turn memory soak (serve ~6.3 GiB VSZ /
  ~0.3 GB RSS, peak 9.8 GiB VSZ), and browser QA at 390×844 and 1280×900 via
  Playwright's cached `headless_shell` under a transient user service
  (`LimitAS=infinity`).  Browser QA found the opencode image-attach control
  enabled despite text-only input; `chat.js` now hides/disables it and rejects
  pasted/dropped images.  Full suite after the fix: **182 passed, 2 skipped**
  (107.6s).
- Verification (0.6.20 release): full suite **164 passed, 2 skipped**
  (~98–105s), including the opencode unit and CLI end-to-end tests.  The
  generated opencode config was accepted by the real opencode 2.4.3
  (`debug config` clean, `models` lists only the gateway model).  The `v0.6.20`
  release: Release, CI and CodeQL green; GitHub Release has client, wheel and
  sdist; GHCR multi-arch (amd64/arm64) image published (`imagetools inspect`
  shows both platforms).
- UI change (opencode tab badge, hidden Chat toggle) is covered by the API and
  serializer tests but was **not browser-tested**; no JS runtime was used.
- Browser-verified with the deployed 0.6.18 assets at 390×844 against the live
  session snapshot: activity badge present, orphan tool result rendered as an
  85 px open details row, no thin timeline children, no header/page overflow,
  no page errors.  (The session's 16 GiB memory cap makes in-process Chromium
  trap, so QA ran through a transient user service.)
- Kill E2E: `test_terminal_roundtrip_and_kill` passed 60 consecutive local
  runs after the 0.6.14 fix (it used to fail within 2–6).
- Memory cap: generated runner is `bash -n` clean and contains
  `ulimit -v 16777216`; a 3 GB allocation under a 2 GB cap fails with
  `MemoryError`; Claude Code 2.1.332 runs under the 16 GB default.
- Container health (2026-12-12): `{"ok":true,"version":"0.6.23","mode":"web"}`
  and `"mode":"api"`; local client `~/.local/bin/opencloddie` is 0.6.23.  The
  opencode Tier 1+2 and Tier 3 v1 work is released and deployed.  The subagent
  board, chat-macros and usage-label changes are live in 0.6.23.

## Tier 3 v1 change set (released in 0.6.21, 2026-12-01)

Modified:

- `opencloddie/client/opencloddie` — Basic-auth HTTP + SSE transport,
  `OpenCodeChatRunner`, mode-aware opencode supervisor, `__chat` dispatch,
  agent chat gating/handoff refusal, `start_local_session`, `cmd_attach`, and
  the live-QA fix `shutdown_stream()` (raw-socket shutdown before SSE close).
- `opencloddie/chat.py` — `chat.clients`, `client_session_id` alias, opencode
  mode/config/rewind guards.
- `opencloddie/httpd.py` — chat client gate, session serializer, `/client/me`.
- `opencloddie/config.py`, `config.example.json` — `chat.clients`.
- `opencloddie/web/app.js`, `opencloddie/web/chat.js` — handoff gating, the
  `notice` kind, client-aware labels, hidden Claude-only controls, and
  hidden/disabled image attachments for non-Claude clients.
- `tests/harness.py` (`TestServer(overrides=...)`), `tests/test_client.py`,
  `tests/test_chat_web.py`.
- Docs/changelog: `CHANGELOG.md`, `README.md`, `docs/API.md`,
  `docs/ARCHITECTURE.md`, `docs/CHAT-PROTOCOL.md`, `docs/CLIENT.md`,
  `docs/OPENCODE-CLIENT.md`, `docs/TROUBLESHOOTING.md`, `HANDOVER.md`.

New:

- `tests/fake_opencode_serve.py` — fake 2.4.3 binary + Basic-auth HTTP/SSE
  server with text/tool/permission/form scenarios and a request log.
- `tests/test_opencode_chat.py` — SSE decoder, normalization, OpenAPI
  contract, gating, `StreamShutdownTest`.
- `tests/test_opencode_chat_e2e.py` — real client + fake serve + tmux + hub +
  chat WS.
- `tests/fixtures/opencode-2.4.3-openapi.json` — vendored 2.4.3 contract
  (512 KB).
