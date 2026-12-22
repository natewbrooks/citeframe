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
