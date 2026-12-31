# Проверки и тестовые уровни GEOv0

**Статус:** текущий operational guide. Discovery и markers принадлежат
[`pytest.ini`](../../pytest.ini), обязательная локальная точка входа —
[`scripts/verify_local.ps1`](../../scripts/verify_local.ps1), а CI-конфигурация —
[`.github/workflows/quality.yml`](../../.github/workflows/quality.yml).

## Канонический локальный gate

```powershell
.\scripts\verify_local.ps1 -TaskSlug phase6_example
```

Команда запускает backend tier на PostgreSQL без `slow`, проверку одного
Alembic head, тир инструментов (ниже), а затем lint/unit/build для Admin UI и lint/typecheck/unit/build для
Simulator UI v2. Успешный локальный запуск не доказывает статус опубликованного CI.

Каждый параллельный процесс получает уникальный `TaskSlug` без `__`. Его pytest
basetemp/cache и failure artifacts находятся в
`.local-run/test-runs/<TaskSlug>/`, а база — `geov0_test_<TaskSlug>` на
`127.0.0.1:5432` (раннер выводит URL сам, если `TEST_DATABASE_URL` не задан, и тир
создаёт базу); общий task-less output запрещён. Нет PostgreSQL на машине —
[`docs/ru/backend/postgres-local-portable.md`](backend/postgres-local-portable.md).

## Выбор тира

| Параметры `verify_local.ps1` | Что запускается |
|---|---|
| Без ограничивающих switches | Backend без `slow`, Alembic head, все tooling partitions, оба UI |
| `-BackendOnly` | Backend и Alembic head |
| `-UiOnly` | Lint/unit/build Admin и lint/typecheck/unit/build Simulator; Python нужен только при `-StaticDiagnostics` |
| `-ToolingOnly -ToolingPartition portable` | Python-проверки tooling без БД |
| `-ToolingOnly -ToolingPartition powershell` | Проверки PowerShell tooling без БД; нужны `pwsh` и Windows PowerShell 5.1 |
| `-ToolingOnly` | Оба tooling partitions |

`-BackendOnly` и `-UiOnly` несовместимы. `-BackendSelector` и `-IncludeExpensive`
нельзя передать в UI/tooling-only; `-ToolingPartition` разрешён только с `-ToolingOnly`.
Runner отказывает при этих сочетаниях, чтобы не выдать успех пропущенной проверки.
Старого `-BackendMarker` и отдельного SQLite/Postgres тира нет.

```powershell
.\scripts\verify_local.ps1 -TaskSlug tooling_example -ToolingOnly -ToolingPartition portable
```

Tooling находится вне backend discovery (`pytest.ini` собирает `tests/`).
`tooling-tests/conftest.py` требует явный partition и отказывает при narrowing,
`--collect-only`, пустом разделе, deselect, skip/xfail или отсутствии PowerShell для
соответствующего раздела. Runner очищает наследованный `PYTEST_ADDOPTS` только на время
этого тира. Границы guard описаны в docstring conftest: обход через `--noconftest`
и намеренное отключение проверки не превращают неполный запуск в evidence.
Тесты не должны читать документацию как текст и утверждать её содержимое.

## Узкие backend-проверки

```powershell
$taskSlug = 'agent_contract_review'
.\scripts\verify_local.ps1 -TaskSlug $taskSlug -BackendOnly `
  -BackendSelector tests/contract/test_openapi_contract.py
```

Selector сначала проходит safety guard. Прямой вызов `python -m pytest` допустим
для диагностики, но не заменяет canonical path; его cache изолирован под
`.local-run/test-runs/direct-pytest/`, а базу умолчанием он не получает: `TEST_DATABASE_URL`
(PostgreSQL, `geov0_test_*`) и `GEO_TEST_ALLOW_DB_RESET=1` задаются явно.

Уровни evidence различаются:

- pure unit — алгоритм без DB/API;
- component/service integration — взаимодействие слоёв в процессе;
- DB integration — наблюдаемый эффект в БД;
- Postgres concurrency — locks/isolation/concurrent writers;
- E2E — пользовательский путь через реальный UI/backend.

Весь backend-тир работает на PostgreSQL, включая concurrency-тесты без `slow`.
`verify_local.ps1` выводит URL и reset opt-in только когда `TEST_DATABASE_URL` не задан;
если URL задан снаружи, автоматического opt-in нет. Перед ручным
`GEO_TEST_ALLOW_DB_RESET=1` проверьте, что это выделенная disposable `geov0_test_*`,
а не developer/production DB. Локальная инструкция PostgreSQL содержит подготовку и права пользователя.

SQLite-URL или отсутствие `TEST_DATABASE_URL` при прямом pytest дают `UsageError`/exit `4`.
Полный backend-тир отказывает при narrowing через `-k`, `--deselect`, `--ignore`,
`--lf`, `--sw`, постороннее marker-выражение и переопределение discovery/root/config.
Для узкой проверки выбирайте точный путь через `-BackendSelector`.
`-IncludeExpensive` снимает `not slow`; без него selector только на `slow` даст
exit `5` (`no tests collected`). Проверяйте собранные cases и фактический артефакт,
а не только exit code или строку «passed».

## UI и дорогие проверки

Для узкого цикла используйте scripts соответствующего package:

```powershell
npm --prefix admin-ui run lint
npm --prefix admin-ui run test
npm --prefix admin-ui run build
npm --prefix simulator-ui/v2 run lint
npm --prefix simulator-ui/v2 run typecheck
npm --prefix simulator-ui/v2 run test:unit
npm --prefix simulator-ui/v2 run build
```

Playwright, full-stack и simulator super-smoke запускайте на milestone;
для диагностики выбирайте дешёвую проверку стадии, владеющей дефектом. Для super-smoke канонический вызов:

```powershell
.\scripts\verify_local.ps1 -TaskSlug simulator_super_smoke -BackendOnly `
  -BackendSelector tests/integration/test_simulator_super_smoke.py -IncludeExpensive
```

Admin E2E против реального backend готовит отдельный entrypoint:

```powershell
.\scripts\verify_admin_e2e.ps1 -TaskSlug admin_e2e_example -BackendPort 24801 -UiPort 24802
npm --prefix simulator-ui/v2 run test:e2e
```

Пример портов не резервирует их: сначала проверьте listener и выберите свободные.
Не используйте CI-диапазон `24731–24738` вслепую. Playwright требует установленных браузеров;
output roots должны быть раздельными (см. [конфигурацию](config-reference.md#ui-build-time-параметры)).
После проверки останавливайте только собственный runtime. Baseline screenshots обновляйте
после ручной проверки намеренности визуального изменения.

## Что запускает CI

Канон — [quality.yml](../../.github/workflows/quality.yml), а не статус старого отчёта.

| Job | На PR/push в main | Назначение |
|---|---|---|
| `required-backend` | Да | Ubuntu, PostgreSQL 16, backend без `slow` и Alembic head |
| `required-ui` | Да | Windows, оба UI и отдельный PowerShell tooling partition |
| `static-diagnostics` | Да | Ruff `app migrations`, portable tooling, Black `app` |
| `dev-image-content` | Да | Сборка dev image и проверка исключения `.local-run`, `.venv`, `node_modules` и `*.db`. Сборка GEO Core и выполнение каждого импорта внутри образа |
| `ui-smoke` | Да | Smoke обоих UI, Simulator live autostart на seeded backend и deterministic QA gate с mock backend |
| `container-smoke`, `admin-e2e`, `simulator-visual-e2e`, `simulator-super-smoke` | Нет | Schedule / workflow_dispatch |
| `simulator-qa-stand`, `simulator-qa-perf` | Нет | Schedule / workflow_dispatch; функциональный QA и отдельные wall-clock измерения |

CI также запускается по schedule/manual dispatch. Полные Admin E2E, Simulator visual,
QA perf и container parity не проверяются обычным PR. Называйте конкретные job, SHA и
exit/result; локальный gate не даёт основания писать «все gates green».

## Что считается доказательством

Отчёт содержит точную команду, exit code, число тестов, затронутую surface и
непройденные пути. Тест проверяет наблюдаемое поведение — state/DB effect,
API/event payload, DOM/a11y или visual contract — а не только существование строки
в source. Assertion-free тест допустим лишь как явно именованная граница
«операция не падает»; no-op steps удаляются.

Пиннутый Ruff для `app migrations` является блокирующим CI-гейтом; Black остаётся
blocking gate для `app` с 2026-10-30 (054 T5411; миграции вне области), mypy не настроен как gate.
Локальный `verify_local.ps1 -StaticDiagnostics` только выводит результаты обоих
инструментов и не меняет exit code; это не отменяет блокирующую семантику Ruff и Black в CI.

## Владение контрактами

- REST и wire schema: [`api/openapi.yaml`](../../api/openapi.yaml);
- test discovery/markers: [`pytest.ini`](../../pytest.ini);
- required local orchestration: [`scripts/verify_local.ps1`](../../scripts/verify_local.ps1);
- fixtures: канонические generators/sources, а не public/generated copies;
- доменные инварианты: реализация + behavioral tests + актуальная RU-документация.
