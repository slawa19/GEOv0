# Specs — реестр программ и порядок работ

**Обновлено:** 2026-12-30. 056 и 057 вошли в main. Реализована 058, локальное учение G11 пройдено. Предыдущая ревизия — 2026-12-14 (программа `055` — ревизия репозитория, уборка `.local-run/`, слитых веток и архивов, сжатие `specs/README.md` и `specs/BACKLOG.md`, актуализация `AGENTS.md` и документации). Полные исторические тексты реестра до сжатия сохранены на теге `cleanup/055-before` (`git show cleanup/055-before:specs/README.md`).

**Это точка входа для агента.** Если вопрос звучит «что делать дальше» — ответ в разделе [`## Статус авторизации`](#статус-авторизации). Ничего не начинайте по документу из `plans/`: по `AGENTS.md` §13 он не source of truth.

## Где что лежит

| Каталог / файл | Назначение | Git |
|---|---|---|
| `specs/` | Формальные программы `001`–`058`: `spec.md` (+ `plan.md`/`tasks.md` у `001`/`002`) | да |
| `specs/BACKLOG.md` | Активные узкие находки, отложенное и реестр §17 («не переоткрывать») | да |
| `specs/BACKLOG-ARCHIVE.md` | Архив подробных записей о принятых рисках, «Принято» и закрытых пунктов (до 2026-10-07) | да |
| `docs/` | Нормативная документация (`docs/ru/` — единственное поддерживаемое дерево) | да |
| `plans/` | Приватные рабочие заметки (не source of truth) | **нет** (`.gitignore`) |
| `api/openapi.yaml` | REST wire contract — авторитет №1 | да |

Правила: [`AGENTS.md`](../AGENTS.md) (приоритеты, гейты, оркестрация), [`docs/ru/documentation-rules.md`](../docs/ru/documentation-rules.md) (структура и статусы), [`docs/codex-orchestrator-rule.md`](../docs/codex-orchestrator-rule.md) (роль оркестратора), [`docs/external-review-runbook.md`](../docs/external-review-runbook.md) (внешнее ревью).

## Реестр программ

| # | Программа | Статус | Ключевая поверхность / итог |
|---|---|---|---|
| 001 | [codebase-renovation](001-codebase-renovation/spec.md) | ✅ Закрыта 2026-08-09 | Весь репозиторий (5 остатков → 002 / BACKLOG / T608) |
| 002 | [payment-integrity-follow-up](002-payment-integrity-follow-up/spec.md) | ✅ Закрыта 2026-08-11 (`P000`–`P205`) | `app/core/payments/`, `app/core/clearing/` (interlock) |
| 003 | [clearing-transaction-ownership](003-clearing-transaction-ownership/spec.md) | ✅ Закрыта 2026-08-11 (`T300`–`T307`) | `app/core/clearing/`, recovery/clearing TX ownership |
| 004 | [payment-conflict-taxonomy](004-payment-conflict-taxonomy/spec.md) | ✅ Закрыта 2026-08-11 (`T400`–`T408`) | `payments/`, `main.py` handlers |
| 005 | [runtime-security-hygiene](005-runtime-security-hygiene/spec.md) | ✅ Закрыта 2026-08-11 | `api/deps.py`, `main.py`, `health.py`, `docker/` |
| 006 | [verification-integrity](006-verification-integrity/spec.md) | ✅ Закрыта 2026-08-12 (`T600`–`T611`) | `tests/`, CI, SSE-ветвление |
| 007 | [simulator-analytics-surface](007-simulator-analytics-surface/spec.md) | ✅ Реализация закрыта 2026-08-21 | `simulator-ui/v2/`, `metrics_bottlenecks.py`; открыты только долги `T716`/`T717` |
| 008 | [surface-code-review](008-surface-code-review/spec.md) | 🟡 Фаза I закрыта 2026-08-20; фаза II — только `fix now` | Весь продуктовый код (read-only); класс «в спеку» разведён в `009`–`014` |
| 009 | [p1-reproducers-first](009-p1-reproducers-first/spec.md) | ✅ Закрыта 2026-08-22 | `api/v1/simulator.py`, `simulator/storage.py`, `trustlines/` |
| 010 | [money-core-fail-closed](010-money-core-fail-closed/spec.md) | ✅ Закрыта 2026-08-22 | Периметр симулятора (`F-010-3`/`F-010-4`), fail-closed денежного пути |
| 011 | [canon-describes-what-it-returns](011-canon-describes-what-it-returns/spec.md) | ✅ Закрыта 2026-08-24 (принятие риска, `BACKLOG`) | `api/openapi.yaml`, `responses=`, проверка конформности ответов |
| 012 | [money-precision-and-representation](012-money-precision-and-representation/spec.md) | ✅ Закрыта 2026-09-10 (принятие риска, `BACKLOG`) | `utils/{validation,money}.py`, `Numeric(20, 8)`, `Equivalent.precision` `0..8` |
| 013 | [frontend-data-honesty](013-frontend-data-honesty/spec.md) | ✅ Закрыта 2026-09-11 (принятие риска, `BACKLOG`) | Оба фронтенда, `_graph_fetch_transactions`, честность отображения |
| 014 | [false-green-guards](014-false-green-guards/spec.md) | ⏸️ **Приостановлена 2026-09-11** (решение владельца) | Выполнено 5/13 (zero-sum снят `T1402`); 7 задач заморожены, `T1406` → 015 |
| 015 | [financial-core-verification](015-financial-core-verification/spec.md) | ✅ Закрыта 2026-09-21 (`T1509`, §19.5) | `invariants.py`, `integrity.py`, baseline сверки, удержание эквивалента |
| 016 | [duplicate-policy-owners](016-duplicate-policy-owners/spec.md) | 🔒 **Не авторизована** (решение 2026-09-14, §19.5) | 8 × P2 дублирования политики; запись аудита (без реализации) |
| 017 | [postgres-only-engine](017-postgres-only-engine/spec.md) | ✅ Закрыта 2026-09-24 | PostgreSQL — единственный движок приложения, тестов и CI |
| 018 | [single-debt-writer](018-single-debt-writer/spec.md) | ✅ Закрыта 2026-09-24 | `Book` — единственный писатель долгов; журнал пишет триггер БД (`029`) |
| 019 | [payment-one-transaction](019-payment-one-transaction/spec.md) | ✅ Закрыта 2026-09-25 | Платёж в 1 TX; `engine.py`/`recovery.py`/`prepare_locks` удалены; `money_boundary.py` |
| 020 | [clearing-one-transaction](020-clearing-one-transaction/spec.md) | ✅ Закрыта (суженная) 2026-09-26 | Стадия 1; замена детектора остановлена и заменена целью 023 |
| 021 | [simulator-as-domain-client](021-simulator-as-domain-client/spec.md) | ✅ Закрыта 2026-09-28 (`T2110`, §19.5) | `app/core/simulator/`, внутренний путь `TrustLineService`, единый `tick.py` |
| 022 | [ui-shell-reduction](022-ui-shell-reduction/spec.md) | 📝 **Черновик** 2026-09-21 (остаток не авторизован) | Админка исполнена в 032 S4; симулятор — в 034; остаток требует отдельного решения |
| 023 | [clearing-as-flow](023-clearing-as-flow/spec.md) | ✅ Закрыта 2026-09-28 (`T2306`, §19.5) | Планировщик MTCS, сверка v2, общий раннер, удаление `auto_clear` |
| 024 | [core-hygiene](024-core-hygiene/spec.md) | ✅ Закрыта 2026-10-02 (Ш1–Ш7, §19.5) | Чистка `app/`, видимость сверки, ёмкость (вариант б), SQLSTATE |
| 025 | [test-asset-consolidation](025-test-asset-consolidation/spec.md) | ✅ Закрыта 2026-10-03 (`T2513`, §19.5) | Выделен `tooling-tests/`, удалены дубли, миграция клиринга `T2508.1` |
| 026 | [geo-alignment](026-geo-alignment/spec.md) | ✅ Закрыта 2026-10-02 (S1–S4; S5 отменён) | Линии доверия приведены к GEO (снижение ниже долга, закрытие с долгом) |
| 027 | [concurrent-payments](027-concurrent-payments/spec.md) | ✅ Закрыта 2026-10-04 (`T2700`–`T2707`) | Переход с `SERIALIZABLE` на `READ COMMITTED` и блокировки линий |
| 028 | [backlog-rework](028-backlog-rework/spec.md) | ✅ Закрыта 2026-10-05 (`T2899.6`, В-1…В-11) | Миграции 034–036, инвариант шага, заморозка, переработка `BACKLOG.md` |
| 029 | [backlog-closure](029-backlog-closure/spec.md) | ✅ Закрыта 2026-10-05 (`T2995`, §19.5) | S0–S5 закрытие открытого беклога, починка `Simulator visual E2E` |
| 030 | [zero-sum-protection](030-zero-sum-protection/spec.md) | ✅ Закрыта 2026-10-06 (`T3008`–`T3009`, §19.5) | S1–S6; `S7` (`T3007`, F-030-18) исполнена программой 032 |
| 031 | [backlog-quick-close](031-backlog-quick-close/spec.md) | ✅ Закрыта 2026-10-06 (`T3191`, §19.5) | Закрытие 22 остатков 029/030 |
| 032 | [admin-refactoring](032-admin-refactoring/spec.md) | ✅ Закрыта 2026-10-07 (`T3290`, §19.5) | Удаление mock-режима Admin UI, аналитики/инцидентов, исполнение 030 S7 |
| 033 | [backlog-after-032](033-backlog-after-032/spec.md) | ✅ Закрыта 2026-10-07 (`T3391`, §19.5) | 7 остатков после 032 (Integrity, регистр эквивалента, лаунчеры) |
| 034 | [simulator-thin-client](034-simulator-thin-client/spec.md) | ✅ Закрыта 2026-10-21 (`T3490`, §19.5) | S1–S5, S8, S9 (тур); S6 описан (разделение корня отложено) |
| 035 | [post-audit-continuation](035-post-audit-continuation/spec.md) | ✅ Закрыта 2026-10-10 (`T3590`, §19.5) | A1–A11, B1/B3, C1, D; чистка детекторов `/clearing/cycles` |
| 036 | [narrative-demo-scenarios](036-narrative-demo-scenarios/spec.md) | ✅ Закрыта 2026-10-09 (`T3690`, §19.5) | Эпизоды сценария, scripted-события, `community-story-10` |
| 037 | [manual-payment-mobile-prototype](037-manual-payment-mobile-prototype/spec.md) | ✅ Закрыта 2026-10-10 (`T3790`, §19.5) | Адаптивные панели Interact и идемпотентность `payment-real` |
| 038 | [simulator-ui-qa-stand](038-simulator-ui-qa-stand/spec.md) | ✅ Закрыта 2026-10-11 (`T3890`, §19.5) | Автостенд Simulator UI без GPU (`ui-smoke` + `qa-stand`) |
| 039 | [simulator-ui-readability](039-simulator-ui-readability/spec.md) | ✅ Закрыта 2026-10-20 (`T3990`, §19.5) | Читаемость канвы, 4 семантических цвета, 2 темы (`saas` + `hud`) |
| 040 | [second-reviewer-argon](040-second-reviewer-argon/spec.md) | ✅ Закрыта 2026-10-19 (`T4090`, §19.5) | Выборочный второй ревьюер Argon (3 триггера), журнал полезности |
| 041 | [verification-diet](041-verification-diet/spec.md) | ✅ Закрыта 2026-10-20 (`T4190`, §19.5) | Запрет сужающих флагов без числа тира, доки вне тестов, удаление `v1` |
| 042 | [fixtures-run-mode-removal](042-fixtures-run-mode-removal/spec.md) | ✅ Закрыта 2026-10-18 (`T4290`, §19.5) | Удалён серверный режим `fixtures` (`fixtures_runner.py`, CHECK в БД) |
| 043 | [demo-screen-minimal](043-demo-screen-minimal/spec.md) | ✅ Закрыта 2026-10-17 (`T4390`, §19.5) | Минимальный единый экран демо (≤7 контролов, переключатель «Подробнее») |
| 044 | [public-demo-per-visitor-runs](044-public-demo-per-visitor-runs/spec.md) | ✅ Закрыта 2026-10-19 (`T4490`, §19.5) | Индивидуальные прогоны на посетителя, лимит `N`, idle-стоп |
| 045 | [overlay-windows-density](045-overlay-windows-density/spec.md) | ✅ Закрыта 2026-10-18 (`T4590`, §19.5) | Единая шкала размеров и плотность всплывающих окон Simulator UI |
| 046 | [ui-language](046-ui-language/spec.md) | ✅ Закрыта 2026-10-20 (`T4690`, §19.5) | Полноценная локализация RU/EN, единый словарь и паритет |
| 047 | [integrity-checkpoint-memory](047-integrity-checkpoint-memory/spec.md) | ✅ Закрыта 2026-10-19 (`T4790`, §19.5) | Суточная сверка целостности, потоковое чтение журнала (`T4703`) |
| 048 | [demo-ui-revision](048-demo-ui-revision/spec.md) | ✅ Закрыта 2026-10-20 (`T4890`, §19.5) | Разведение зритель/админ/`?debug=1`, единая форма ошибки |
| 049 | [demo-screen-polish](049-demo-screen-polish/spec.md) | ✅ Закрыта 2026-10-21 (`T4990`, §19.5) | Эргономика, лента последних действий, снятие технического кода с экрана |
| 050 | [realistic-demo-scenarios](050-realistic-demo-scenarios/spec.md) | ✅ Доставлена (PR #359, 2026-10-27) | Генератор и измеритель реалистичных сценариев `*-realistic-v2` |
| 051 | [orchestration-hierarchy](051-orchestration-hierarchy/spec.md) | ✅ Закрыта 2026-10-27 (PR #356) | Четырёхуровневая иерархия оркестрации (обновлена в `055` под симметрию) |
| 052 | [complete-clearing](052-complete-clearing/spec.md) | ✅ Доставлена (PR #361, 2026-10-27) | Полный проход клиринга без 5 с отсечки с emergency-лимитом 60 с |
| 053 | [expanded-demo-review](053-expanded-demo-review/spec.md) | ✅ Доставлена (PR #363, 2026-10-29) | Расширенное ревью 050/052 + 2 follow-up (закрытие линии, tick-bound кэш) |
| 054 | [legacy-code-review](054-legacy-code-review/spec.md) | ✅ Закрыта 2026-10-30 (`T5490`, §19.5) | 7 блоков ревью, волны правок A–G, Black на `app/` |
| 055 | [repo-cleanup-and-docs-refresh](055-repo-cleanup-and-docs-refresh/spec.md) | ✅ Закрыта 2026-12-14 (`T5590`, §19.5) | Чистка `.local-run/` и слитых веток, архивация дампов/EN/PL (`evidence/055-before`, `archive/docs-en-pl-frozen-2026`), сжатие `README`/`BACKLOG`/`AGENTS.md`, `broken=0` |
| 056 | [Подключение внешних клиентов](056-external-client-access/spec.md) | D2 поставлен · 30.12.2026 | Паспорт хаба, доверенный вход, права, регистрация и CORS |
| 057 | [Оценка платежа в обоих направлениях](057-bidirectional-max-flow/spec.md) | Проверено в PR №390 · 30.12.2026 | Оценка входящего и исходящего платежа только для участника пары |
| 058 | [Эксплуатация и восстановление хаба](058-hub-operations/spec.md) | Реализация и локальное G11 проверены · 30.12.2026 | Перед пилотом — проверка операторской инфраструктуры |

---

## Статус авторизации

### Текущие активные / неавторизованные программы

**Продолжение 056–058 · 30.12.2026.** Согласование границ завершено. Проверки этапа 0 открыты. Состояние работ в GEO:

- [x] **GEO-D, XLO-D и GEO-C.** В [браузерной проверке D](../docs/ru/04-api-reference.md#подключение-локального-клиента-xlo) подтверждены потеря ответа, чтение обеими сторонами и повтор одного запроса. Итог — одно изменение долга на 500 UAH. Первый прогон D использовал v1.
- [x] **GEO-S и GEO-R.** Учтён ответ XLO, сверены 001–003 и T-GEO-01…07. [Итог Gate 1](#geo-r-30122026).
- [x] **A03.** XLO §9 подтвердил D v1, таблицу 001 и окно issued_at в 002.
- [x] **Приёмка 056 и 057.** [PR №390](https://github.com/slawa19/GEOv0/pull/390) прошёл [обязательные проверки](https://github.com/slawa19/GEOv0/actions/runs/52772390171). [Gate 2 и границы проверки](057-bidirectional-max-flow/spec.md#проверка-реализации). После [проверки контейнера](https://github.com/slawa19/GEOv0/actions/runs/52777920684) изменения вошли в main. Эксплуатационного запуска не было.
- [x] **GEO-D2 со стороны GEO.** На HTTPS-стенде с отдельным origin проверены паспорт, v2, CORS и платёж. XLO отметил получение в спецификации 001. XLO подтвердил собственный прогон в §10 журнала координации. GEO независимо сверил единственный эффект платежа в PostgreSQL. См. [результаты](056-external-client-access/spec.md#проверка-реализации).
- [x] **057.** Проверены входящая и исходящая оценки, расчёт по фактическому долгу и отказ для третьей стороны до чтения графа. [Отчёт](057-bidirectional-max-flow/spec.md#проверка-реализации).
- [x] **Реализация 058.** [Порядок внедрения и возврата](../docs/ru/backend/hub-operations.md) подготовлен. Владелец разрешил реализацию 058 30.12.2026. T-GEO-06 и локальные проверки T-GEO-07 прошли два внешних ревью. XLO подтвердил G11 в §11. До пилота нужны два независимых шлюза и учение на копии операторской инфраструктуры. Публичный запуск и реальные обязательства исключены.
- [ ] **GEO-0.** Стенды A и D проверены. Ожидаются B, C, E от XLO. Эти проверки не блокируют серверные работы.

Завершение этапа 0 требует результатов совместных стендов и сверки затронутых спецификаций. Готовность сервера отдельно от клиентской проверки не закрывает платёжный сценарий.

- **Авторизация владельца 30.12.2026.** Реализовать 056 и поставить стенд GEO-D2, затем 057. Подготовить регламент 058 и по следующему поручению владельца реализовать 058 с внешними ревью. Эксплуатационный запуск, реальные обязательства и федерация в объём не входят.

- **`055` (`repo-cleanup-and-docs-refresh`) — ✅ ЗАКРЫТА 2026-12-14 (`T5590`, §19.5):** все срезы (`T5500`–`T5590`) реализованы, проверены на Gate 2 и доставлены на ветке `chore/055-repo-cleanup` (PR к `main`).
- **`008` (`surface-code-review`) — частично открыта (2026-08-20):** фаза I закрыта; фаза II открыта **только** на узкий класс `fix now`; класс «в спеку» переведён в `009`–`014`.
- **`014` (`false-green-guards`) — ПРИОСТАНОВЛЕНА 2026-09-11:** решением владельца пауза, 7 задач заморожены (ни одна не касается денежного ядра).
- **`016` (`duplicate-policy-owners`) — НЕ АВТОРИЗОВАНА:** решением владельца 2026-09-14 по `AGENTS.md` §19.5 (рефакторинг без наблюдаемой потери не авторизуется при наличии продуктовых фаз).
- **`022` (`ui-shell-reduction`) — ЧЕРНОВИК (остаток не авторизован):** админская часть исполнена в `032` S4, симуляторная — в `034`; остаток требует отдельного решения владельца.
- **`007` (`simulator-analytics-surface`) — реализация закрыта 2026-08-21:** открыты только долги `T716`/`T717`.
- **Отложено решением владельца (`specs/BACKLOG.md#отложено-решением-владельца`):**
  1. **Мобильное приложение участника (PWA, `docs/ru/pwa/`)** и пререквизиты (Redis/отзыв refresh-токенов, `029`/`031`) — **не планировать и не начинать**, пока движок, админка и демо полностью не оттестированы и стабилизированы (решение 2026-10-16).
  2. **Справочник участников** — скрыть чужих участников от не-админов перед любым не-демо использованием (`2026-10-20`).
  3. **Админские экраны `Events` и `Transactions / Clearing` (В-5)** — фаза после ядра (`2026-10-04`).
  4. **Разделение корня Simulator UI (034 S6, F-034-19)** — только описание `s6-root-split-notes.md`, реализация после ручной приёмки демо (`2026-10-16`).

### Исключения и правила процесса, действующие постоянно

- **Не начинайте работу** по неавторизованной программе или по заметкам из `plans/`.
- **Пилот MiniMax (`specs/BACKLOG.md` от 2026-10-31):** волны правок M1/M2 слиты (`PR #382`, `#383`, `#384`); остатки (`M7` warm-start relayout и прочие) ждут отдельного решения владельца.
- **Упрощение ядра (018–021, 034, 035 A/B):** историческое исключение из §19.5 закрыто вместе с этими программами; новые рефакторинги без наблюдаемой потери не авторизуются без отдельного решения владельца.
- **Денежное ядро стабильно** (решение глобальной оценки 2026-10-16): без воспроизведённой потери на денежном пути `app/core/payments/`, `app/core/clearing/`, `app/core/ledger/` не рефакторятся.


## GEO-R 30.12.2026

Приняты проекты [056 · T-GEO-01…04](056-external-client-access/spec.md), [057 · T-GEO-05](057-bidirectional-max-flow/spec.md), [058 · T-GEO-06…07](058-hub-operations/spec.md). Решения в Changelog каждой спеки, актуальный объём работ указан в разделе авторизации.

Обе модели получили одну редакцию каждого пакета без чужих выводов. Claude Code 2.1.356, Fable 5.2 High и Antigravity CLI 1.6.4, Gemini Carbon Medium через профиль подписки (Pro в рабочем профиле недоступен). Оба вернули REVISE по правилам и по проектам. Оркестратор проверил замечания, исправил документы. Повторная проверка изменений Fable дала PASS на обоих пакетах. Все шесть вызовов завершились с кодом 0. Ревьюеры работали по переданным материалам. Реализация 056–058 и её испытания в объём ревью не входили.

| Пакет | SHA-256 исходного пакета | SHA-256 проверки исправлений |
|---|---|---|
| Правила и GEO-D | `0cea507b6adeca74c6cdf57c6ebb9ec3e1a9057f425353a95d1c6c205e7cbab7` | `3c24fe5518c7c3458e22f565b46e9246afeb445501a14589867d8df43d12fc4a` |
| 056–058 и стыки XLO | `fca99f48354001b52a44d4c52cc93afec86c20f2976fc96c75afff0f2f2d2003` | `44fdb7b6756291ee252fab01bbbc32345d8354234e1bec4292e936c5e046e4de` |

По правилам обе модели указали на неоднозначность выбора пары. Явно закреплены полный порядок по умолчанию, роль главной сессии, границы короткого пути и проверка фактической модели. По GEO-D разделены серверная проба и браузерный платёж. Предложение хранить секрет между перезапусками отклонено. Повторный вход достаточен, обе локальные формы origin и сохранность UAH проверены после перезапуска. Материалы проверки локально в `.local-run/codex-review/geo30/`.
