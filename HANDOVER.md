# opencloddie handover — 2026-12-01

This is the working handover for the current chat session. Read this before
clearing context. It records the current deployment, what was built and fixed,
the traps we hit, and the next steps.

## Current state

- **Production**: https://oc.dustify.com, container `opencloddie-opencloddie-1`,
  image `r.dustify.com/opencloddie:latest` (the 0.6.20 image `5af7ba393643`),
  healthy (`/healthz` → `{"ok":true,"version":"0.6.20","mode":"web"}`).
- **Source**: `~/src/opencloddie`, branch `main`.  Release commits `9421541`
  (`release: opencloddie 0.6.19`) and `11ed552` (`release: opencloddie
  0.6.20`) are tagged `v0.6.19` and `v0.6.20` on both remotes (`origin` Gitea
  and `github`); `main` matches both remotes and the working tree is clean.
- **Working tree**: clean.  The opencode work (`ddd7267`, tiers 1-2) is
  released in **0.6.19** and deployed; **0.6.20** is a follow-up fix for the
  client-switch ordering that failed the 0.6.19 Release workflow.  Tier 1 + 2
  opencode CLI support is implemented in `opencloddie/client/opencloddie`,
  `opencloddie/models.py`, `opencloddie/httpd.py`, `opencloddie/sessions.py`,
  `opencloddie/web/app.js`, `opencloddie/web/chat.css`, tests and docs (see
  below).  `docs/OPENCODE-CLIENT.md` is new; `docs/BACKLOG.md`, `HANDOVER.md`,
  `CHANGELOG.md`, `README.md` and the docs listed below were edited.
  Production is 0.6.20.
- **Tests**: full suite **164 passed, 2 skipped** (~98–105s) with the new
  opencode unit and CLI end-to-end tests; run before tagging both 0.6.19 and
  0.6.20.
- **Release**: `v0.6.19` (2026-12-01 00:31 UTC) failed its GitHub Release
  workflow in the test step: `test_opencode_env_and_run` assumed `claude` was
  on PATH, but CI has no Claude Code binary, so client-switch rejection hit
  `"claude" not found on PATH` before the conflict check.  No Release assets
  or GHCR image were published for 0.6.19; the tag remains.  `v0.6.20`
  (2026-12-01 00:37 UTC) fixes the ordering and makes that assertion
  deterministic (removes `claude` from PATH for the switch).  Release, CI and
  CodeQL are green; GitHub Release `v0.6.20` has client, wheel and sdist;
  GHCR multi-arch (amd64/arm64) published; production is deployed.
- **Compose**: `~/compose/opencloddie/compose.yml` is pinned to
  `r.dustify.com/opencloddie:latest`. Deploys retag `:latest` to the newly built
  image and recreate; the compose file does not need editing per release.
- **Local client**: `~/.local/bin/opencloddie` is 0.6.20. This session's
  runner and agent were started on 2026-11-30 and still run 0.6.18 code until
  the session is restarted; the hub/production is 0.6.20 (the 0.6.19/0.6.20
  client changes affect new or restarted sessions).
- **Session**: the current chat session; cwd `~/src/opencloddie`.  Current mode
  is **chat**; chat history is preserved in the hub and permission mode is
  `auto`.  The user is clearing context after this handover, so the next
  session should start from this document and `./scripts/test.sh`.
- **Next action**: the opencode tier 1+2 work is released and deployed
  (0.6.19, plus 0.6.20 for the switch-ordering fix).  Tier 3 (native web chat)
  is not started; the remaining open items are manual QA against real opencode
  2.4.3 listed below.  No release or deploy is pending.  Do not bump the
  version or deploy without an explicit request.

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
CI); Tier 3 is not started.  See “Tier 1 + 2 implementation” below.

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
- **Structured chat remains Claude-only.**  The agent advertises
  `features.chat=false` for opencode, the server returns `chat: null`, the web
  Chat toggle is hidden, and `--chat --client opencode` fails before tmux.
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

### Remaining open items (Tier 3 / manual QA)

- The live **approval round-trip** (`permission.asked` → reply → tool
  continues) is documented but not yet exercised.
- `GET /api/experimental/session/{id}/log` replay semantics (`after`/`follow`)
  need confirmation; `follow=false` returned only `log.synced` in the probe.
- Long-session memory under the 16 GiB cap (startup verified only).
- Vendor the 2.4.3 `/openapi.json` as a test fixture before Tier 3.
- `opencode mcp list` / `GET /api/mcp` returned no servers in the isolated
  probe even though the config loaded and tool calls worked; treat listing as
  lazy/UI-only and investigate only if the web UI needs it.
- Manual matrix against real opencode 2.4.3 (models, image input, MCP tools,
  detach/reattach, key revocation, project-config isolation, long turns).
- Tier 3 (native structured chat, 15–25 days) is **not started**; it is a
  second broker behind a feature flag.
- **Released as 0.6.19 and deployed; 0.6.20 fixes the CI-discovered
  client-switch ordering bug.**  No release is pending.

**Backlog:** a new **Custom chat macros** item was added to
`docs/BACKLOG.md` (saved prompts/actions such as a handover macro and
`/clear`).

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

## What shipped in 0.6.6 – 0.6.20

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

## Key files

- `opencloddie/web/chat.js` — ChatView controller: event application, scroll
  pinning, approvals, pending reconciliation, jump controls, session cache.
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
- `opencloddie/db.py` — schema v4 (`chat_events`, `chat_permissions`,
  `chat_state`, `chat_inputs`, ...).
- `tests/` — `test_chat_db.py`, `test_chat_broker.py`, `test_chat_web.py`,
  `test_chat_client_e2e.py`, `test_agent_e2e.py`, `fake_chat_claude.py`,
  `harness.py`.
- `docs/OPENCODE-CLIENT.md` — OpenCode CLI compatibility spec (tiers, Phase 0
  findings, client/server work, tests, reproduction commands).
- `docs/BACKLOG.md` — backlog; now includes **Custom chat macros**.

## How to run / verify

```
cd ~/src/opencloddie
./scripts/test.sh              # 164 tests, 2 skipped; ~103s
# known flaky: test_terminal_roundtrip_and_kill (tmux teardown); rerun first
```

OpenCode CLI Phase 0 commands (version/help, config sources, model list, live
run, TUI-in-tmux, private `serve`) are in the Appendix of
`docs/OPENCODE-CLIENT.md`.  The installed binary is
`~/.opencode/bin/opencode` (not on `PATH`).  The Tier 1+2 work was validated
with the automated suite (164 passed, 2 skipped) and against the real
opencode 2.4.3 binary (config normalization and model list); the CLI
integration test uses a fake opencode 2.4.3 so CI needs no binary.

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

- **OpenCode CLI compatibility (released 0.6.19, deployed)**: Tier 1+2 are
  implemented, tested (164 passed) and released.  0.6.20 fixes the
  client-switch ordering bug that failed the 0.6.19 Release workflow.  Tier 3
  (native web chat) is not started (15–25 days, behind a flag).  Open items:
  manual QA
  against real opencode 2.4.3, live approval round-trip, durable-log replay
  semantics, long-session memory, and vendoring `/openapi.json`.  The spec and
  Phase 0 findings are in `docs/OPENCODE-CLIENT.md` (config shape,
  `OPENCODE_CONFIG` / `OPENCODE_CONFIG_PROJECT_DISABLE`, the
  `capabilities.reasoning` object gotcha, the live gateway result, the Tier 3
  contract).
- **Custom chat macros**: added to `docs/BACKLOG.md` on 2026-11-30 (saved text
  prompts and actions such as a handover macro and `/clear`); not designed or
  implemented.
- **Remote sessions after a container recreation**: sessions whose agents run on
  other hosts may be absent from the hub until those agents reconnect or are
  restarted.  Their stored histories and Claude transcripts are unaffected;
  check the live session list rather than treating absence as data loss.
- **Runner version**: this session's runner/agent started on 2026-11-30 and
  still runs 0.6.18 client code until the session is restarted; the local
  client binary and production are 0.6.20, so the 0.6.19/0.6.20 client changes
  apply to new or restarted sessions.  If a future session shows stale client
  behaviour, use the controlled upgrade: delete both
  `~/.cache/opencloddie/runner-<sid>.sh` and
  `~/.local/state/opencloddie/runner-<sid>.sh`, then `opencloddie run --name ...
  --chat --no-attach`.  A session cannot restart its own hosting pane in-turn.
- **Cost estimate for gateway models**: the CLI's price table covers Anthropic
  models. Custom gateway model IDs are priced as `costBasis: "unknown"` (a
  guess), so treat per-turn $ as indicative for those models.
- **Client versions**: the local client binary is 0.6.20, production serves
  0.6.20, and this session's runner/agent are 0.6.18 until restarted, so `ctx`
  and per-turn cost are as released for this session and 0.6.19/0.6.20
  behaviour applies to new or restarted sessions.  Other sessions are out of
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
- `CHANGELOG.md` (0.6.0–0.6.20 plus the Unreleased section)
- `docs/ARCHITECTURE.md`, `docs/API.md`, `docs/CLIENT.md`,
  `docs/CHAT-PROTOCOL.md`, `docs/TROUBLESHOOTING.md`, `docs/RELEASE.md`
- `docs/OPENCODE-CLIENT.md` (OpenCode CLI compatibility spec + Phase 0
  findings) and `docs/BACKLOG.md` (custom chat macros)

## Verification snapshot

- Production `0.6.20` healthy (`/healthz` → `{"ok":true,"version":"0.6.20",
  "mode":"web"}`); served `chat.js` contains the activity tracking
  (`activeSubagents`/`chat-activity`), `chat.css` contains the non-shrinking
  timeline rule, `chat-render.js` renders orphan tool results as details, and
  `/install/opencloddie` serves a 0.6.20 client.
- Verification (2026-12-01): full suite **164 passed, 2 skipped**
  (~98–105s), including the new opencode unit and CLI end-to-end tests.  The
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
- Container health (2026-12-01): `{"ok":true,"version":"0.6.20","mode":"web"}`;
  local client `~/.local/bin/opencloddie` is 0.6.20.  Working tree is clean;
  the opencode work is released (0.6.19/0.6.20) and deployed.
