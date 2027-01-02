# Интеграция симулятора с PaymentEngine / GEO Core API (MVP)

Дата: **2026-01-28**

Назначение: зафиксировать, **как именно** SimulationRunner создаёт реальные платежи/клиринг в текущем GEO backend, чтобы:
- выполнялись SB-09/SB-10 (реальные платежи, понятные ошибки),
- сохранялись guardrails (идемпотентность, лимиты параллельности, таймауты),
- UI получал события `SimulatorEvent` (через SSE) без угадываний.

Source of truth:
- Endpoints и схемы: `api/openapi.yaml` (Payments + Clearing)
- Реализация payments: `app/api/v1/payments.py`, `app/core/payments/service.py` (платёж — одна транзакция; `engine.py` удалён программой 019)
- Реализация clearing: `app/api/v1/clearing.py`, `app/core/clearing/service.py`
- Протокол realtime: `docs/ru/simulator/backend/ws-protocol.md`
- Типы событий симулятора: `docs/ru/simulator/backend/simulator-domain-model.md`

---

## 1) Какие реальные API используются (в рамках monorepo)

### 1.1 Payments
В текущем backend уже есть Payments API:
- `POST /api/v1/payments` — создать платеж
- `GET /api/v1/payments/{tx_id}` — получить результат
- `GET /api/v1/payments` — список платежей
- `GET /api/v1/payments/capacity` — capacity check
- `GET /api/v1/payments/max-flow` — max-flow диагностика

Ключевые свойства:
- Поддержан `Idempotency-Key` (заголовок).
- На уровне API есть distributed lock по ключу: `dlock:payment:{sender_id}:{equivalent}`.
- В PostgreSQL денежный segment lock использует каноническую identity
  `(equivalent, unordered participant UUID pair)`; направление flow, trustline и audit не меняется.
- Все payment owners соблюдают порядок: полный sorted equivalent-owner set → transaction lock →
  canonical pair locks. Real tick захватывает configured set до денежной работы, executor — точный
  planned set до запуска staged actions.
- В `PaymentService.create_payment()` есть:
  - поиск маршрута (routing)
  - 2PC-like prepare/commit (через `PaymentEngine`)
  - явные таймауты (см. раздел 3)

---

## 1.3 Каноничный контракт результата payment (single source of truth)

Это правило фиксирует, **где** определяется форма результата платежа и маршрутов, и **кто** отвечает за валидацию.

**Source of truth:**

- Pydantic-модели результата: `app/schemas/payment.py` (`PaymentResult`, `PaymentRoute`).

**Контракт:**

- `PaymentResult.routes: Optional[List[PaymentRoute]]`
- `PaymentRoute = { path: List[str], amount: str }` (лишние поля запрещены)

**Единственная точка валидации payload → model:**

- `PaymentService._tx_to_payment_result()` валидирует `Transaction.payload.routes` через Pydantic.

**Правило для consumer-кода (например runner):**

- использовать `res.routes` напрямую;
- не выполнять «защитный парсинг» и не поддерживать несколько форм ответа в consumer-коде;
- несоответствие контракту считать багом/коррупцией данных и чинить на границе `PaymentService`.

### 1.2 Clearing
В текущем backend есть Clearing API:
- `GET /api/v1/clearing/cycles?equivalent=...` — циклы плана, который вычислил бы проход клиринга (без `max_depth`)
- `POST /api/v1/clearing/auto?equivalent=...` — выполнить auto clearing

Ключевые свойства:
- Guardrail: `CLEARING_ENABLED` может выключать clearing.
- **С 2026-10-19 (044 `T4406`)** оба маршрута отказывают (409 E008, `details.reason = simulator_real_runs_in_database | simulator_persistence_disabled`), где обнаружено использование симулятора: они действуют на весь эквивалент, а не на периметр прогона (`docs/ru/02-protocol-spec.md` §7.2). Симулятору они не нужны — см. §6.
- Есть distributed lock: `dlock:clearing:{equivalent}`.
- Резервов платежей нет (программа 019, стадия 5, `T1909`: таблица `prepare_locks` удалена миграцией `031`), поэтому
  клиринг не пропускает циклы «по резерву»; конкурентные платежи разводятся `SERIALIZABLE` и повтором всей транзакции.
- `execute_clearing_with_amount()` владеет одной попыткой целиком: успешный amount уже durable,
  любой `None` завершает попытку rollback и не оставляет row locks вызывающему.
- Идентичность occurrence — UUIDv5 плана, эквивалента и ordinal (программа 023; до 024 `T2417`,
  2026-10-02, исполнение без вхождения брало UUIDv5 от набора Debt UUID — такие записи только исторические).
  Повтор того же вхождения после потери подтверждения возвращает сохранённый `Transaction.payload.amount`,
  если записанный дескриптор совпадает, не применяя эффект повторно.
- Clearing берёт **исключительный** режим той же advisory-идентичности эквивалента, которую платёж, staged-фаза
  и инжект держат **разделяемой** (протокол §7.6.1). После preflight на одной pinned physical connection берётся
  session-level исключительный лок (он ждёт разделяемых держателей), acquisition-транзакция откатывается для
  свежего snapshot, и authoritative Debt reads, стоп/hold `FOR SHARE` и все попытки владельца повторов идут на
  этой же connection. Лок освобождается после разрешения коммита; при неподтверждённом unlock connection
  инвалидируется и физически закрывается. Попытка не занимает две pool connections.
  `55P03` остаётся bounded timeout, направление долгов и payload не меняется. На PostgreSQL входная
  `AsyncSession` должна быть привязана к `AsyncEngine`; externally bound `AsyncConnection` сервис
  отклоняет до preflight, чтобы не требовать второе соединение из pool.

---

## 2) Как runner вызывает «реальный» payment (варианты)

Требование SB-09: симулятор должен вызывать **реальную** платежную логику (routing + prepare/commit), а не мок.

### Вариант A (рекомендуемый для MVP): in-process вызов PaymentService
Runner вызывает `PaymentService.create_payment(...)` напрямую (внутри того же backend процесса), передавая `sender_id` и сформированный `PaymentCreateRequest`.

Плюсы:
- Максимальная производительность (без HTTP, без сериализации).
- Используется тот же код `PaymentService/PaymentEngine`, что и в API.
- Упрощает сбор метрик и контроль таймаутов.

Минусы / что надо явно решить в реализации:
- API требует `signature`, а runner должен её либо:
  1) генерировать и хранить приватные ключи виртуальных пользователей, либо
  2) иметь безопасный internal-only путь без подписи.

Рекомендация MVP:
- Добавить **внутренний метод** (не HTTP endpoint) для симулятора:
  - например `PaymentService.create_payment_internal(...)`, который:
    - не требует подписи,
    - но выполняет те же шаги routing→tx persist→prepare→commit,
    - и остаётся недоступным извне (только импорт внутри `app/core/simulator/*`).

Безопасность:
- internal метод должен быть доступен только в коде (не через FastAPI router).
- в production-сборках можно дополнительно защищать фичефлагом.

### Вариант B (строгая parity с клиентами): HTTP вызов собственного `/payments`
Runner действует как «виртуальный клиент»:
- для каждого simulated participant хранит приватный ключ,
- формирует canonical JSON payload и подпись,
- использует auth контекст (или отдельный тех-пользователь с правом действовать от имени PID).

Плюсы:
- Максимально близко к реальным клиентам.

Минусы:
- Существенно увеличивает объём работ (key management, auth), особенно для seed-сценариев.

---

## 3) Таймауты, ретраи, лимиты

### 3.1 Таймауты (есть в PaymentService)
В `PaymentService.create_payment()` используются настройки:
- `ROUTING_PATH_FINDING_TIMEOUT_MS` (по умолчанию 500ms)
- `PREPARE_TIMEOUT_SECONDS` (по умолчанию 3s)
- `COMMIT_TIMEOUT_SECONDS` (по умолчанию 5s)
- `PAYMENT_TOTAL_TIMEOUT_SECONDS` (по умолчанию 10s)

Поведение:
- при `asyncio.TimeoutError` rollback/abort доводятся до terminal result до закрытия session, затем кидается `TimeoutException`;
- `CancelledError` сохраняется, но после возможной записи tx выполняется тот же terminal cleanup;
- уже закоммиченный платёж определяется read-before-abort и не переводится в `ABORTED`.

### 3.2 Идемпотентность

> **Уточнено 2026-09-28 (024, `T2411`; текст ниже 2026-01-28 сохранён как исторический).** Идентичность
> платежа — обязательный подписанный `tx_id` с fingerprint'ом запроса; заголовок `Idempotency-Key` канон
> объявляет `deprecated` — принимается и **игнорируется**. Тот же `tx_id` с другими параметрами → `409`;
> ветки «уже в процессе» нет: с миграции `030` строка платежа бывает только `COMMITTED`/`ABORTED`.
> Внутренний путь симулятора (`create_payment_internal`) строит `tx_id` из переданного ключа.
> `validate_idempotency_key` удалён как мёртвый код (024 `T2411`).

`Idempotency-Key` (историческая формулировка):
- поддержан и защищён fingerprint’ом запроса.
- если тот же ключ использован с другими параметрами → `ConflictException`.
- если тот же ключ уже «в процессе» → `ConflictException`.

Рекомендация для симулятора:
- генерировать `Idempotency-Key` детерминированно из:
  - `run_id`, `tick_index`, `from_pid`, `to_pid`, `equivalent`, `amount`, `action_seq`
- ключ должен быть:
  - достаточно коротким и безопасным по формату (формат `tx_id` проверяет `validate_tx_id`, `app/utils/validation.py`)
  - уникальным в пределах sender+equivalent

Пример (концептуально):
- `Idempotency-Key = "sim:" + sha256(<material>).hexdigest()[:32]`

### 3.3 Лимит параллельности
Чтобы не перегружать ядро:
- на run держать `max_in_flight` (см. `runner-algorithm.md` guardrails)
- дополнительно учитывать lock в API: платежи для одного sender+equivalent сериализуются через redis lock.

### 3.4 Владение транзакцией и retry

- Savepoint не является границей retry для конфликта внешнего `SERIALIZABLE` snapshot. В real mode
  такой конфликт пробрасывается владельцу tick: вся внешняя транзакция откатывается, tick получает
  `REAL_MODE_TICK_FAILED`, а тот же batch автоматически не переигрывается. Следующий heartbeat
  планирует новый tick.
- Mixed-version payment/clearing workers не поддерживаются. При upgrade и rollback оператор
  останавливает API payment writers, clearing workers, real ticks, Admin abort и recovery,
  дожидается завершения/отката DB-транзакций и освобождения advisory locks, разворачивает одну версию
  на всех owner surfaces и только затем возобновляет работу. С 2026-09-25 (программа 019, стадия 4)
  recovery удалён, а переход на миграцию `030` требует ещё и осушения старой версией
  (`docs/ru/05-deployment.md`).

---

## 4) Маппинг ошибок payment → события симулятора

UI не читает внутренние состояния платежей; в симуляторе MVP ошибки отражаются через `run_status` (`state="error"`) и/или best-effort доменные события.

Текущая реализация:
- ошибки/отказы отдельных платежей эмитятся как `tx.failed` (с `error.code`/`error.message`)
- фатальные ошибки прогона по-прежнему отражаются через `run_status.state="error"` + `last_error`

### 4.1 Что считаем «ожидаемой бизнес-ошибкой» (PAYMENT_REJECTED)
Сюда относятся ситуации вида:
- `RoutingException` (нет маршрута / insufficient capacity)
- `BadRequestException` для параметров, которые runner сформировал неверно (это уже баг сценария/runner)

Рекомендация MVP:
- не переводить весь run в `error` на каждую бизнес-ошибку;
- учитывать в метриках и периодически отражать в `run_status` (например счётчик отказов).

`last_error.code` для UI (из `ws-protocol.md`):
- `PAYMENT_REJECTED`

### 4.2 Таймауты (PAYMENT_TIMEOUT)
- `TimeoutException` → `last_error.code=PAYMENT_TIMEOUT`.

Политика:
- порог: если за окно времени доля таймаутов выше X%, переводить run в `error`.

### 4.3 Временный конфликт БД (CONFLICT)

- `40001`/`40P01` маппятся в существующий `ConflictException`-контракт `409/E008` с
  `details.retryable=true`; driver text и SQLSTATE не публикуются.
- После `SERIALIZABLE` advisory wait PostgreSQL может вернуть `23505` вместо `40001`. Ретраится только
  точный Debt business-key conflict: операция `commit`, `INSERT INTO debts`, constraint
  `uq_debts_debtor_creditor_equivalent`. Любой другой `23505` остаётся неретраимым.
- Interact action отвечает `CONFLICT`, не `PAYMENT_REJECTED`.
- В real tick конфликт пробрасывается до владельца внешней транзакции: весь tick откатывается;
  продолжать clearing/trust drift на отравленной session запрещено. Тот же batch не переигрывается;
  следующий heartbeat планирует новый tick.

### 4.4 Внутренние/неожиданные ошибки (INTERNAL_ERROR)
- Неретраимые `DBAPIError` и прочие непредвиденные ошибки → `last_error.code=INTERNAL_ERROR`.

---

## 5) Что эмитим в SSE (симулятор), когда платёж выполнен/не выполнен

Важно:
- `PaymentService` ничего не публикует наружу (`payment.received` и его шина удалены 2026-10-04, программа 028, F-028-46).
- Контракт симулятора для UI — это `SimulatorEvent` union (`tx.updated`, `clearing.done`, `run_status`).

MVP правило:
- симулятор должен преобразовать результаты действий (success/fail) в **визуальные события**:
  - `tx.updated` для подсветки рёбер/узлов
  - и обновления метрик

Рекомендация для `tx.updated`:
- при успехе:
  - `edges: [{ from: <sender_pid>, to: <receiver_pid>, style: { viz_width_key: "highlight", viz_alpha_key: "hi" } }]`
  - `ttl_ms`: 800..1500
- при отказе:
  - либо слабая подсветка (muted), либо только счётчик ошибок в HUD (через metrics/run_status)

---

## 6) Clearing в симуляторе

Если runner включает clearing (опционально на раннем MVP):
- ~~инициировать `POST /api/v1/clearing/auto?equivalent=...` по политике~~ — исторический дизайн MVP. С программы 023 тик и Interact-действие `clearing-real` вызывают общий раннер `run_clearing_pass` **в периметре прогона** (`app/core/simulator/tick.py`, `app/api/v1/simulator_actions.py`); `POST /clearing/auto` на сервере с прогонами отказывает (044 `T4406`, 2026-10-19).

Визуализация:
- по результату:
  - эмитить `clearing.done` с `cycle_edges` (список затронутых рёбер `{from,to}` для FX) и `cleared_amount`.

`cleared_amount` берётся только из результата `execute_clearing_with_amount()`, полученного после
блокировки строк; предварительный minimum из candidate edges используется лишь для диагностики.
Тот же actual amount используется в aggregate, per-edge trust-growth и SSE.

Если caller отменён после того, как commit уже стал durable, сервис поднимает
`ClearingCommittedAfterCancellation` (подкласс `CancelledError`) с `tx_id` и actual amount. Real и
Interact publishers сначала учитывают этот durable result и выпускают partial `clearing.done`, затем
повторно распространяют cancellation. Обычная отмена до подтверждённого commit не выдаётся за успех.

Guardrails:
- учитывать, что `ClearingService` пропускает циклы, затрагивающие пары участников из активных
  payment prepare locks;
- не обходить общий equivalent-owner interlock прямой денежной мутацией или чтением старого
  snapshot: только service-owned попытка на pinned connection завершает денежный UoW перед exact
  unlock либо инвалидирует connection при неопределённом состоянии lock.

---

## 7) Definition of Done для B2

Документ B2 считается закрытым, если:
- перечислены конкретные payments/clearing endpoints и их свойства (idempotency/locks/timeouts);
- зафиксирован рекомендуемый способ вызова из runner (MVP вариант) и риски;
- описан маппинг классов ошибок → `last_error.code` из `ws-protocol.md`;
- описано, как платежные исходы преобразуются в `SimulatorEvent` (хотя бы на уровне `tx.updated`).
