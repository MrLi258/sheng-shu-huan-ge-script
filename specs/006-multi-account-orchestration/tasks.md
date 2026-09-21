# Tasks: 单设备多账号外层编排

**Input**: Design documents from `specs/006-multi-account-orchestration/`

**Tests**: Required by the feature specification and project constitution; write failing tests before implementation tasks.

## Phase 1: Setup

- [ ] T001 Add account storage paths and feature defaults to `src/shengshu_bot/config.py` and `config/config.example.yaml`.
- [ ] T002 [P] Add 006 quickstart references and safety boundary notes to `README.md` and `docs/`.

## Phase 2: Foundational

- [ ] T003 [P] Add redaction helpers and account-safe event serialization in `src/shengshu_bot/accounts.py`.
- [ ] T004 [P] Add account-dimension runtime state types in `src/shengshu_bot/orchestration/account_state.py`.
- [ ] T005 Add lifecycle binding schema validation and `account.*` parameter mapping in `src/shengshu_bot/orchestration/account_config.py`.
- [ ] T006 Add contract fixtures for account API and outer runtime in `tests/test_account_contracts.py`.

## Phase 3: User Story 1 - Account Pool and Credentials (P1) 🎯 MVP

**Independent test**: Dynamic field CRUD/type/unique validation, account ordering, enable/disable and secret redaction without a device.

- [ ] T007 [P] [US1] Write account encryption, decryption failure and redaction tests in `tests/test_accounts.py`.
- [ ] T008 [US1] Implement shared dynamic field definitions, typed account values, optional unique validation and local encrypted secret storage in `src/shengshu_bot/accounts.py`.
- [ ] T009 [US1] Implement account document preview/commit and CRUD service in `src/shengshu_bot/workbench/account_documents.py`.
- [ ] T010 [US1] Add `/api/v1/accounts` CRUD endpoints with revision checks and redacted responses in `src/shengshu_bot/workbench/server.py`.
- [ ] T011 [US1] Add the Scheduler account configuration subpage with shared field-template editor and generated typed account form in `web/src/AccountPoolPanel.tsx` and `web/src/App.tsx`.

## Phase 4: User Story 2 - Account Plans and Global Snapshots (P1)

**Independent test**: Copy a global profile to two accounts, modify one copy, and verify isolation.

- [ ] T012 [P] [US2] Write plan snapshot, active-binding and isolation tests in `tests/test_account_plans.py`.
- [ ] T013 [US2] Add account plan/binding document model and copy operation in `src/shengshu_bot/workbench/account_documents.py`.
- [ ] T014 [US2] Add plan binding and snapshot endpoints in `src/shengshu_bot/workbench/server.py`.
- [ ] T015 [US2] Add account plan selection and global-copy controls to `web/src/AccountPoolPanel.tsx` and `web/src/AutomationEditor.tsx`.

## Phase 5: User Story 3 - Lifecycle Workflow Bindings (P1)

**Independent test**: Arbitrary lifecycle Workflow bindings resolve typed account fields/literals, reject missing required inputs and return safe results.

- [ ] T016 [P] [US3] Write lifecycle mapping and secret-injection tests in `tests/test_account_workflow_bindings.py`.
- [ ] T017 [US3] Implement lifecycle binding parsing and account input resolution in `src/shengshu_bot/orchestration/account_config.py`.
- [ ] T018 [US3] Add interface-driven output validation, boolean identity-gate handling and secret-safe execution callbacks in `src/shengshu_bot/orchestration/account_scheduler.py`.
- [ ] T019 [US3] Add lifecycle configuration read/preview/save endpoints in `src/shengshu_bot/workbench/server.py`.
- [ ] T020 [US3] Add lifecycle graph editor using React Flow, real Task→Workflow selectors, interface-driven mappings and result ports in the scheduler UI.

## Phase 6: User Story 4 - Serial Account Scheduler (P1)

**Independent test**: Two FakeDevice account sequences execute in order; mismatch or logout failure stops before the next account.

- [ ] T021 [P] [US4] Write free-graph routing, boolean identity-gate, seriality and stop-on-failure tests in `tests/test_account_scheduler.py`.
- [ ] T022 [US4] Implement the outer account state machine and account-plan snapshot loading in `src/shengshu_bot/orchestration/account_scheduler.py`.
- [ ] T023 [US4] Integrate outer scheduling with `DaemonManager`, `TaskRunner`, SceneRecognizer and DeviceLease in `src/shengshu_bot/workbench/daemon.py`.
- [ ] T024 [US4] Add account-daemon preflight/start/stop/state endpoints, with pause explicitly unsupported until resumable semantics exist, while preserving existing daemon routes.
- [ ] T025 [US4] Add execute authorization and single-device serial guards to `web/src/Modules.tsx`.

## Phase 7: User Story 5 - Phased Rounds and Multi-Account Monitoring (P2)

**Independent test**: Completion-condition phase transitions to configurable fixed rounds and monitor shows every account without secrets.

- [ ] T026 [P] [US5] Write completion-phase, fixed-round and aggregate snapshot tests in `tests/test_account_rounds.py`.
- [ ] T027 [US5] Implement `completion`/`fixed_rounds` transitions and per-account task keys in `src/shengshu_bot/orchestration/account_scheduler.py` and `src/shengshu_bot/orchestration/account_state.py`.
- [ ] T028 [US5] Expose aggregated account, plan and task state in `src/shengshu_bot/workbench/daemon.py` and `src/shengshu_bot/workbench/server.py`.
- [ ] T029 [US5] Add multi-account plan monitor and account phase/status cards in `web/src/Modules.tsx`.

## Phase 8: Polish and Compatibility

- [ ] T030 [P] Add regression coverage for existing single-account daemon and document APIs in `tests/test_orchestration_documents.py` and `tests/test_orchestration.py`.
- [ ] T031 [P] Add frontend component tests for account CRUD, plan copy, secret redaction and multi-account monitor in `web/src/AccountPoolPanel.test.tsx` and `web/src/Modules.test.tsx`.
- [ ] T032 Run the 006 quickstart, full pytest, frontend tests and production build; record results in `specs/006-multi-account-orchestration/verification.md`.

## Dependencies and Execution Order

- Phase 1 → Phase 2 → User Stories 1–4 → User Story 5 → Polish.
- T003/T004/T005 can run in parallel after T001.
- User Story 2 depends on the account document service from User Story 1.
- User Story 3 depends on account redaction and input mapping foundations.
- User Story 4 depends on account storage, lifecycle bindings and existing daemon integration.
- User Story 5 depends on the outer scheduler state model.

## MVP Scope

Deliver Phases 1–4 first: secure account pool plus isolated account plan snapshots. Then implement Phases 5–7 for executable multi-account scheduling.

## Phase 9: Convergence

- [ ] T033 Fix account documents to require revision/preview confirmation for mutations and reject deleting the active account per FR-001 and contracts (partial).
- [ ] T034 Freeze account, credential, lifecycle and plan snapshots at outer-run start instead of reloading files between lifecycle steps per FR-015 (partial).
- [ ] T035 Verify the post-logout page is a safe login/server state before advancing to the next account per FR-011 (partial).
- [ ] T036 Add constant lifecycle inputs, strict output UUID validation and tests proving secrets never enter errors, events or snapshots per FR-003 and FR-009 (partial).
- [ ] T037 Wire execute authorization controls and `MultiAccountPlanMonitor` into the visible scheduler UI per FR-014 and FR-017 (partial).
- [ ] T038 Add lifecycle workflow binding editing and account-plan snapshot editing controls per US2 and US3 (partial).
- [ ] T039 Add HTTP, FakeDevice, frontend and compatibility coverage and record full verification per SC-002 through SC-006 (partial).

## Phase 10: Dynamic Lifecycle Graph and Debug Convergence

这些任务是 v2 自由生命周期图计划的收敛项；不得用“能够保存 JSON”替代可视化和调试验收。

- [ ] T040 [P] Add lifecycle Playwright coverage using `tests/workbench_fixture_server.py`: add node, select real Task and Workflow, render interface inputs, map an account field, connect a boolean branch, preview/save, and start a dry-run node session.
- [ ] T041 [P] Add desktop and narrow viewport assertions for canvas, inspector, debug controls, visible focus and non-overlapping layout.
- [ ] T042 Implement typed literal/default/omitted/unconfigured input states and strict distinction between missing values and valid `0`/`false`.
- [ ] T043 Implement interface-driven string/number result branch rows, duplicate-value validation, explicit default route and visual output ports; keep identity-gate boolean-only.
- [ ] T044 Add impact confirmation and repair UI for Task/Workflow changes, deleted workflows and stale interface bindings.
- [ ] T045 Wire lifecycle run polling/event subscription, current-node/edge highlighting, redacted result/trace display, confirmation prompts and pause/step/continue/stop controls.
- [ ] T046 Fix single-node execute authorization propagation and ensure only fields referenced by the selected node are decrypted.
- [ ] T047 Fix graph validation/runtime identity state transitions and verify plan failure cannot be masked by safe-exit success.
- [ ] T048 Update the three Spec 006 HTML guides and Markdown references so v2 free graphs, v1 compatibility, typed mappings and the complete debug lifecycle are described at their logical sections.
