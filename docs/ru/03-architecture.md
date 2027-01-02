# Архитектура текущей реализации

Этот документ — карта работающих компонентов и границ владения состоянием.
REST-контракт задаёт [OpenAPI](../../api/openapi.yaml), денежную семантику —
[протокол](02-protocol-spec.md) и [решения](09-decisions-and-defaults.md).
[Исходный проект архитектуры](archive/2026-12-design.md) сохранён как исторический
проект: его схемы будущего и примеры классов не описывают текущий backend.

## Технологический стек

| Поверхность | Реализация и точка входа |
|---|---|
| Backend | Python 3.11, FastAPI, Pydantic v2. Точки входа [Core](../../app/hub_app.py) и [Development с симулятором](../../app/main.py), общий [API router](../../app/api/router.py) |
| Хранилище | PostgreSQL через SQLAlchemy async/asyncpg, Alembic; [session.py](../../app/db/session.py), [миграции](../../migrations/versions/) |
| Admin UI | Vue 3, TypeScript, Vite, Pinia, Element Plus; [package.json](../../admin-ui/package.json), [src](../../admin-ui/src/) |
| Simulator UI v2 | Vue 3, TypeScript, Vite; [package.json](../../simulator-ui/v2/package.json), [src](../../simulator-ui/v2/src/) |
| Redis | Опциональное общее хранилище отзыва refresh-токенов, rate limits и распределённых locks/leases; [security.py](../../app/utils/security.py), [deps.py](../../app/api/deps.py), [distributed_lock.py](../../app/utils/distributed_lock.py) |

Это централизованный community hub: backend принимает решения, PostgreSQL хранит
долги и журнал, UI показывает состояние и отправляет команды. В репозитории
поддерживаются Admin и Simulator; самостоятельный клиент участника и межхабовая
платёжная сеть не являются поставленной поверхностью.

```mermaid
flowchart TD
    Admin["Admin UI"] --> API["FastAPI: auth, DTO, access checks"]
    SimUI["Simulator UI v2"] --> API
    API --> Domain["Payments, trustlines, clearing"]
    API --> Runtime["Simulator runtime"]
    Runtime --> Domain
    Domain --> Book["Book: debt effects"]
    Book --> PG["PostgreSQL: debts, journal, transactions"]
    Domain --> PG
    API --> Redis["Redis: optional shared controls"]
    Runtime --> Events["SSE and local artifacts"]
```

Стрелки показывают вызовы и запись, а не гарантии доставки. SSE и локальные
артефакты не заменяют подтверждённую запись денег в PostgreSQL.

## Границы модулей и состояние

| Владелец | Ответственность | Где живёт состояние |
|---|---|---|
| [API](../../app/api/v1/), [schemas](../../app/schemas/) | HTTP, входная валидация, зависимости авторизации, публичные ответы | Request и короткие DB sessions |
| [PaymentService](../../app/core/payments/service.py), [PaymentRouter](../../app/core/payments/router.py) | Идентичность платежа, выбор маршрутов, попытка исполнения и её итог | Transaction в БД; route graph cache в памяти процесса |
| [Payment posting](../../app/core/payments/posting.py) | Привязка маршрутов к заблокированным линиям и проводка декларации. Не знает о подписи клиента, попытках и HTTP | Транзакция вызывающего |
| [MoneyBoundary](../../app/core/money_boundary.py) | Порядок row locks, isolation, stop/hold и проверка изменения позиций | Текущая DB-транзакция |
| [TrustLineService](../../app/core/trustlines/service.py) | Создание/изменение линий, policy, закрытие и проверки долга | PostgreSQL |
| [Book](../../app/core/ledger/book.py) | Единственный прикладной писатель `debts`, объявление операции и эффекты | Savepoint внутри транзакции владельца |
| [Clearing runner](../../app/core/clearing/runner.py) | Snapshot → план → последовательность occurrences → replan | План в памяти; завершённые occurrences в PostgreSQL |
| [Integrity](../../app/core/integrity.py), [reconciliation](../../app/core/ledger/reconciliation.py) | Единый вердикт `evaluate_invariants`, checkpoints и независимая сверка долгов с журналом/intent | PostgreSQL; состояние фоновой задачи в процессе |
| [Simulator runtime](../../app/core/simulator/runtime_impl.py) | Registry сценариев/прогонов, lifecycle, tick, подписчики | Активные RunRecord и очереди в памяти; persistence отдельно |
| [CoreSettings](../../app/settings.py) и [настройки Development](../../app/config.py) | Загрузка и startup guards | Объект настроек текущего процесса |

PostgreSQL — единственный движок. Приложение требует `postgresql+asyncpg` и
`READ COMMITTED`: после ожидания row lock денежный писатель должен увидеть
состояние, зафиксированное предыдущим владельцем. Это проверяется и настройками,
и [MoneyBoundary](../../app/core/money_boundary.py); `SERIALIZABLE` не является
допустимым deployment override.

### Направление зависимостей

```text
api/v1/payments                        api/v1/simulator*, core/simulator
      │                                              │
      ▼                                              │
core/payments/service.py ◄───────────────────────────┤
      │                                              ▼
      ▼                                   core/clearing/runner.py
core/payments/posting.py                             │
bind_routes · apply_declaration                      ▼
      │                                   core/clearing/service.py
      └──────────────────────┬───────────────────────┘
                 ┌───────────┴───────────┐
                 ▼                       ▼
      core/money_boundary.py     core/ledger/book.py
```

Схема показывает путь денег, а не все импорты. Правила:

1. `posting.py` не импортирует сервис платежей, маршрутизатор, API и симулятор.
   Проводку вызывают только модули из списка в
   [тесте границ](../../tests/unit/test_p064_posting_boundaries.py); сейчас это один `PaymentService`.
   Обязанности вызывающего — изоляция, блокировки, строка `Transaction`, откат —
   перечислены в docstring `apply_declaration`; код их не проверяет.
2. Платежи и клиринг не импортируют будущий межхабовый модуль. Чтение его резервов
   разместится не выше `money_boundary.py`. Модуля и резервов пока нет, тестом это правило не закреплено.
3. Долги меняет только `Book`, локальный платёж остаётся одной транзакцией, порядок блокировок:
   участники → линии → эквивалент → долги.

Общее направление слоёв закрепляет [тест импортов](../../tests/unit/test_p064_import_direction.py):
ядро не импортирует API и точки входа, ядро вне симулятора не импортирует симулятор,
`db`, `utils` и `schemas` не импортируют ядро, циклов импорта нет. Импорт по строке тест не видит.

Нельзя вывести единый Unit of Work только из имени сервиса. `PaymentService.pay`
владеет попыткой и commit; `execute` и `create_payment_internal_staged` работают
в транзакции вызывающего кода. `ClearingService.execute_occurrence` сам завершает
транзакцию переданной session. Эти контракты описаны у методов и определяют,
кто может выполнять retry, rollback и post-commit публикацию.

Runtime PATCH Admin-конфигурации меняет только Settings данного процесса;
аудит сохраняется в БД, значения не становятся общей persistent конфигурацией.
После restart снова применяется environment/`.env`. Подробности —
[справочник конфигурации](config-reference.md).

## Как проходит платёж

Вход — [payments API](../../app/api/v1/payments.py). Клиент передаёт `tx_id`,
получателя, эквивалент, сумму и подпись. Аутентификация определяет плательщика;
платёжная session создаётся отдельно от уже завершённого чтения auth.
При доступном Redis API также использует короткий lock плательщик/эквивалент;
денежная корректность обеспечивается DB-границей, а не этим внешним lock.

1. **Проверка запроса и идентичности.** `PaymentService` проверяет формат денег,
   подпись, участников, эквивалент и fingerprint запроса. Совпавший `tx_id` сам
   по себе недостаточен: сравниваются тип операции, инициатор и fingerprint.
   Тот же запрос получает сохранённый результат; иное использование ключа — конфликт.
2. **Маршрутизация.** `PaymentRouter` строит допустимые пути по линиям, долгам и policy.
   Graph cache ускоряет поиск, но не резервирует ёмкость. Устаревший граф может вызвать
   один повторный поиск по свежему графу; это отдельный бюджет от DB conflict retry.
3. **Binding под блокировками.** `posting.bind_routes` через `MoneyBoundary` блокирует участников и линии
   затронутых пар в установленном порядке. Проверки актуального статуса, stop/hold,
   ёмкости и ограничений выполняются на DB-состоянии после locks. Результат поиска
   пути не считается обещанием доступной ёмкости.
4. **Проводка.** `PaymentService` проверяет stop/hold эквивалента и вызывает
   `posting.apply_declaration`. Через `Book.operation` объявляются intent и эффекты `PaymentFlow`.
   Для каждого сегмента встречный долг уменьшается, остаток увеличивает долг
   отправителя сегмента; нулевая строка удаляется. Проверяются точность/ёмкость
   числового хранения, версии долгов и точное изменение net positions.
5. **Фиксация.** Успешная попытка сохраняет `PAYMENT/COMMITTED`, долги, конверт и
   журнал в одной DB-транзакции. После подтверждённого commit выполняются
   success metrics. Обычный платёж не инвалидирует route cache; его свежесть
   ограничена TTL и окончательной проверкой под блокировками. SSE-наблюдения
   публикуют вызывающие стадии симулятора после своего подтверждённого commit.

Направление линии доверия `from → to` — **кредитор → должник**; платёж использует
кредит в противоположном направлении. Суммы — `Decimal` и десятичные строки;
правила шага эквивалента и вместимости колонок принадлежат
[money validation](../../app/utils/validation.py) и [DB types](../../app/db/types.py).

### Отказ, retry и неизвестный commit

Владелец API-повторов — [PaymentService.pay](../../app/core/payments/service.py),
а не router, Book или HTTP-клиентская эвристика.

| Ситуация | Поведение |
|---|---|
| Отказ до допуска к исполнению | Строка платежа не создаётся; последующая отправка может пройти |
| Окончательный отказ после допуска | После подтверждённого rollback фиксируется `ABORTED` с ошибкой в отдельной короткой транзакции; тот же запрос воспроизводит результат. Если запись отказа не установила исход, возвращается retryable conflict |
| Транзакционный конфликт | Вся попытка отбрасывается; новая session/транзакция, ограниченные attempts, deadline и backoff. Исчерпание — retryable `409/E008`, без ложного терминального результата |
| Конкурентный insert того же `tx_id` | Resolver читает победителя в новой транзакции и проверяет идентичность; произвольный unique violation не считается таким replay |
| Потерян ответ COMMIT | Сначала чтение результата по идентичности. Если исход остаётся неизвестен, нет слепого повтора и нет записи `ABORTED`; клиент повторяет тот же запрос с тем же `tx_id` |
| Cancellation | Подтверждённый rollback допущенного платежа позволяет записать отказ, подтверждённый commit сохраняет успех. Неизвестный commit не объявляется rollback; отмена распространяется вызывающему коду |

В БД `PAYMENT` имеет только `COMMITTED` или `ABORTED`. Устойчивых `PREPARED`,
`prepare_locks` и фонового восстановления застрявших REST-платежей нет.
Replay сохранённого результата не выполняет денежные эффекты и не публикует
повторно commit-only события. Post-commit публикация best-effort: её сбой
не отменяет уже подтверждённый платёж; это не transactional outbox.

## Book, журнал и целостность

[Book](../../app/core/ledger/book.py) принимает типизированные эффекты, но не
владеет commit всей операции. В собственном savepoint он открывает конверт
`debt_operations`, устанавливает transaction-local `geo.operation_id`, применяет
эффекты, проверяет результат и завершает конверт. Исключение или cancellation
откатывает savepoint; невозможность безопасно откатить делает соединение непригодным
для commit, а не разрешает продолжить частично выполненную операцию.

[DB triggers](../../app/db/journal_triggers.py) пишут `debt_journal_entries` по
`OLD/NEW` изменённой строки и отказывают при отсутствии открытого конверта.
Это отделяет фактическую запись от того, что прикладной код намеревался записать.
Журнал и конверты защищены DB-ограничениями; применённые ревизии схемы —
[миграции Alembic](../../migrations/versions/).

Проверки выполняются на разных уровнях:

- Денежная транзакция проверяет допустимость изменения и инварианты до commit.
- Checkpoints фиксируют состояние эквивалента.
- Сверка сопоставляет текущие долги с baseline и суммой journal delta, затем
  пересчитывает поддерживаемые intent операций и проверяет соответствие transaction/operation.

[Maintenance jobs](../../app/core/maintenance_jobs.py) запускают проверки при старте
и периодически. Подтверждённый `FAILED` ставит integrity hold эквивалента вместе
с публикацией результата; деньги в нём отказываются. Более поздний `PASSED` не
снимает hold автоматически: требуется явное admin-действие с аудитом.
Ошибку проверки нельзя считать нулём нарушений; состояние задачи видно в readiness.
Практические действия — [runbook целостности](runbook-integrity-hold.md).

Это контроль согласованности, а не защита от администратора, переписавшего все
долги, журнал и intent согласованно. Baseline принимает начальное состояние,
не удостоверяет правильность начальных остатков. Границы доказательства и
поддерживаемые версии intent перечислены в [reconciliation](../../app/core/ledger/reconciliation.py).

## Клиринг

Все product callers проходят через [единый runner](../../app/core/clearing/runner.py):
ручной auto-clearing, действия/тики симулятора и отдельно включаемая периодическая задача хаба.
[Flow planner](../../app/core/clearing/flow_planner.py) читает snapshot и строит план,
не пишет деньги. CPU-планирование выполняется в отдельном process worker, после
освобождения read session, чтобы не блокировать event loop.

Runner последовательно передаёт плановые циклы как `ClearingOccurrence` в
[ClearingService](../../app/core/clearing/service.py). Каждая occurrence имеет
идентичность и descriptor; исполнение заново проверяет consent (то же правило
`allows_auto_clearing`, что у планировщика), perimeter,
stop/hold и суммы под locks, уменьшает долги через Book и фиксируется отдельно.
Совпавший occurrence ID воспроизводит успех только при совпавшем descriptor.

План может устареть: skip отбрасывает хвост и ведёт к ограниченному replan.
`complete` означает пустой план на свежем snapshot; budget/lease loss/исчерпание
replan дают явный interrupted result. Pass не является одной атомарной транзакцией:
ранее зафиксированные occurrences остаются успешными при позднем отказе/отмене.
Неизвестный commit разрешается по идентичности и не считается безопасным retry.
Отмена await планировщика не останавливает worker: поздний план отбрасывается.

Периодический хаб и real simulator должны использовать разные базы; пустая
история runs после cleanup сама по себе не доказывает изоляцию денежных данных.
Настройка и эксплуатационные ограничения — [deployment](05-deployment.md).

## Симулятор и SSE

[Runtime](../../app/core/simulator/runtime.py) — стабильный import entrypoint,
реализация — [runtime_impl](../../app/core/simulator/runtime_impl.py).
Активные прогоны, tasks, подписчики, event buffers и lifecycle принадлежат процессу.
[Storage](../../app/core/simulator/storage.py) сохраняет сведения о runs и метрики,
[ArtifactsManager](../../app/core/simulator/artifacts.py) — локальные артефакты.
Наличие этих записей не означает восстановление активной task после restart:
startup reconciliation помечает оставшиеся активными runs как ошибочные, best-effort.

В real mode симулятор использует реальные доменные сервисы и DB-данные в
[run perimeter](../../app/core/simulator/run_perimeter.py). Владельцем повторов
денежной фазы тика служит [money_replay](../../app/core/simulator/money_replay.py):
повторяется вся фаза на новой session со свежими snapshot и планом, а не последняя
платёжная action. Идентичность уже принятого платежа не регенерируется.
Публикация наблюдений происходит после подтверждённого commit; сбой следующей
стадии тика не разрешает повторить уже сохранённые деньги.

[SseBroadcast](../../app/core/simulator/sse_broadcast.py) упорядочивает event IDs,
replay prefix и подключение подписчика. Replay ограничен размером/TTL памяти,
очереди и число соединений ограничены. Недоступный replay не означает успешную
доставку пропущенных событий. Snapshot, payload aliases и события — отдельный
контракт [simulator schemas](../../app/schemas/simulator.py) и OpenAPI.
Транспорт SSE использует `simulator.event`, тип доменного события находится в payload;
это не WebSocket и не durable event bus.

Simulator UI может показывать статические demo fixtures; real mode обращается
к backend. Admin UI работает с реальным API, mock-режима у него нет.
Ограничения запуска и persistence — [документация симулятора](simulator/backend/README.md).

## Доступ и наблюдаемость

[AuthService](../../app/core/auth/service.py) проверяет подписанный challenge,
однократно погашает его и выдаёт JWT. Денежные команды участника дополнительно
проверяют подпись canonical payload; bearer-token не заменяет эту подпись.
Admin endpoints используют отдельный `X-Admin-Token` и проверки
[API dependencies](../../app/api/deps.py). Опциональный `ADMIN_DEV_MODE` разрешает
локальный allowlist-доступ только при `ENV=dev`; это отдельный dev-путь.

Анонимный simulator actor получает подписанную HttpOnly cookie; state-changing
cookie-запросы проходят Origin/CSRF-проверку. Доступ к run зависит от actor/owner,
а не от знания run ID. Startup guards требуют безопасные secrets, явную среду,
origin allowlist и выключенный DEBUG вне dev/test.

Refresh-токен одноразовый и связан с текущим хранилищем отзыва. Без Redis это
память одного процесса; после restart нужен повторный вход, несколько таких
процессов не дают общей refresh-сессии. При Redis важны `noeviction` и сохранность
revocation keys: частичная потеря данных ослабляет гарантию одноразовости.
Подробности — [deployment](05-deployment.md#сессии-участников-и-redis).

[Общий middleware](../../app/application.py) связывает запросы через `X-Request-ID`, возвращает
публичную error envelope и скрывает текст внутренних ошибок. Метрики доступны
при включённом флаге. `/healthz` показывает, что процесс отвечает. Для работы с данными
[оператор проверяет две пробы](05-deployment.md#health-и-perimeter-transport).
`/health` отражает состояние фоновых задач, а `/health/db` проверяет связь с PostgreSQL.

## Границы развёртывания и будущее

Текущие entrypoints — Windows dev-лаунчеры и Docker Compose. Runtime-вывод
находится под `.local-run/`; процессы лаунчеров защищены ownership metadata.
Конкретные команды, reset safety, миграционные ограничения, health и Redis —
[deployment guide](05-deployment.md); environment и build-time keys —
[config reference](config-reference.md); проверки — [testing guide](10-testing-framework.md).

Общая PostgreSQL/Redis база не превращает in-process simulator, SSE replay,
route cache и runtime Settings в общую распределённую систему состояния.
Репозиторий не поставляет HA-оркестрацию, durable job/event bus, полноценный
backup/restore, zero-downtime upgrade или P2P-консенсус.

Будущие PWA, межхабовые платежи, локальные узлы и федерация требуют отдельных
контрактов и авторизации. Их исходная мотивация сохранена в
[проекте архитектуры](archive/2026-12-design.md); она не является обещанием
текущего поведения и не заменяет реестр работ в [specs](../../specs/README.md).
