# Verification

## Evidence status (2026-09-09)

- Backend account/lifecycle targeted tests: reported 22–23 passed across the current working tree; rerun before release.
- Lifecycle UI has a React Flow canvas, Task→Workflow selectors, interface-driven input/output controls, preview and debug polling; full branch/edge highlighting and all requested interaction coverage remain code-verification points until the current test/build run completes.
- Frontend Vitest currently has 2 lifecycle tests passing and 3 Recognize failures caused by mocks not handling `/catalog/scenes`; production static deployment still requires a successful build and replacement of the locked bundle.
- Do not claim full acceptance until `pnpm --dir web test -- --run`, Playwright, full `uv run pytest`, production build, and live 1417 smoke checks pass.
