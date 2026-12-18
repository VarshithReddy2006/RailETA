# RailETA
RailETA is a real-time, winter-aware travel intelligence platform powered by AWS that combines crowdsourced GPS tracking, weather conditions, and dynamic ETA estimation to detect railway disruptions, identify potential missed connections, and recommend personalized journey recovery options.

## Local Development Notes

- **Backend Admin Auth:** For local runs, set `APP_ENV=local` (or `dev`/`development`/`test`/`mock`) or configure `ADMIN_API_KEY` and send `X-Admin-Key`; otherwise `/v1/admin/*` endpoints fail closed and return `403`. See [`.env.example`](.env.example).
- **Admin UI Switcher:** `VITE_ENABLE_ADMIN` must remain `false` for public builds (when `false`, the Admin Control switcher stays hidden unless an operator unlocks with `X-Admin-Key` in `sessionStorage`).
- **Simulation Note:** Admin fleet tracking simulates train movement, speed, and delay risk from fixture/custom corridor specs (`_TRAIN_BASE_SPECS`), not live GPS telemetry.
