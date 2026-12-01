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

## Custom chat macros — v1 implemented (unreleased)

**Requested 2026-11-30.**  Let users define shortcuts for messages they repeat
in the web chat, for example a **handover** macro that sends *"handover and I
will clear context"* (or a longer handover prompt).

The shipped v1 is deliberately narrow and safe:

- Macros are **per-user text snippets** stored on the hub (`chat_macros`,
  schema v5) and managed from a **Macros** control in the chat header.
- Selecting a macro **fills the composer**; nothing is sent until the reader
  presses Enter, and replacing an existing draft asks first.
- The native **`/clear`** command is listed as a built-in (handled by the
  runner, not stored).
- No auto-send, action macros, chained sequences, MCP/shell calls, or
  slash autocomplete in v1.

Possible follow-ups:

- Slash autocomplete in the composer, with the existing macro list as the
  source.
- Opt-in chained macros (send → wait for turn end → clear), with an explicit
  sequence preview.
- Export/import or project-scoped macros if users want them outside their own
  account.

## Possible follow-ups

- Per-viewer terminal sizing policy (`window-size largest` vs `latest`) exposed
  as a session option.
- Debounce/`visualViewport` handling for mobile resize.
- Optional user-defined tab ordering / pinning.
- Usage alerts when a window crosses a configurable threshold.
