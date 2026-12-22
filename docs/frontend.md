# Frontend

React, TypeScript and Vite in `frontend/`. Server state goes through RTK Query using the
types generated from the API contract (see `docs/api.md`). Limits and mode flags come from
`/capabilities` and `/personal/quota`, never from constants in the UI.
