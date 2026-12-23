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
