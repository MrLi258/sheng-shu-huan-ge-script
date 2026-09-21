# Accounts and Multi-Account Runtime Contract

## Account and dynamic-field endpoints

The account document uses a project-shared field definition. `id`, `name`,
`enabled`, and `order` remain control fields; game-specific values are carried
in `fields` and referenced as `account.fields.<key>`.

- `GET /api/v1/account-fields` returns `{revision,items:[{key,label,type,secret,unique}]}`.
- `POST/PUT/DELETE /api/v1/account-fields[/{key}]` mutate definitions with revision protection. A referenced field cannot be deleted; the response lists references.

- `GET /api/v1/accounts` returns `{items:[{id,name,enabled,order,fields,secret_fields}]}`; secret fields contain only `has_value`, never plaintext or ciphertext.
- `POST /api/v1/accounts` accepts control fields plus `fields` and secret values; validates field types and any `unique` definitions.
- `PUT /api/v1/accounts/{id}` updates the same fields with revision protection; omitted secret values preserve existing ciphertext.
- `DELETE /api/v1/accounts/{id}` rejects deletion while the account is active.

## Plan templates

- `GET /api/v1/plan-templates` returns global profiles from `config/automation.yaml` with IDs and revision.
- Account plan endpoints create blank plans, copy a template snapshot, update name/enabled/`fixed_rounds` (1–100), edit/preview the frozen profile, and delete it. Editor writes never modify the global source.

## Outer runtime

## Lifecycle v2

- `GET/POST /api/v1/account-lifecycle` reads and validates a free-form node graph. New documents use `schema_version: 2`; v1 fixed-role documents are read through a compatibility migration.
- Nodes may be `workflow`, `identity-gate`, `plan`, `safe-exit`, `done`, or `fail`. The scheduler does not assign semantic meaning to login/server/UUID names.
- `identity-gate` selects a declared boolean Workflow output; only its `true` route may reach `plan`, and every successful `done` route must pass `safe-exit`.
- Input mappings use `{account_field: key}` or `{literal: value}`. Missing fields are rejected at preflight only when referenced by the selected graph or plan.
- `POST /api/v1/account-lifecycle/runs` starts a single-node debug or full rehearsal. Run responses and events are recursively redacted according to field definitions.

- `POST /api/v1/account-daemon/start` accepts mode, optional account IDs, and a lifecycle configuration ID.
- `GET /api/v1/account-daemon/state` returns `{status,phase,current_account,accounts:[...]}` with per-account plan/task summaries and no secrets.
- `POST /api/v1/account-daemon/stop` is supported; `/pause` is rejected as unsupported until resumable pause exists.
- `POST /api/v1/account-daemon/preflight` validates device, fields, graph paths, enabled plan, rounds and required secret decryption before execute.

## Error contract

Unknown page, identity mismatch, decryption failure, logout failure and device disconnect return a stable failure phase and actionable message. Error payloads must not contain password values, ciphertext or input mappings that resolve to password values.
