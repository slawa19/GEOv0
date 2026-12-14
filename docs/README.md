# GEO documentation

This is the front door for repository documentation. **`docs/ru/` is the sole maintained documentation tree.** Frozen historical EN and PL trees were archived to git tag `archive/docs-en-pl-frozen-2026` and removed on 2026-12-14 (`specs/055-repo-cleanup-and-docs-refresh/spec.md`).

## Authority and precedence

No single artifact proves both intended and observed behavior. Resolve disagreements by separating current behavior, accepted intent, and the optimal target before changing code or prose.

| Question | Primary authority | What other evidence means |
|---|---|---|
| REST paths, request/response fields, and wire serialization | [`api/openapi.yaml`](../api/openapi.yaml) | Markdown explains the schema but does not create a parallel wire contract. |
| Behavior implemented now | Code, runtime observation, and focused tests together | Each is evidence for exercised paths; none alone proves product intent or untested behavior. |
| Accepted product decisions and defaults | Current RU documents, especially [`09-decisions-and-defaults.md`](ru/09-decisions-and-defaults.md), plus the relevant RU domain index | If prose conflicts with observed behavior, record current/intended/optimal before choosing which side changes. |
| Architecture and configuration guidance | [`ru/03-architecture.md`](ru/03-architecture.md) and [`ru/config-reference.md`](ru/config-reference.md), checked against current code and entrypoints | These describe accepted intent; executable defaults still require verification in code/runtime. |
| EN and PL documents | Historical frozen translations archived in git tag `archive/docs-en-pl-frozen-2026` (removed from working tree 2026-12-14, `055`) | Extract via `git show archive/docs-en-pl-frozen-2026:docs/en/<file>` if needed; not normative. |
| `concept/`, `archive/`, plans, and historical reports | Non-normative context | They may explain rationale or a target, but do not override current contracts or accepted decisions. |

When primary authorities conflict, do not silently force one to match another. Capture:

1. **Current behavior** — code/runtime/test evidence and the exercised path.
2. **Intended behavior** — accepted decision or owner clarification.
3. **Optimal target** — the safest maintainable behavior and migration implications.

## Translation archival (RU is the sole active tree) — 2026-12-14

Frozen `docs/en/` (31 files) and `docs/pl/` (31 files), frozen since 2026-08-10 with 0/28 synchronization headers and >210 days of drift, were archived under annotated git tag `archive/docs-en-pl-frozen-2026` (`055`) and removed from the working tree. To inspect any historical EN/PL file:

```powershell
git show archive/docs-en-pl-frozen-2026:docs/en/00-overview.md
```

RU (`docs/ru/`) is the primary and only maintained documentation tree.

## Current front doors

- Runtime and local start: [`README.md`](../README.md#getting-started)
- Architecture: [`ru/03-architecture.md`](ru/03-architecture.md)
- REST API: [`api/openapi.yaml`](../api/openapi.yaml)
- Configuration: [`ru/config-reference.md`](ru/config-reference.md)
- Testing: [`README.md`](../README.md#testing-single-entry-point) (it owns the canonical `scripts/verify_local.ps1` command)
- Backend domain: [`ru/backend/README.md`](ru/backend/README.md)
- Admin UI domain: [`ru/admin-ui/README.md`](ru/admin-ui/README.md)
- Simulator domain: [`ru/simulator/README.md`](ru/simulator/README.md)
- Documentation rules: [`ru/documentation-rules.md`](ru/documentation-rules.md)
- Agent rules and gates: [`AGENTS.md`](../AGENTS.md); orchestrator role: [`codex-orchestrator-rule.md`](codex-orchestrator-rule.md); external review (who reviews whom, and how): [`external-review-runbook.md`](external-review-runbook.md)
- Program registry and what to work on next: [`specs/README.md`](../specs/README.md)

The root README and this index are navigation surfaces, not substitute specifications.
