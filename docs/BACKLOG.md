# Backlog

## OpenCode usage indicator

**Implemented (2026-11-13).**  Three thin bars in the session toolbar (left of
the Single/Tile toggle) show the rolling (5-hour), weekly, and monthly Go
windows; tooltips carry the percentage and reset time.  Backend:
`GET /api/usage` (`docs/API.md`) calls
`https://opencode.ai/inference/go/v1/usage` with the user's stored inference
key, normalizes the result to `{rolling, weekly, monthly}`, and caches it for
60 seconds.

Notes from the probe:

- The Console endpoint (`/console/api/activity/usage`) needs a **Usage: Read**
  permission, but the inference endpoint above works with the normal key — no
  key change is required.
- opencode.ai is behind Cloudflare and returns **error 1010
  (`browser_signature_banned`)** to Python-urllib's default User-Agent.  Send
  `gateway.user_agent` (default `opencloddie-gateway/0.1`); curl's UA is fine.
- Response shape:
  `{"usage":{"rolling":{"status","percent","resetsAt"}, ...}}`.
- Bar color: accent below 80%, warn 80–94%, danger 95%+.

The older fallback (accumulate `usage.opencode.allowance` from gateway
responses) is not needed.

## Terminal tab order

Fixed: `Database.list_sessions` now orders by `created_at, id` instead of
`online, last_seen_at`, so heartbeat updates no longer reshuffle tabs. A
regression test covers it.

## Custom chat macros

**Requested 2026-11-30.**  Let users define shortcuts for messages and actions
they repeat in the web chat, for example a **handover** macro that sends
*"handover and I will clear context"* (or a longer handover prompt) and a
**clear** macro that runs the existing `/clear` behaviour.

The useful distinction is between two macro kinds:

- **Text macros** insert a saved prompt into the composer for review.  They are
  just snippets and are safe by default.
- **Action macros** invoke an existing UI command, such as `/clear`, a
  chat/TUI mode switch, or a "send this prompt, then clear when the turn
  finishes" sequence.  Destructive or chained actions must be explicit,
  cancellable, and never fire silently.

Possible MVP:

- A small macro manager in chat settings (name, kind, body, optional
  confirmation) backed by `localStorage` first; a server-side per-user store
  only if cross-device sync is wanted.
- Slash autocomplete in the composer; built-in examples include `/handover`
  and the native `/clear`.
- Macros expand into the composer before sending, unless the user explicitly
  opts into auto-send.
- Chained macros (send → wait for turn end → clear) are opt-in and show their
  full sequence before running.

Open questions: per-user vs per-session vs project scope; whether macros may
call MCP tools or shell commands (prefer no); how a handover macro should
interact with the agent that writes the actual handover document; and whether
built-ins should be seeded or only user-created.

## Possible follow-ups

- Per-viewer terminal sizing policy (`window-size largest` vs `latest`) exposed
  as a session option.
- Debounce/`visualViewport` handling for mobile resize.
- Optional user-defined tab ordering / pinning.
- Usage alerts when a window crosses a configurable threshold.
