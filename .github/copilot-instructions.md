# Copilot instructions (GEO v0)

## Quick Start — как запустить проект

### Full Stack (Backend + Admin UI + Simulator UI)

```powershell
# Запуск всего стека с одной команды:
.\scripts\run_full_stack.ps1 -Action start

# С пересозданием БД и сидированием рецептом сообщества:
.\scripts\run_full_stack.ps1 -Action start -ResetDb -SeedCommunity greenfield-village-100

# Статус, остановка, рестарт:
.\scripts\run_full_stack.ps1 -Action status
.\scripts\run_full_stack.ps1 -Action stop
.\scripts\run_full_stack.ps1 -Action restart
```

После запуска:
- Backend API: http://127.0.0.1:18000/docs
- Admin UI: http://localhost:5173/
- Simulator UI: http://localhost:5176/?mode=real

### Тесты (canonical entrypoints)

> Backend-тир требует PostgreSQL (`tests/conftest.py` отказывает без `TEST_DATABASE_URL`). Используйте `scripts/verify_local.ps1` (детали и `-TaskSlug` — в [`AGENTS.md`](../AGENTS.md) §5):

```powershell
# Конкретный тест или группа файлов через canonical runner:
.\scripts\verify_local.ps1 -TaskSlug copilot_check -BackendOnly -BackendSelector tests/integration/test_payments_idempotency.py

# Полный тир инструментов (без БД):
.\scripts\verify_local.ps1 -TaskSlug copilot_tooling -ToolingOnly -ToolingPartition all

# Только UI (lint/typecheck/test/build обоих фронтендов):
.\scripts\verify_local.ps1 -TaskSlug copilot_ui -UiOnly
```

### Проверка БД

```powershell
.\scripts\run_local.ps1 check-db
```

---

## Where to look first (project semantics)

- Protocol and semantics:
  - [`docs/ru/02-protocol-spec.md`](../docs/ru/02-protocol-spec.md)
  - [`docs/ru/03-architecture.md`](../docs/ru/03-architecture.md)
  - [`docs/ru/09-decisions-and-defaults.md`](../docs/ru/09-decisions-and-defaults.md)
- Agent rules, gates and review discipline: [`AGENTS.md`](../AGENTS.md)
- Program registry and authorization status: [`specs/README.md`](../specs/README.md)

## Admin UI conventions

- Typography & text styles (must-follow):
  - `docs/ru/admin-ui/typography.md`

## Seed communities

- Seed authoring guide (principles + workflow):
  - `docs/ru/seeds/README.md`

- Current demo community seed (with role audit table):
  - `docs/ru/seeds/seed-greenfield-village-100.md`

- Community descriptions and recipes (source of truth for seeding and simulator scenarios):
  - `seeds/communities/<id>/community.json`, `seeds/communities/<id>/recipe.json`
  - seed a database: `python scripts/seed_db.py --source recipe --community <id>`
  - simulator scenarios: `scripts/generate_simulator_seed_scenarios.py`

- The Admin UI has no mock mode and no fixtures (`admin-fixtures/` was deleted on 2026-10-07, 032 S4): it always calls a real, seeded backend.

## Guardrails

## Development standards (must-follow)

- Agent operational contract & gates: [`AGENTS.md`](../AGENTS.md).
- Development standards: [`docs/ru/development-standards.md`](../docs/ru/development-standards.md).
- For TypeScript/Vue work in `simulator-ui/v2`, follow these mandatory rules:
  - no `as any` in runtime code;
  - no `as any` in tests, mocks, DOM event literals, `mock.calls`, window/document stubs;
  - prefer discriminated unions, structural narrowing, and typed builders/helpers;
  - if a bridge to a broad DOM/external API is unavoidable, use a single narrow `unknown` boundary with a short comment;
  - do not use `any` to silence type errors in tests — fix the mock contract instead;
  - no ad-hoc `localStorage` access when an existing storage composable/adapter exists;
  - no magic visual values when a DS token or existing config module should be the source of truth.
- For overlay/window-manager work in `simulator-ui/v2`, also follow `docs/ru/simulator/frontend/docs/overlay-window-development-rules.md`.
- Treat test type-safety as production quality: typed tests are part of the contract, not disposable scaffolding.

## Workflow guardrail: spec-first, then implement (CRITICAL)

- If the user explicitly asks to first **investigate**, **describe the problem**, and **write a refactoring spec / acceptance criteria / solution options**, Copilot MUST NOT start implementing fixes immediately.
- Required order in that case:
  1) Reproduce / investigate and write a short problem statement.
  2) Document acceptance criteria + constraints.
  3) Propose 2–3 implementation options with tradeoffs + risks.
  4) Ask for confirmation / review feedback.
  5) Only after explicit confirmation: implement changes and validate.
- Rationale: premature fixes without shared understanding create endless tweak loops and make review harder.

## Workflow guardrail: parallel work safety (CRITICAL)

- If the user says they are working in parallel (or it is otherwise implied), Copilot MUST NOT modify, delete, revert, move, or reformat any files that Copilot did not create in this session.
- In that case Copilot MUST either:
  - ask for explicit confirmation before touching any such file(s), or
  - limit changes strictly to files Copilot created.
- Exceptions are allowed only when the user explicitly requests the change to specific file(s).

## Interaction policy: ask less by default

Goal: minimize back-and-forth for routine refactors while staying safe.

- Default: proceed autonomously on small, local, behavior-preserving changes within the current scoped task/stage; do not ask “continue?” after each micro-step.
- Ask clarifying questions only when:
  - there are multiple plausible implementations with different UX/semantics,
  - the change could realistically alter visuals/behavior (not obviously behavior-preserving),
  - it touches backend/protocol/seed regeneration or any data contract.
- If uncertainty is minor: pick the simplest option, state the assumption in one short line, and proceed.
- Gates are non-negotiable: after each micro-batch of changes, run the required checks (e.g. `typecheck` + `vitest`). Only stop/ask if gates fail or a high-risk decision is needed.
- Prefer batching: accumulate 3–10 safe “small items”, then run gates once, then update docs once.

## Interaction policy: file links in chat

- When referencing workspace files in chat responses, use workspace-relative Markdown links, for example `[AGENTS.md](../AGENTS.md)`.
- Do not use absolute Windows paths in Markdown links in chat responses; they may not open from the chat UI.
- If a clickable file reference is needed, prefer the repo-relative path exactly as it appears in the workspace.

- TrustLine direction is `from → to` = creditor → debtor (risk limit), *not* the reverse.
- Keep changes deterministic; after regenerating simulator scenarios, run the portable tooling tier (`scripts/verify_local.ps1 -ToolingOnly -ToolingPartition portable`).
- Canonical decisions and data contracts must be recorded in stable docs under `docs/ru/*` (e.g. `docs/ru/09-decisions-and-defaults.md` and the relevant domain docs like `docs/ru/simulator/backend/*`). Do not leave “single source of truth” rules only in `plans/*` or code-review notes.
### Pydantic alias serialization (CRITICAL)

- **Always use `by_alias=True`** when calling `.model_dump(mode="json")` on models with `Field(alias=...)`.
- Without `by_alias=True`, Pydantic uses Python attribute names (`from_`) instead of alias (`from`).
- `serialize_by_alias=True` in `model_config` only affects `model_dump_json()`, NOT `model_dump()`.
- See full explanation: `docs/ru/backend/pydantic-alias-serialization.md`

```python
# ❌ WRONG - will serialize as {"from_": "A"}
evt.model_dump(mode="json")

# ✅ CORRECT - will serialize as {"from": "A"}
evt.model_dump(mode="json", by_alias=True)
```

### SSE Events format

- Simulator events (tx.updated, clearing.plan, clearing.done) use edge refs with `from`/`to` keys.
- Frontend in `normalizeSimulatorEvent.ts` expects `"from"` key, not `"from_"`.
- Always test SSE event serialization when modifying Pydantic event schemas.
## Copilot operational notes (Windows)

- Never paste Python code into PowerShell: run Python snippets via the Python interpreter (or prefer `mcp_pylance_mcp_s_pylanceRunCodeSnippet` / a dedicated script).
- Avoid heredoc-style snippets in PowerShell (`<<EOF` / `<<'PY'`) — they are bash syntax and will fail.
- If a terminal shows a `>>>` prompt, it is a Python REPL; exit it (`exit()`), then run PowerShell commands.
- SQL gotcha: column name `limit` is a SQL keyword; queries must quote it as `"limit"`.

### Backend restart for UI validation (Copilot must do this)

- If changes affect backend behavior that the UI depends on (routes, schemas, auth, SSE/events, config/env flags, DB seeding, dependency changes), Copilot MUST restart the backend (or full stack) before validating in the browser.
- Preferred command: `.\scripts\run_full_stack.ps1 -Action restart`.
- If only frontend code changed (UI rendering, CSS, client-only state), no restart is required.
- When in doubt, restart first to avoid testing against stale server code.

## Local DB sanity checks

- Use the runner action: `.\scripts\run_local.ps1 check-db` (PostgreSQL; SQLite was removed in programme 017).
