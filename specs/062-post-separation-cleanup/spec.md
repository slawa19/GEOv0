# 062 · Проверка разделения после 060 и уборка

- **Date:** 2026-12-31, против `main` на `1e59c160`.
- **Status:** закрыта 31.12.2026.
- **Status authority:** метка описательная. Завершённость устанавливают прогоны с SHA, командой и exit code.
- **Owner surface:** `.github/workflows/quality.yml` (одно задание), `scripts/verify_independent_hubs.py`, правила отображения (`app/core/viz_rules.py`, `app/core/simulator/**`), перечисленные ниже мёртвые символы и файлы, документация поставки.
- **Origin:** поручение владельца 2026-12-31. Расширенное ревью после закрытия 060, проверка полного разделения компонентов, чистка репозитория и мёртвых файлов.

## Problem

Программа 060 развела Core, Tools, Admin UI и Development. Ревью подтвердило разделение поставки: в составе Core нет отсутствующих импортов и недостижимых модулей, Admin UI обращается только к маршрутам Core, интерфейсы не импортируют друг друга. Остались один сломанный сценарий, отсутствие проверки до слияния, дубль правил и мёртвый код.

## Current / Intended / Optimal

| № | Current | Intended | Решение |
|---|---|---|---|
| F1 | `python -m scripts.verify_independent_hubs` завершается `ImportError: cannot import name '_require_postgresql_database_url' from 'app.config'`. Функция перенесена в `app/settings.py:62`, слияние `e9e5ae64` не дало конфликта. Скрипт запускает `app.main:app` (`:111`) | Команда приёмки H1 из `061` §5 работает и проверяет поставляемый хаб | Импорт из `app.settings`, точка входа `app.hub_app:app` |
| F2 | Ни одно задание на PR не собирает и не импортирует Core. `container-smoke` работает по расписанию или вручную, `local-hub.yml` только при правке `docker/l1/**` и не на main. `from app.schemas.simulator import …` в `app/core/payments/service.py` проходит и `app.main`, и `app.hub_app` в полном дереве, в дереве Core даёт `ModuleNotFoundError` | `060`: Core собирается и работает без дополнительных компонентов | Шаг в существующем задании `dev-image-content`: собрать цель `core`, внутри образа импортировать `app.hub_app`, затем разобрать AST всех модулей и выполнить каждый импорт, включая импорты внутри функций. Неразрешённый импорт — отказ. Общее правило без литерала `simulator` ловит и исключённый модуль, и пакет, которого нет в `requirements-core.txt` |
| F3 | `VizPatchHelper` (`app/core/simulator/viz_patch_helper.py:134–249`) повторяет правила `app/core/viz_rules.py`. Прозрачность расходится на границе: долг 0.6 при лимите 1.5 (ровно 40 %) даёт `muted` в снимке (float) и `active` в патче (Decimal) | `060` п. 1: правила цветов принадлежат общему модулю | Одна реализация в `viz_rules`. Доля и пороги считаются в `Decimal`, как хранятся деньги, операнды не переводятся во `float` ни в `SnapshotBuilder`, ни в `EdgePatchBuilder`, ни в `VizPatchHelper`. Ответ на границе — `active`. Расчёт ширины не меняется |
| F4 | `admin-ui/docs/real-api-integration.md` §7.1 требует для базового Compose секреты симулятора и обещает миграции при старте, §5 описывает несуществующий `ApiEnvelope`, `:27–28` — переменную, которую никто не читает. `delivery/README.md` не говорит, что образы Bake и `docker compose build` независимы и как раздавать Admin UI. `hub-operations.md:65` даёт сверку только через `.venv`. Комментарии и документы указывают на прежние места кода | Документация описывает действующее поведение | Исправить на месте |
| F5 | Мёртвый код и остатки, перечень ниже | — | Удалить |

### Перечень удаления F5

Каждый пункт проверен поиском по коду, тестам, workflow, конфигурации, динамическим импортам и документам.

- **Python:** `flow_planner.ATOM_SCALE`, `inject_executor.PARTICIPANT_SUSPENDED`, `community_schema.write_community`, `_parse_dt` в `run_reference_simulator_run.py`, `ClearingStats`, `CleanupPlan`.
- **Тесты:** неиспользуемые помощники и константы `test_clearing_payment_prepare_interlock_postgres.py` (`_occurrence_of_absent_debts`, `_wait_for_advisory_waiter`, `_wait_for_exact_blocker`, `_PROBE_TIMEOUT`), `_advisory_waiter_exists`, `_SKEW`, `_record_staged_conflicts`, `migrated_clone`, `World.debt_values`, `p015_b4_support.JOURNAL_TABLES`, `_CLEARING_REFUSAL`, `_OVERFLOW_EQ`, `_PART_B_BOUNDARY`, `tests/artifacts/.gitkeep`. Ни один тестовый случай backend не удаляется. BACKLOG 035-6 закрывается как уже выполненный.
- **Simulator UI** (закрывает часть BACKLOG 054-B и 048-3):
  - `useCookieSessionBootstrap.ts`. Удаляется его случай в `useSimulatorApp.requestRef.test.ts` (1). Живой путь входа — `useSimulatorRealMode.ts`.
  - `getLinearGradient3Stops` и `keyForLinear3Stops`. Удаляются два случая `gradientCache.test.ts` («caches 3-stop…», «does not mix…»).
  - `uploadScenario`, `adminGetAllRuns`, `adminStopAllRuns` и типы `AdminRun*` клиента. Удаляются три строки таблицы `http.transport.review1.test.ts` (3 случая). Маршруты сервера не меняются.
  - `parseAmountNumberOrZero` с одним случаем `numberFormat.test.ts`.
  - Обёртка `useSelectedNodeEdgeStats`. Случай расчёта переводится на `computeNodeEdgeStats`, случай «returns null when snapshot or selected id missing» удаляется вместе с обёрткой (1).
  - Обёртка `useActivePanelState`, `vite-env.d.ts` (повтор `env.d.ts`), `playwright.phase5.config.ts`, скрипты `test:e2e:phase5` и `test:unit:normal`.
  - `e2e/qa/p039-repro/` (22 файла, вне обязательных прогонов) по условию `041`: «удаляется при закрытии 039». `DEBT` переносится в `debt-before-after.qa.ts`. BACKLOG 039-3 и 039-14(в) закрываются в части этих файлов.
  - CSS `designSystem.overlays.css`: `.ds-ov-row`, `.ds-ov-top-grid`, `.ds-ov-full`, `.ds-ov-controls`, `.ds-ov-status`, `.ds-ov-divider`, `.ds-ov-btn-group`, `.ds-ov-dropdown--up/--right/--narrow/--fit-content`, `.ds-ov-tooltip__divider/__row/__label/__val`. Токены `designSystem.tokens.css`: `--ds-tb-run-*`, `--ds-tb-runs-maxh`, `--ds-tb-admin-*`, `--ds-tb-icon-size`, `--ds-tb-fade-75-opacity`, `--ds-bb-*`, `--ds-cp-cycles-max-h`. Перед удалением каждый проверяется поиском по `simulator-ui` и `docs/ru`. Имя, найденное вне определения, остаётся. `.interact-history__name/__lead/__value` живые: класс собирается в шаблоне из `part.role`.
- **Admin UI:** `TOOLTIPS`, тип `AdminEquivalentMutationResponse` (схема остаётся), скрипт `test:e2e:phase4`, прямая зависимость `@element-plus/icons-vue` (остаётся транзитивной). CSS `.geoToggleGrid`, `.geoToggleLine` (`style.css`), `.ctl__hint` (`GraphFiltersToolbar.vue`), `.swatch--node-active` (`GraphLegend.vue`), `.helpNote` (`IntegrityPage.vue`). Тесты не удаляются.

Ожидаемое изменение числа случаев Vitest Simulator UI: −8 (1 + 2 + 3 + 1 + 1). Проверка состава таблицы клиента («every exported function is classified») остаётся.

## Non-goals

- Денежная логика, API, миграции, схема БД, применённое решение о `SIMULATOR_DB_ENABLED` и SQL-признаке симуляции.
- Переименование приватных функций Core, которые импортирует Development. Наблюдаемой потери нет (AGENTS §19.5).
- `TrustLineException` и коды `TRUSTLINE_*`. Решение `024` A15 — keep: словарь кодов описан в `scenarios-and-engine.md`.
- Функции, которые вызывают только тесты (`_criterion_b`, `plan_for_equivalent`, `_segment_capacity`, `longest_cycle`, `amount_text`). Это точки измерения, решение BACKLOG 035-11 сохраняется.
- `src/p039-repro/` (идёт в обязательном `test:unit`), `useHudDropdownFocus`, `getScenario`, `fixtures/simulator/_archive`, инструменты из `F-055-11`, `docs/**/archive`.
- Обязательная сборка Admin UI в Docker. Сбоя не наблюдалось.
- Новые тесты на скрипты и общий запрет-сканер. Достаточно шага F2.

## Проверка на переусложнение · 2026-12-31

Результат: команда H1 снова работает, PR с зависимостью Core от симулятора падает до слияния. Протокол не затронут. Противник — случайная ошибка разработчика. Более дешёвый вариант, AST-тест, не видит состав образа и `requirements-core.txt`. Добавить пути в `local-hub.yml` недостаточно: он не работает на `pull_request`. Цена F2 — один шаг, одна сборка образа. Новых сущностей нет.

## Verification plan

1. **Репродьюсеры.** F1: команда H1 до и после на двух одноразовых БД. F3: тест «ровно 40 %» для снимка и патча, красный до правки. Граница проверяется у всех трёх производителей. F2: шаг выполняется в CI на PR. Отрицательные случаи — импорт вверху файла, внутри функции, многострочный, отсутствующий `redis`. Проверены на собранном дереве Core локально, один повторяется в CI временным коммитом.
2. **Инварианты и anti-vacuum.** Образ Core содержит непустой `app/core/payments/service.py`, проверка это утверждает и печатает число файлов, поэтому пустой обход не выглядит успехом. Число собранных тестов до и после сравнивается, разница обязана совпасть с перечнем F5.
3. **Селекторы.** `verify_local.ps1 -BackendOnly`, `-ToolingOnly`, `-UiOnly`, `npm run test:e2e` и `test:e2e:qa:gate` Simulator UI, блокирующий `ui-smoke` обоих UI в CI, `black --check app`, `ruff check app migrations`, проверка ссылок.
4. **Запрещено:** ослаблять тесты, менять эталоны снимков, править архивы и применённые миграции.
5. **Ревью.** Обе пары по матрице `external-review-runbook.md` §1 для главной сессии Claude Code: Codex Astra и Antigravity Gemini.

## Tasks

- [x] T6201 F1, прогон H1.
- [x] T6202 F2, положительная и отрицательная проверка в CI.
- [x] T6203 F3.
- [x] T6204 F4.
- [x] T6205 F5, Python и тесты.
- [x] T6206 F5, оба UI.
- [x] T6290 Gate 2, CI, запись итогов.

## Changelog

- 2026-12-31 · постановка по отчётам пяти read-only проверок (граница Core, поставка, интерфейсы, гигиена, живой запуск).
- 2026-12-31 · **Gate 1.** Пакет `d54a871276a5f576ff1665184115fddfa1edce6937e148bd0a0163d2e9142566`, база `1e59c160`. Codex `gpt-6-astra` high (запрошенная модель, чтение клона) — REVISE. Antigravity `gemini-4-carbon-medium` (Pro в профиле нет, только пакет) — REVISE. Цель и границы не изменились, поправки локальные.

| Замечание | Проверка | Решение |
|---|---|---|
| Codex, Gemini: импорт `app.hub_app` не видит пакет, загружаемый внутри функции (`redis`, `app/application.py:38,64`). Построчный поиск пропускает многострочный импорт | Воспроизведено на дереве Core | F2 выполняет каждый импорт образа. Чистое дерево — exit 0 на 101 файле, четыре мутации — exit 1 |
| Codex, Gemini: `TrustLineException` и `TRUSTLINE_*` сохранены прежним решением | `024` A15, `scenarios-and-engine.md` | Снято с удаления |
| Codex: удаление UI затрагивает действующие тесты | Подтверждено | Случаи перечислены, ожидание −8 |
| Codex, Gemini: CSS не перечислен | При перечислении найдено, что `.interact-history__name/__lead/__value` собираются динамически | Список поимённый, живые классы исключены |
| Gemini: оба вызывающих переводят суммы во `float` до вызова, `quantile([])` бросает, `status` не нормализуется | Подтверждено | Операнды остаются `Decimal`, вызов `quantile` только для непустого списка, нормализация статуса остаётся у вызывающего |
| Gemini: `vite-env.d.ts` подключается без импорта | Верно. `src/env.d.ts` содержит ту же директиву и входит в тот же `include` | Удаляется, проверяют `vue-tsc` и сборка |
| Codex: пара должна включать Claude Fable | Матрица `external-review-runbook.md` §1 | Отклонено: главная сессия Claude Code |
- 2026-12-31 · **Реализация.**
  - F1 (`d15cc748`). До правки — `ImportError`. После — H1 на двух одноразовых БД PostgreSQL 16 на 25461 с `app.hub_app:app`, exit 0: «own balances +11/+23 UAH, foreign JWT 401, foreign tx 404».
  - F2 (`6b813b4a`). Чистая ветка — «101 files checked», [успех](https://github.com/slawa19/GEOv0/actions/runs/52915705234/job/163823580605). Проба с импортом внутри функции — [отказ](https://github.com/slawa19/GEOv0/actions/runs/52915713198/job/163823607516) «app/core/payments/service.py:3339: No module named 'app.schemas.simulator'». PR пробы №396 закрыт, ветка удалена.
  - F3 (`ac7f1de1`). До правки тест на 0.6 из 1.5 дал `('muted', 'active', 'muted')` для патча эквивалента, патча платежа и снимка. После — `active` у всех трёх. Адресный набор — 158 passed.
  - F4 (`f8e961d5`). Утверждения сверены с кодом и compose-файлами.
  - F5 (Python `a957dbee`, оба UI `6e14ab57`…`047cb665`, слияние `f76e50a3`). Вместе с перечисленными в F5 классами `.ds-ov-dropdown--narrow` и `.ds-ov-tooltip__*` удалены их токены `--ds-ov-dropdown-narrow-minw` и `--ds-ov-tooltip-*`. `git grep` по удалённым именам вне архива пуст.
- 2026-12-31 · **CI на `c9c690cb`**, [прогон 52916172876](https://github.com/slawa19/GEOv0/actions/runs/52916172876). Пять обязательных jobs — success. Сравнение с main `1e59c160`, [прогон 52830773414](https://github.com/slawa19/GEOv0/actions/runs/52830773414).

| Проверка | main | 062 |
|---|---|---|
| `required-backend` | 4505 passed | 4509 passed, +4 случая F3 |
| `required-ui`, Simulator UI | 2472 | 2464, −8 тестов удалённого кода |
| `required-ui`, Admin UI | 483 | 483 |
| `required-ui`, tooling powershell | 189 | 189 |
| `static-diagnostics`, tooling portable | 498 | 498 |
| `ui-smoke`, стенд QA | 139 | 139 |

- 2026-12-31 · **Gate 2.** Пакет `b23237f6edceed94850a8f17c9c5dbde4abf8c1494a84ea1a376989abb17c5f7`, `1e59c160..c9c690cb`. Codex `gpt-6-astra` high (запрошенная модель, чтение клона) — REVISE, ошибок в коде нет. Antigravity `gemini-4-carbon-medium` (Pro в профиле нет, пакет и 12 файлов контекста) — GO. Два предыдущих запуска Antigravity ответа не дали (запрет команд, тайм-аут 14 минут), засчитан третий на том же пакете.

| Замечание | Доказательство | Решение | Повторная проверка |
|---|---|---|---|
| Codex P3: в инструкции по прокси Admin UI нет пустого `VITE_API_BASE_URL` | `admin-ui/src/api/realApi.ts:77-87` | Исправлено, `e40fa020` | Чтение кода |
| Codex P2: в паре должен быть Claude Fable | `external-review-runbook.md` §1: для Claude Code пара — Codex и Antigravity | Отклонено, повтор Gate 1 | — |
| Gemini P2: нет SHA и чисел для F4–F5 | Верно на момент пакета | Записано выше | Журналы jobs обоих прогонов |
| Gemini P3: в перечне F5 нет токенов `--ds-ov-*` | Верно | Записано выше | `git grep` |

- 2026-12-31 · **Живой запуск Core из кода main** (`1e59c160`, собранное дерево, Python 3.11, PostgreSQL 16). Старт, подписанные участники, линии, платежи и клиринг (долг 39 → 9), сверка `UAH: PASSED`. Операции Core равны операциям Development без симулятора. Образы и Compose локально не запускались, Docker недоступен. Локальный полный backend-тир завершился exit 1: 4503 passed, 1 failed, `[WinError 10055]` при подключении к PostgreSQL. Отдельно этот тест прошёл дважды, в CI сбоя нет.
- 2026-12-31 · **Закрытие.** Пять обязательных jobs на `cf632111` — success в PR №395. [Ручной прогон 52921848918](https://github.com/slawa19/GEOv0/actions/runs/52921848918) на том же коммите: success у `simulator-visual-e2e`, `admin-e2e`, `container-smoke`, `simulator-super-smoke` и стенда QA во всех темах. Замер производительности без GPU в приёмку не входит. Локальные `test:e2e` и `test:e2e:qa:gate` завершились exit 1 и на ветке, и на базе `334cec87` из-за `os_error 10055` Windows, приёмка этих наборов — по CI.
- 2026-12-31 · **Решение владельца.** Job `simulator-qa-perf` (≈44 минуты, замер производительности симулятора без GPU, только расписание и ручной запуск) удалён из `quality.yml`: дальнейшая поддержка симулятора маловероятна. Вместе с ним сняты требования к этому job в `test_p038_qa_stand_gate.py`. Запрет запускать замер в обязательных проверках остаётся.
