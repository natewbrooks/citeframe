# Frontend

React, TypeScript and Vite in `frontend/`. Server state goes through RTK Query using the
types generated from the API contract (see `docs/api.md`). Limits and mode flags come from
`/capabilities` and `/personal/quota`, never from constants in the UI.

## Shell

`App` takes a Redux store and expects a router around it (`BrowserRouter` in `main.tsx`,
`MemoryRouter` in tests). Routes: Workspace `/`, Findings `/findings`, Privacy `/privacy`
and a 404. Shared states live in `components/StateViews.tsx`. The demo banner is built from
`/capabilities` and, when a visitor session exists, `/personal/quota`. It shows nothing outside
demo mode. The whole-demo daily limit is not exposed by the API, so the banner reports only the
visitor's own limits. Session creation stays out of the shell until the first upload or question.

## Files panel

The Workspace route shows the listed sample files (`is_listed`, set from the fixture manifest at
seed time, so built-in configuration files stay out) and the visitor's own files with slot usage
from `/personal/quota`. No session exists until the visitor accepts the privacy notice for their
first upload. Uploads are then indexed automatically. Selected file IDs live in the Redux
`selection` slice and `localStorage` (unreadable or blocked storage means nothing selected, which
means all files). IDs the server no longer lists are dropped. The Privacy page ends with the
contact address from `/capabilities`.

## File viewer

`/?file=<id>` opens a file beside the panel. It reads the fragment pages from the sample or own
route and keeps parsing and indexing apart: a file can have text and no search index. Own files
offer download, retry for a failed parse and a new index run. `fragment=<id>` marks that location
when it is on the open page. "Ask only about this file" replaces the selection with that file.
"Summarize" selects that file and has the chat send a summarize request.

## Findings

`/findings` lists curated findings from `GET /findings` with severity, environment, status,
overdue and as-of filters. Filters go to the server as typed query parameters and any change
returns to the first page. Deadline wording separates resolved, unknown (no policy), not overdue
and overdue. Each row opens a drawer that resolves its source IDs through `/evidence`. "Explain
these results" selects the listed findings and inventory samples, found by document kind, and
opens the Workspace. There is no export.

## Chat

The chat sits beside the files panel and sends the selected file IDs, or an empty list (every file)
when none are selected. Chats and messages come from the server, so a reload restores the list, the
last open chat (ID in `localStorage`, else the newest) and the selection. Each answer shows the AI
prose, its computed facts table and citation chips that open the cited fragment in the viewer. The
first question shows the privacy notice, then creates the session. Server errors (404, 409, 422,
429, 503) show the server message. With live AI off, suggested questions show recorded examples
labeled as not live. The Gemini notice is always under the input. Private queries read
`currentData`, so a lost session (a 401 on send refetches it) clears them from view. Deleting a
file reloads the chat list because the server removes the chats that used it.

## Polish

New chats are titled from the first question (trimmed to 60 characters, set by the server).
Focus rings use the accent color, long text wraps, and a status line shows while an answer is
pending. The e2e suite checks 1440x900 and 390x844 for horizontal overflow and focus outlines.
Request size, timeouts, concurrency and daily caps are enforced by the server (see
[config](config.md)) and log lines carry only the request ID, method and path.
