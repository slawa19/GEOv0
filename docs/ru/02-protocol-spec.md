# GEO Protocol: Полная спецификация v0.1

**Версия:** 0.1  
**Дата:** Ноябрь 2025  
**Статус:** Поддерживаемая спецификация доменных правил; проектные разделы явно отделены ниже.

> **Граница реализации Hub.** REST-контракт задаёт [api/openapi.yaml](../../api/openapi.yaml). Текущий однохабовый платёж — одна транзакция PostgreSQL с терминальным результатом `COMMITTED`/`ABORTED`, а не сетевой 2PC (§6.8). Общий envelope сообщений (§4), сетевые фазы и их псевдокод (§6.4–6.7), межхабовое взаимодействие (§8), сетевое восстановление (§9.3–9.5), разрешение споров (§10) и future extensions в приложениях описывают проектные/зарезервированные сценарии, если рядом прямо не указана реализация Hub. Они не объявляют доступные REST endpoints, клиентский cancel/prepare/commit или гарантированную доставку уведомлений. Публичного `/ws` нет (§7.4.1); SSE симулятора — отдельный контракт OpenAPI. Все разделы и нормативные правила сохранены, но проектные примеры нельзя использовать как запросы к текущему Hub.

---

## Содержание

1. [Назначение и область применения](#1-назначение-и-область-применения)
2. [Криптографические примитивы](#2-криптографические-примитивы)
3. [Модель данных](#3-модель-данных)
4. [Протокол сообщений](#4-протокол-сообщений)
5. [Операции с линиями доверия](#5-операции-с-линиями-доверия)
6. [Платежи](#6-платежи)
7. [Клиринг](#7-клиринг)
8. [Межхабовое взаимодействие](#8-межхабовое-взаимодействие)
9. [Обработка ошибок и восстановление](#9-обработка-ошибок-и-восстановление)
10. [Разрешение споров](#10-разрешение-споров)
11. [Верификация целостности системы](#11-верификация-целостности-системы)

---

## 1. Назначение и область применения

### 1.1. Цели протокола

GEO v0.1 — это протокол для:

- **P2P-экономики взаимного кредита** между участниками и сообществами
- **Без единой валюты** — только обязательства в произвольных эквивалентах
- **Без межхабового глобального леджера** — текущий Hub хранит состояние и журнал операций в PostgreSQL
- **С автоматическим клирингом** замкнутых циклов долгов

### 1.2. Принципы проектирования

| Принцип | Реализация |
|---------|------------|
| **Простота** | Маршрутизация и атомарная транзакция БД в текущем Hub; сетевой 2PC зарезервирован |
| **Локальность** | Консенсус только между затронутыми участниками |
| **Расширяемость** | Протокол отделён от транспорта |
| **Безопасность** | Криптографические подписи на всех операциях |

### 1.3. Ограничения версии 0.1

- Hub выступает координатором транзакций
- Пределы маршрутизации определяются настройками Hub и подписанными constraints клиента; 6 звеньев — fallback `ROUTING_MAX_HOPS`, а не неизменяемый wire-предел
- Клиринг циклов: ~~3–6 узлов~~ — **длина цикла не ограничена** с 2026-09-28 (программа 023, срез (d)):
  исполнение идёт по плану потока на снимке (§7.2); 3–6 было ограничением способа поиска версии 0.1,
  а не правилом консента или нейтральности
- Multi-path управляется feature flags; 3 маршрута — fallback `ROUTING_MAX_PATHS`, ограничиваемый сервером

---

## 2. Криптографические примитивы

### 2.1. Схема подписи

**Алгоритм:** Ed25519 (Edwards-curve Digital Signature Algorithm)

| Параметр | Значение |
|----------|----------|
| Кривая | Curve25519 |
| Размер приватного ключа | 32 байта |
| Размер публичного ключа | 32 байта |
| Размер подписи | 64 байта |

### 2.2. Хеширование

**Алгоритм:** SHA-256

Используется для:
- Генерации PID из публичного ключа
- Вычисления `tx_id` (для hash-варианта, если он используется; см. [Приложение E](02-protocol-spec.md#e-tx_id-normative))
- Верификации целостности данных

### 2.3. Идентификатор участника (PID)

```
PID = base58(sha256(public_key))
```

- Входные данные: 32 байта публичного ключа Ed25519
- Хеширование: SHA-256 → 32 байта
- Кодирование: Base58 → строка ~44 символа

**Пример:**
```
public_key: 0x3b6a27bcceb6a42d62a3a8d02a6f0d73653215771de243a63ac048a18b59da29
PID: "5HueCGU8rMjxEXxiPuD5BDku4MkFqeZyd4dZ1jvhTVqvbTLvyTJ"
```

### 2.4. Формат подписи

```json
{
  "signer": "PID",
  "signature": "base64(ed25519_sign(message))",
  "timestamp": "ISO8601"
}
```

**Подписываемое сообщение:** канонический JSON payload без поля `signatures`.

Алгоритм канонизации JSON (normative) описан в Приложении A (см. [Приложение A](02-protocol-spec.md#a-канонический-json-normative)).

---

## 3. Модель данных

### 3.1. Participant (Участник)

```json
{
  "pid": "string (base58)",
  "public_key": "bytes (32)",
  "display_name": "string",
  "profile": {
    "type": "person | organization | hub",
    "description": "string",
    "contacts": {}
  },
  "status": "active | suspended | left | deleted",
  "verification_level": "integer (0-3)",
  "created_at": "ISO8601",
  "updated_at": "ISO8601"
}
```

**Статусы:**

| Статус | Описание |
|--------|----------|
| `active` | Активный участник |
| `suspended` | Временно заморожен: не участвует в платежах никак — ни плательщиком, ни получателем, ни промежуточным хопом; клиринг пропускает его циклы, к нему и от него не создаются линии (с 2026-10-04: 028 `F-028-28`, решение владельца В-1). Заморозка — строка участника `FOR UPDATE`; каждый денежный писатель первым берёт `FOR SHARE` строки своих участников и решает по прочитанному под ней статусу (§7.6.1). Отказ платежа и создания линии — `409`, `details.reason = "participant_suspended"`; эффект инжекта пропускается с той же причиной. Так же отказываются `left` и `deleted` |
| `left` | Вышел из сообщества |
| `deleted` | Удалён |

### 3.2. Equivalent (Эквивалент)

```json
{
  "code": "string (unique)",
  "precision": "integer (0-8)",
  "description": "string",
  "metadata": {
    "type": "fiat | time | commodity | custom",
    "iso_code": "string (optional)"
  },
  "created_at": "ISO8601"
}
```

**Правила:**
- `code` — уникальный, 1–16 символов, A-Z0-9_
- `precision` — количество знаков после запятой (0–8)
- `metadata.type` — одно из `fiat | time | commodity | custom`
- `metadata.iso_code` — опционально; допускается только при `metadata.type == fiat` и должен быть в формате `^[A-Z]{3}$` (например, `UAH`)

### 3.3. TrustLine (Линия доверия)

```json
{
  "id": "uuid",
  "from": "PID",
  "to": "PID",
  "equivalent": "string (code)",
  "limit": "decimal",
  "policy": {
    "auto_clearing": true,
    "can_be_intermediate": true,
    "daily_limit": "decimal | null",
    "blocked_participants": ["PID"]
  },
  "status": "active | closed",
  "created_at": "ISO8601",
  "updated_at": "ISO8601"
}
```

**Инвариант (с 2026-09-29: программа 026, `T2601`, решение владельца В3):** операция не может увеличить долг выше лимита.
```
∀ операция, ∀ (from, to, equivalent):
  debt_after[to→from] > debt_before[to→from]  ⇒  debt_after[to→from] ≤ limit
```
- `limit` — сохранённый лимит линии `active`; у `closed` или отсутствующей линии — 0. Статуса `frozen` у линии нет с 2026-10-04 (028 `F-028-29`, решение владельца В-2, миграция 035: прежние `frozen` стали `active`); заморозка — только у участника (§2).
- Проверяется по каждому **направленному** долгу, а не по модулю сальдо пары: погасить долг в одну сторону и создать долг в обратную — рост обратного долга.
- Долг выше лимита (лимит снижен под существующим долгом) — допустимое состояние: его можно погашать (встречным платежом и клирингом), но нельзя увеличить. Снижение лимита ниже долга разрешено с 2026-09-29 (026 `T2602`, §5.2).
- `available = limit − used` — неиспользованное доверие, **знаковая** десятичная строка; при долге выше сниженного лимита она отрицательна (превышение долга над доверием, а не сумма к оплате) и не равна ёмкости платежа пары (§6.3.1).
- Проверка роста — на пути записи: в платеже (по снимку пар до операции) и при завершении каждой операции книги долгов (по журналу). Периодическая проверка состояния рост не видит (§11.2.2).

**Политики:**

| Поле | Описание | По умолчанию |
|------|----------|--------------|
| `auto_clearing` | Автоматическое согласие на клиринг | `true` |
| `can_be_intermediate` | Разрешить использование как посредника | `true` |
| `daily_limit` | Лимит оборота в сутки (**в MVP не enforced; informational only**) | `null` (без лимита) |
| `blocked_participants` | Запрет маршрутов через указанных | `[]` |

### 3.4. Debt (Долг)

```json
{
  "id": "uuid",
  "debtor": "PID",
  "creditor": "PID",
  "equivalent": "string (code)",
  "amount": "decimal (> 0)",
  "created_at": "ISO8601",
  "updated_at": "ISO8601"
}
```

**Правила:**
- Для каждой тройки `(debtor, creditor, equivalent)` — одна запись
- `amount` всегда > 0 (нулевые записи удаляются)
- Обновляется атомарно в рамках транзакций

### 3.5. Transaction (Транзакция)

```json
{
  "tx_id": "string (uuid | hash)",
  "type": "TRUST_LINE_CREATE | TRUST_LINE_UPDATE | TRUST_LINE_CLOSE | PAYMENT | CLEARING",
  "initiator": "PID",
  "payload": { /* type-specific */ },
  "signatures": [
    {
      "signer": "PID",
      "signature": "base64",
      "timestamp": "ISO8601"
    }
  ],
  "state": "string",
  "created_at": "ISO8601",
  "updated_at": "ISO8601"
}
```

**Нормативные правила `tx_id`:** см. Приложение E (генерация, idempotency, конфликт payload) в [Приложение E](02-protocol-spec.md#e-tx_id-normative).

### 3.5.1. Примечание о реализации (Hub v0.1 в этом репозитории)

Важно: в текущей реализации Hub (MVP v0.1) полевая модель «операция протокола» и внутренняя модель БД разведены:

- Таблица `transactions` используется как **внутренний журнал** прежде всего для `PAYMENT` и `CLEARING`.
- Операции управления trustline (`TRUST_LINE_CREATE/UPDATE/CLOSE`) в текущем MVP **не создают запись** в `transactions`; вместо этого фиксируются в audit-log (операторский след и контроль целостности).
- В реализации могут присутствовать **дополнительные internal-only типы** транзакций (например, `COMPENSATION`, `COMMODITY_REDEMPTION`), которые не являются частью wire-протокола.
- Если в будущем потребуется унификация аудита через `Transaction` для этих операций, целевой поток должен быть **single-phase**: `NEW → COMMITTED/ABORTED` (без 2PC), чтобы не усложнять там, где не нужны prepare-locks и recovery для мульти-ребёрных эффектов.

---

## 4. Протокол сообщений

### 4.1. Базовый формат сообщения

```json
{
  "msg_id": "uuid",
  "msg_type": "string",
  "tx_id": "string | null",
  "from": "PID",
  "to": "PID | null",
  "payload": { /* type-specific */ },
  "signature": "base64(ed25519_sign(canonical_json))"
}
```

### 4.2. Типы сообщений

#### 4.2.1. Управление TrustLines

| Тип | Описание |
|-----|----------|
| `TRUST_LINE_CREATE` | Создание линии доверия |
| `TRUST_LINE_UPDATE` | Изменение лимита/политики |
| `TRUST_LINE_CLOSE` | Закрытие линии |

#### 4.2.2. Платежи

| Тип | Описание |
|-----|----------|
| `PAYMENT_REQUEST` | Запрос платежа (клиент → hub) |
| `PAYMENT_PREPARE` | Подготовка (hub → участники) |
| `PAYMENT_PREPARE_ACK` | Ответ на подготовку |
| `PAYMENT_COMMIT` | Фиксация |
| `PAYMENT_ABORT` | Отмена |

#### 4.2.3. Клиринг

| Тип | Описание |
|-----|----------|
| `CLEARING_PROPOSE` | Предложение клиринга |
| `CLEARING_ACCEPT` | Согласие участника |
| `CLEARING_REJECT` | Отказ участника |
| `CLEARING_COMMIT` | Фиксация клиринга |
| `CLEARING_ABORT` | Отмена клиринга |

#### 4.2.4. Служебные

| Тип | Описание |
|-----|----------|
| `PING` | Проверка связи |
| `PONG` | Ответ на PING |
| `ERROR` | Сообщение об ошибке |

### 4.3. Транспорт

Протокол независим от транспорта. Рекомендуемые варианты:

| Транспорт | Использование |
|-----------|---------------|
| **HTTPS + JSON** | REST API для клиентов |
| **WebSocket + JSON** | Возможный транспорт будущих уведомлений участника (§7.4.1); в Hub v0.1 не реализован |
| **gRPC + Protobuf** | Межхабовое взаимодействие |

---

## 5. Операции с линиями доверия

### 5.1. TRUST_LINE_CREATE

**Payload (доменное представление; не подписываемое REST-тело):**
```json
{
  "from": "PID_A",
  "to": "PID_B",
  "equivalent": "UAH",
  "limit": "1000.00",
  "policy": {
    "auto_clearing": true,
    "can_be_intermediate": true
  }
}
```

**Требования:**
- Подпись `from` (A) обязательна
- Не существует активной линии `(from, to, equivalent)`
- `limit` ≥ 0

**Алгоритм:**
1. Проверить подпись A
2. Проверить уникальность линии
3. Валидировать policy
4. Создать запись TrustLine
5. (Hub v0.1) Зафиксировать обязательную запись в `IntegrityAuditLog` в той же транзакции; отказ записи аудита откатывает изменение линии. `tx_id` может быть `null`. Это запись операции, а не полная проверка эквивалента: `verification_passed = null`, checksums пусты, `invariants_checked = {}`.

Для `POST /trustlines` отправитель определяется Bearer-аутентификацией. Подписывается canonical JSON из `to`, `equivalent`, исходной строки `limit` и ненулевого переданного `policy`; поле `from` из доменного представления выше и поле `signature` в подпись не входят. В HTTP-тело добавляется Base64 `signature`. Проверка шага суммы выполняется после разрешения эквивалента, без округления.

### 5.2. TRUST_LINE_UPDATE

**Payload (подписываемый, с 2026-10-06, 030 S5 / F-030-13):**
```json
{
  "operation": "TRUST_LINE_UPDATE",
  "id": "uuid",
  "limit": "1500.00",
  "policy": { "auto_clearing": true },
  "expected": {
    "limit": "1000.00",
    "policy": { "auto_clearing": true },
    "status": "active",
    "close_requested_at": null
  },
  "issued_at": "2026-10-06T10:00:00.000000Z"
}
```

На проводе (`PATCH /trustlines/{id}`) `id` идёт в пути, остальное — в теле вместе с `signature`; подписываются канонические байты (Приложение A) всего payload без `signature`. `limit` и `policy` подписываются **ровно в той записи, в какой отправлены**; `expected` — четыре поля линии, как их отдал `GET /trustlines/{id}` (все четыре обязательны; `policy` и `close_requested_at` могут быть `null`, но не отсутствовать); `issued_at` — момент подписи, RFC 3339 с UTC-смещением, подписывается дословно.

**Требования:**
- Подпись владельца (`from`) обязательна; `operation` совпадает с маршрутом (иначе `400` `E005` `operation_mismatch`); тело без `operation`, `expected`, `issued_at` отказывается `400` `E005` `signed_payload_incomplete` — режима совместимости с прежней подписью над `{"id"}` нет.
- **Свежесть.** `issued_at` не старше 300 с и не более чем на 30 с впереди часов сервера (UTC); иначе `400` `E005` `signature_expired` / `signature_issued_in_the_future`. Константы `SIGNATURE_MAX_AGE_SECONDS`, `SIGNATURE_MAX_CLOCK_AHEAD_SECONDS` (`app/core/trustlines/service.py`).
- **Ожидаемое состояние.** Операция применяется, только если строка линии под `FOR UPDATE` равна `expected`: лимит — численно, policy — структурно, `status` и `close_requested_at` — точно. Иначе `409` `E008` с `details.reason = TRUSTLINE_STATE_CHANGED`, `details.trustline_id` и `details.current = {limit, policy, status, close_requested_at}` — текущее состояние (лимит — как хранится, сравнивать численно). Так подпись, выданная до изменения линии, после него не применяется; подпись UPDATE непригодна для CLOSE и наоборот.
- **Потерянный ответ.** Клиент повторяет то же тело; `409 TRUSTLINE_STATE_CHANGED`, у которого `current` равен намеченному состоянию (с учётом слияния policy сервером — верхнеуровневое объединение), означает, что намерение в силе: исполнен его запрос либо равный ему. При другом `current` — конфликт, старое намерение автоматически не переподписывается.
- **Принятый остаток** (решение `T3000`, 2026-10-05): внутри окна последовательность A→B→A допускает повторное предъявление первой подписи A→B; пустой UPDATE (без `limit` и `policy`) не однократен. Хранимого результата, идентификатора запроса и новой таблицы нет.
- Линия существует и `status = active`
- (Hub v0.1) `limit` ≥ 0
- Новый лимит **может быть ниже текущего долга** (с 2026-09-29, 026 `T2602`, решение владельца; как `setOutgoing` в GEO). Это изменение доверия, а не долга: долг не списывается и не переносится, `available` становится отрицательным, дальнейший рост долга по этой линии отклоняется правилом §3.3, погашение остаётся возможным. ~~Отказ «Cannot reduce trustline limit below used amount»~~ — до 2026-09-29.
- Строка линии блокируется (`FOR UPDATE`) до решения; ошибка сериализации (`40001`/`40P01`) не повторяется — операция откатывается целиком.
- Пока закрытие запрошено (§5.3, `close_requested_at` задан), лимит остаётся 0: положительный лимит — конфликт `409` (`TRUSTLINE_CLOSE_REQUESTED`), запрос не отменяется; изменение одной политики допустимо (2026-10-02, 026 `T2603.1`).

**Алгоритм:**
1. Заблокировать строку линии `FOR UPDATE`; проверить полноту подписанного payload, `operation`, окно `issued_at`, подпись владельца, равенство строки `expected` (в этом порядке, до любой записи)
2. Обновить запись TrustLine
3. (Hub v0.1) Зафиксировать обязательную запись в `IntegrityAuditLog` в той же транзакции; отказ записи аудита откатывает изменение линии. `tx_id` может быть `null`. Полная проверка эквивалента здесь не запускается.

### 5.3. TRUST_LINE_CLOSE

**Payload (подписываемый, с 2026-10-06, 030 S5 / F-030-13):**
```json
{
  "operation": "TRUST_LINE_CLOSE",
  "id": "uuid",
  "expected": {
    "limit": "1000.00",
    "policy": { "auto_clearing": true },
    "status": "active",
    "close_requested_at": null
  },
  "issued_at": "2026-10-06T10:00:00.000000Z"
}
```

На проводе — `DELETE /trustlines/{id}`, `id` в пути; `expected`, `issued_at`, окно свежести, сравнение с заблокированной строкой и ответ `409 TRUSTLINE_STATE_CHANGED` с `details.current` — как в §5.2. Подпись UPDATE (в том числе пустого) здесь не проходит: `operation` входит в подписанные байты.

**Требования:**
- Подпись владельца обязательна; `operation = TRUST_LINE_CLOSE`; тело без `operation`, `expected`, `issued_at` отказывается (`400` `E005` `signed_payload_incomplete`)
- Повтор запроса при уже ожидающем закрытии ничего не меняет, **если подписан над ожидающим состоянием** (лимит 0, `close_requested_at` задан); повтор, подписанный над состоянием до запроса, — `409 TRUSTLINE_STATE_CHANGED`. Клиент после потерянного ответа трактует `409` с `current.close_requested_at ≠ null` или `current.status = closed` как исполненное намерение. Уже закрытая линия — `409` `TRUSTLINE_CLOSED`, тоже с `details.current`.
- Линия существует и не `closed`

**Закрытие — это доверие, уходящее в 0, а не требование нулевого долга** (решение владельца В1/В2 2026-09-29, 026 `T2603.1`, 2026-10-02; как в GEO: закрытие = исходящее доверие 0, линия архивируется при нулевом балансе). До 2026-10-02 закрытие требовало нулевого долга в обе стороны и отказывало «Cannot close trustline with non-zero debt».

**Алгоритм:**
1. Строка линии блокируется `FOR UPDATE` до решения; проверить полноту payload, `operation`, окно `issued_at`, подпись владельца и равенство строки `expected` (§5.2).
2. Установить `limit = 0` и `close_requested_at` (в той же строке; `CHECK`: запрос ⇒ лимит 0). Повторный запрос при уже заданном — без изменений и без новой записи аудита.
3. Считается только **поддерживаемый** долг `debt[to→from]`. Долг `debt[from→to]` принадлежит встречной линии и закрытию не мешает.
4. Поддерживаемый долг 0 — `status = closed` сразу, запись `TRUST_LINE_CLOSE` (`completed_by = request`). Иначе линия остаётся `active` (лимит 0 и `close_requested_at` — пара «ожидает»), запись `TRUST_LINE_CLOSE_REQUEST`; долг гасится встречным платежом и клирингом, расти не может (лимит 0, §3.3).
5. **Завершение.** Денежная операция (платёж или клиринг), после которой поддерживаемый долг ровно 0, в своей же транзакции переводит линию в `closed` с записью `TRUST_LINE_CLOSE` (`completed_by` = вид операции, `tx_id` операции): одно место — завершение `Book.operation`, по конечному состоянию операции (временный ноль внутри нескольких потоков не закрывает). Откат операции откатывает и закрытие. Линия с лимитом 0 без запроса не закрывается никогда.
6. Ответ — фактическое состояние линии (`closed` или живая с запросом). Новая линия той же тройки создаётся только после `closed` (живая с запросом её блокирует); отдельной отмены запроса нет.

---

## 6. Платежи

### 6.1. Обзор процесса

```
                    ┌──────────────────┐
                    │ PAYMENT_REQUEST  │
                    └────────┬─────────┘
                             ▼
                    ┌──────────────────┐
                    │    Routing       │
                    │  (find paths)    │
                    └────────┬─────────┘
                             ▼
              ┌──────────────────────────────┐
              │        PREPARE Phase         │
              │  (reserve on all edges)      │
              └──────────────┬───────────────┘
                             │
              ┌──────────────┴───────────────┐
              ▼                              ▼
       ┌────────────┐                 ┌────────────┐
       │ All OK     │                 │ Any FAIL   │
       └─────┬──────┘                 └─────┬──────┘
             ▼                              ▼
      ┌────────────┐                 ┌────────────┐
      │   COMMIT   │                 │   ABORT    │
      │ (apply)    │                 │ (release)  │
      └────────────┘                 └────────────┘
```

### 6.2. PAYMENT_REQUEST

**Сообщение клиента к Hub'у:**

```json
{
  "msg_type": "PAYMENT_REQUEST",
  "from": "PID_A",
  "payload": {
    "tx_id": "client-generated-unique-id",
    "to": "PID_B",
    "equivalent": "UAH",
    "amount": "100.00",
    "description": "Оплата за услуги",
    "constraints": {
      "max_hops": 4,
      "max_paths": 3,
      "timeout_ms": 5000,
      "avoid": ["PID_X"]
    }
  },
  "signature": "..."
}
```

> **`tx_id`** — обязательный идентификатор транзакции, генерируемый инициатором. Используется для идемпотентности и дедупликации (см. Приложение E). Включается в подписываемый canonical JSON payload. Формат: строка 1–64, `[A-Za-z0-9._:-]`. Значение `amount` передаётся как строка (decimal-string без экспонент).

**Constraints:**

| Поле | Описание | По умолчанию |
|------|----------|--------------|
| `max_hops` | Максимальная длина пути (верхняя граница) | 6 (из `routing.max_path_length`) |
| `max_paths` | Максимум путей/маршрутов в платеже | 3 (из `routing.max_paths_per_payment`) |
| `timeout_ms` | Таймаут транзакции | 5000 |
| `avoid` | Исключить участников | [] |

Примечание: Hub может ограничивать `max_hops/max_paths/timeout_ms` сверху своими настройками, даже если клиент запросил больше.

### 6.3. Маршрутизация

#### 6.3.1. Расчёт доступного кредита

Для ориентированного ребра `(A→B, E)`:

```
available_credit(A→B, E) = limit(A→B, E) - debt[B→A, E]
```

Где:
- `limit(A→B, E)` — лимит TrustLine от A к B в эквиваленте E
- `debt[B→A, E]` — текущий долг B перед A в эквиваленте E

**Ёмкость и политика хопа платежа (решение владельца 2026-09-29, программа 024, `T2415.2`; в тот же день пересмотрено после §15-ревью — как в оригинальном GEO).** Платёж идёт в обратную сторону линии: A→B опирается на линию B→A. Хоп A→B существует, только пока у пары {A, B} есть хотя бы одна **активная** линия (в любую сторону); тогда

```
capacity(A→B, E) = limit(B→A, E) - debt[A→B, E] + debt[B→A, E]
```

где неактивная или отсутствующая линия B→A даёт `limit = 0`: встречный долг B гасится по линии A→B, под которой он возник. Если активных линий у пары нет (обе заморожены, закрыты или отсутствуют), ёмкость 0 — ни новый долг, ни зачёт, ни прямым платежом, ни транзитом. Формула `limit − debt` выше — частный случай без встречного долга.

**Политика хопа — конъюнкция всех активных линий пары.** `can_be_intermediate = false` (или `max_hop_usage`, равный нулю в точности: `0`, `"0.0"`, `"0e0"` — да, `0.5` — нет; неразбираемое значение запрета не несёт) — заявление **владельца** линии (кредитора): он не посредник на хопах этой пары, входит ли хоп в него или выходит; `blocked_participants` каждой активной линии пары действует на весь маршрут. Выбор другой линии пары не обходит запрет ни одной из сторон. Правило одно (`app/core/payments/capacity.py`) у маршрутизатора (включая `/payments/capacity` и `payment-targets`; `/payments/max-flow` проверяет его на каждом дополняющем пути и может завысить оценку при перераспределении потока), у `GET /balance` и у ядра платежа. Ядро перепроверяет статус и политику линий пары до записи долгов: с 2026-10-03 (027 стадия 2, `T2704`) оно берёт **все незакрытые** (`active`; `frozen` нет с 028 `F-028-29`) линии каждой пары маршрута — после строк всех участников маршрута `FOR SHARE` (028 `F-028-28`, §2) — в обоих направлениях `FOR UPDATE` одним запросом в порядке `trust_lines.id` **до** первого чтения долга пары, решает только по захваченным строкам (линия, созданная после захвата, для платежа не существует; уточнено 2026-10-04) и читает долги после блокировки (`READ COMMITTED`). Изменение линии, закоммиченное **до** этой блокировки (в том числе после построения кешированного графа), учитывается; платёж отклоняется, только если после изменения не проходят ёмкость или запреты (повышение лимита, например, платёж не отклоняет); изменение, начатое **после** блокировки, ждёт завершения платежа. Маршрутизатор и `GET /balance` линий не блокируют. *История:* с 2026-09-29 (решение владельца, `T2415.3`) до 2026-10-03 ядро читало обе активные линии `FOR SHARE` в транзакции `SERIALIZABLE`, а изменение, закоммиченное после снимка платежа, учитывалось через `40001` и повтор на свежем снимке.

*Сверка с GEO* (по данным оркестратора 2026-09-29, исходник в этой правке не перечитывался): в `GEO-network-client` `TrustLine::availableOutgoingAmount = incomingTrust + balance`, `outgoingTrustAmountConsideringReservations` для неактивной линии даёт 0, транзитный узел требует активной линии с предыдущим и следующим соседом.

**Дополнение 2026-10-02 (026 `T2603.1`, решение владельца В2): пара с запрошенным закрытием** (§5.3). Через пару, у живой линии которой задан `close_requested_at`, операция проходит, только если долг пары **строго уменьшается** за всю операцию: `D = debt[A→B] + debt[B→A]`, `D_after < D_before`. Для хопа A→B при `debt[B→A] > 0` маршрутизатор и ядро вычисляют `capacity' = floor_to_step(min(capacity, 2·debt[B→A] − step), step)`, иначе ёмкость равна нулю. Здесь `step` — шаг эквивалента, результат округляется вниз до кратного шага. Например, при долге 1, доступной ёмкости 11 и шаге 0.01 предел равен 1.99. Можно погасить долг или перейти через ноль в меньший встречный долг в пределах разрешённого лимита. Итог всей операции проверяется при завершении `Book.operation` (отказ `PENDING_CLOSE_PAIR_NOT_REDUCED`). Правило действует на любой хоп пары, прямой платёж тоже. Направленные пределы роста (§3.3) и политики обеих линий пары сохраняются; для остальных пар формула выше не меняется. Ядро берёт линии такой пары `FOR UPDATE` до записи долгов: платёж может её закрыть (с 2026-10-03 `FOR UPDATE` берутся линии любой пары, см. выше). `GET /balance` этим дополнением не ограничен: для пары с запрошенным закрытием его ёмкость пары может быть выше проводимой суммы. Точный ответ дают `GET /payments/capacity` и `GET /payments/max-flow` (маршрутизатор применяет `pending_pair_capacity`); отдельное поле ёмкости отменено владельцем 2026-10-02 (026 `T2604`).

**Клиринг — другая операция** и этим правилом не управляется: он гасит существующие долги на живых линиях (`app/core/clearing/service.py`, `_CLEARABLE_TRUSTLINE_STATUSES`), но вхождение через участника не в статусе `active` пропускает (028 `F-028-28`).

#### 6.3.2. Алгоритм поиска путей (k-shortest paths)

```python
def find_k_paths(graph, source, target, k=3, max_hops=6):
    """
    Модифицированный алгоритм Йена для k кратчайших путей
    с учётом capacity шага (§6.3.1) как "веса"
    """
    paths = []
    
    # Первый путь - BFS по максимальному capacity шага (§6.3.1)
    path1 = bfs_max_capacity(graph, source, target, max_hops)
    if path1:
        paths.append(path1)
    
    # Остальные пути - итеративное удаление рёбер
    for i in range(1, k):
        candidates = []
        for j in range(len(paths[i-1]) - 1):
            # Временно удалить ребро
            spur_node = paths[i-1][j]
            # Найти альтернативный путь
            alt_path = bfs_max_capacity(
                graph_without_edge(graph, paths[i-1][j], paths[i-1][j+1]),
                spur_node, target, max_hops - j
            )
            if alt_path:
                candidates.append(paths[i-1][:j] + alt_path)
        
        if candidates:
            # Выбрать путь с максимальной ёмкостью
            paths.append(max(candidates, key=path_capacity))
    
    return paths
```

#### 6.3.3. Расчёт ёмкости пути

```
capacity(path) = min(capacity(u→v, E) for (u→v) in path)
```

где `capacity(u→v, E)` — ёмкость шага платежа из §6.3.1 (навстречу линии `v→u` и с учётом зачёта встречного долга).

#### 6.3.4. Multi-path разбиение

```python
def split_payment(amount, paths):
    """
    Разбить платёж по нескольким маршрутам
    """
    result = []
    remaining = amount
    
    for path in sorted(paths, key=path_capacity, reverse=True):
        cap = path_capacity(path)
        use = min(cap, remaining)
        if use > 0:
            result.append({
                "path": path,
                "amount": use
            })
            remaining -= use
        
        if remaining <= 0:
            break
    
    if remaining > 0:
        raise InsufficientCapacity(f"Cannot route {amount}, missing {remaining}")
    
    return result
```

#### 6.3.5. Режимы multipath и Full multipath mode (экспериментально)

В MVP рекомендуется **ограниченный multipath**: поиск нескольких путей и разбиение суммы по ним, с жёсткими лимитами на «стоимость» поиска.

**Baseline (по умолчанию): limited multipath**
- Используется `k-shortest paths`/BFS‑эвристика + разбиение суммы (см. разделы 6.3.2–6.3.4).
- Количество путей ограничено `routing.max_paths_per_payment` (по умолчанию 3).
- Предсказуемая сложность и объяснимость.

**Опция: Full multipath mode (экспериментальный режим для бенчмарков)**

> **Не реализовано (2026-10-07, программа 033).** Отдельного full-режима маршрутизации в коде нет: ключей `routing.multipath_mode`, `routing.full_multipath_budget_ms`, `routing.full_multipath_max_iterations` не существует. Флаг `FEATURE_FLAGS_FULL_MULTIPATH_ENABLED` лишь включает поле `paths` в ответе `GET /payments/max-flow` (`app/core/payments/router.py`), а `FEATURE_FLAGS_MULTIPATH_ENABLED=false` равносилен `ROUTING_MAX_PATHS=1`. Ниже — проектное намерение, а не описание текущего поведения.

- Выключен по умолчанию, включается через конфигурацию (по сути feature‑flag).
- Цель: перф‑тесты сети и сравнение алгоритмов маршрутизации, не усложняя основной режим.
- Не гарантирует «математически оптимальный» max‑flow в условиях budget/таймаутов.

**Минимальные параметры для поддержки full‑режима:**
- `routing.multipath_mode`: `limited` | `full` (по умолчанию `limited`)
- `routing.max_paths_per_payment`: 1..N (по умолчанию 3) — *нужно уметь менять для перф‑проверок*
- `routing.max_path_length`: 1..N (по умолчанию 6)
- `routing.path_finding_timeout_ms`: таймаут поиска пути (по умолчанию 500); сборку графа ограничивает общий таймаут платежа (027, стадия 1)
- `routing.full_multipath_budget_ms`: дополнительный budget времени/стоимости для `full` (по умолчанию 1000)
- `routing.full_multipath_max_iterations`: ограничение итераций (по умолчанию 100)
- Observability: метрики по времени/стоимости (см. ниже)

**Ограничения, чтобы не усложнять архитектуру:**
1. Full‑режим не меняет протокол и форматы сообщений: на выходе всегда те же `routes`.
2. Full‑режим обязан соблюдать budget/таймауты и в худшем случае корректно возвращать `ABORT (no routes)` или fallback на `limited`.
3. В full‑режиме допускается эвристика (k‑shortest + разбиение) как референсная реализация; max‑flow остаётся опциональным.

Ниже приведён пример возможной реализации «max‑flow‑подобного» подхода (опционально):

```python
def max_flow_routing(
    graph,
    source,
    target,
    required_amount,
    equivalent,
    *,
    budget_ms: int,
    max_iterations: int
):
    """
    Экспериментальный full multipath: max-flow (Edmonds–Karp/Dinic-like)
    с ограничителями budget/итераций. Не обязателен для MVP.
    """
    start = monotonic_ms()
    residual = build_residual_graph(graph, equivalent)

    total_flow = Decimal("0")
    flow_assignment = defaultdict(Decimal)
    iterations = 0

    while total_flow < required_amount:
        if monotonic_ms() - start > budget_ms:
            break
        if iterations >= max_iterations:
            break
        iterations += 1

        path = bfs_find_path(residual, source, target)
        if not path:
            break

        bottleneck = min(
            residual[u][v]["capacity"]
            for u, v in zip(path[:-1], path[1:])
        )
        augment = min(bottleneck, required_amount - total_flow)

        for u, v in zip(path[:-1], path[1:]):
            residual[u][v]["capacity"] -= augment
            residual[v][u]["capacity"] += augment
            flow_assignment[(u, v)] += augment

        total_flow += augment

    if total_flow < required_amount:
        raise InsufficientCapacity(
            f"full multipath could not route: {total_flow} < {required_amount}"
        )

    return decompose_flow_to_paths(flow_assignment, source, target)
```

**Метрики (минимум):**
- `routing_duration_ms` (по режимам `limited/full`)
- `routes_count` и `unique_nodes_in_routes`
- `routing_budget_exhausted_total` (сколько раз упёрлись в budget/таймаут)
- `routing_insufficient_capacity_total`

#### 6.3.6. Атомарность Multi-path платежей

**Проблема:** При multi-path платеже часть путей может успешно пройти PREPARE, а часть — fail. Необходимо гарантировать атомарность: либо все пути успешны, либо ни один.

**Решение: Групповой PREPARE**

```python
class MultiPathPaymentCoordinator:
    """
    Координатор атомарного multi-path платежа.
    
    Гарантирует, что либо все пути коммитятся, либо все абортятся.
    """
    
    async def execute_multipath_payment(
        self,
        tx_id: str,
        routes: list[PaymentRoute],
        timeout: timedelta
    ) -> PaymentResult:
        """
        Атомарное исполнение multi-path платежа.
        """
        # Фаза 1: PREPARE всех путей параллельно
        prepare_tasks = [
            self.prepare_route(tx_id, route, timeout)
            for route in routes
        ]
        prepare_results = await asyncio.gather(
            *prepare_tasks, 
            return_exceptions=True
        )
        
        # Проверить результаты
        all_prepared = all(
            isinstance(r, PrepareSuccess) 
            for r in prepare_results
        )
        
        if all_prepared:
            # Фаза 2a: COMMIT всех путей
            await self.commit_all_routes(tx_id, routes)
            return PaymentResult(status="COMMITTED", routes=routes)
        else:
            # Фаза 2b: ABORT всех путей (включая успешно подготовленные)
            await self.abort_all_routes(tx_id, routes)
            failed_route = next(
                r for r in prepare_results 
                if isinstance(r, Exception)
            )
            return PaymentResult(
                status="ABORTED", 
                reason=str(failed_route)
            )
    
    async def prepare_route(
        self,
        tx_id: str,
        route: PaymentRoute,
        timeout: timedelta
    ) -> PrepareSuccess | Exception:
        """
        PREPARE одного пути с таймаутом.
        """
        try:
            async with asyncio.timeout(timeout.total_seconds()):
                for participant in route.intermediate_participants:
                    result = await self.send_prepare(
                        tx_id, participant, route.effects_for(participant)
                    )
                    if not result.ok:
                        raise PrepareFailure(participant, result.reason)
                return PrepareSuccess(route)
        except asyncio.TimeoutError:
            raise PrepareFailure(route.path, "timeout")
    
    async def abort_all_routes(
        self,
        tx_id: str,
        routes: list[PaymentRoute]
    ) -> None:
        """
        ABORT всех путей (идемпотентно).
        """
        abort_tasks = []
        for route in routes:
            for participant in route.all_participants:
                abort_tasks.append(
                    self.send_abort(tx_id, participant)
                )
        
        # Игнорируем ошибки — ABORT идемпотентен
        await asyncio.gather(*abort_tasks, return_exceptions=True)
```

**Диаграмма состояний multi-path:**

```
                    ┌─────────────────┐
                    │      NEW        │
                    └────────┬────────┘
                             │
                             ▼
              ┌──────────────────────────────┐
              │   PREPARE_ALL_IN_PROGRESS    │
              │  (параллельно все маршруты)  │
              └──────────────┬───────────────┘
                             │
              ┌──────────────┴───────────────┐
              │                              │
              ▼                              ▼
       ┌────────────┐                 ┌────────────┐
       │ All OK     │                 │ Any FAIL   │
       └─────┬──────┘                 └─────┬──────┘
             │                              │
             ▼                              ▼
      ┌────────────┐                 ┌────────────┐
      │ COMMIT_ALL │                 │ ABORT_ALL  │
      │ (все пути) │                 │ (все пути) │
      └─────┬──────┘                 └─────┬──────┘
            │                              │
            ▼                              ▼
      ┌────────────┐                 ┌────────────┐
      │ COMMITTED  │                 │  ABORTED   │
      └────────────┘                 └────────────┘
```

Примечание (реализация Hub v0.1): промежуточные состояния в БД не фиксируются. С 2026-09-25 (программа 019, стадия 4) multi-path платёж, как и single-path, исполняется одной транзакцией: все маршруты связываются и применяются вместе, строка вставляется `COMMITTED` (или `ABORTED` при окончательном отказе) — см. примечание к 6.8. *Историческое:* до этой даты после `prepare_routes(...)` транзакция переводилась в `PREPARED`, затем выполнялся `COMMIT`.

**Инвариант атомарности:**

```
∀ multi-path payment MP:
  (∀ route R ∈ MP: R.state = COMMITTED) 
  XOR 
  (∀ route R ∈ MP: R.state = ABORTED)
```

### 6.4. Транзакция PAYMENT

```json
{
  "tx_id": "uuid",
  "type": "PAYMENT",
  "initiator": "PID_A",
  "payload": {
    "from": "PID_A",
    "to": "PID_B",
    "equivalent": "UAH",
    "total_amount": 100.00,
    "description": "Оплата за услуги",
    "routes": [
      {
        "path": ["PID_A", "PID_X", "PID_B"],
        "amount": 60.00
      },
      {
        "path": ["PID_A", "PID_Y", "PID_Z", "PID_B"],
        "amount": 40.00
      }
    ]
  },
  "signatures": [...],
  "state": "NEW"
}
```

### 6.5. Фаза PREPARE

#### 6.5.1. Сообщение PAYMENT_PREPARE

Hub отправляет каждому участнику маршрута:

```json
{
  "msg_type": "PAYMENT_PREPARE",
  "tx_id": "uuid",
  "from": "HUB_PID",
  "to": "PID_X",
  "payload": {
    "equivalent": "UAH",
    "local_effects": [
      {
        "edge": ["PID_A", "PID_X"],
        "direction": "incoming",
        "delta": 60.00
      },
      {
        "edge": ["PID_X", "PID_B"],
        "direction": "outgoing",
        "delta": 60.00
      }
    ],
    "timeout_at": "ISO8601"
  },
  "signature": "..."
}
```

#### 6.5.2. Проверки участника

```python
def validate_prepare(participant, effects):
    for effect in effects:
        edge = effect["edge"]
        delta = effect["delta"]
        
        if effect["direction"] == "outgoing":
            # Участник становится должен следующему
            next_pid = edge[1]
            trust_line = get_trust_line(next_pid, participant.pid)
            
            if not trust_line or trust_line.status != "active":
                return FAIL("No active trust line")
            
            current_debt = get_debt(participant.pid, next_pid)
            new_debt = current_debt + delta
            
            if new_debt > trust_line.limit:
                return FAIL("Exceeds trust limit")
            
            # Политика хопа (can_be_intermediate, max_hop_usage, blocked_participants) — по правилу
            # §6.3.1: по всем активным линиям пары и только для посредников маршрута, не для платящего.
        
        elif effect["direction"] == "incoming":
            # Участник получает долг от предыдущего
            prev_pid = edge[0]
            trust_line = get_trust_line(participant.pid, prev_pid)
            
            if not trust_line or trust_line.status != "active":
                return FAIL("No active trust line")
    
    return OK()
```

#### 6.5.3. Резервирование

При успешной валидации участник:
1. Создаёт запись `prepare_lock` с `tx_id` и эффектами
2. Уменьшает `available_credit` на величину резерва
3. Отвечает `PAYMENT_PREPARE_ACK (OK)`

```json
{
  "msg_type": "PAYMENT_PREPARE_ACK",
  "tx_id": "uuid",
  "from": "PID_X",
  "payload": {
    "status": "OK"
  },
  "signature": "..."
}
```

### 6.6. Фаза COMMIT

#### 6.6.1. Сообщение PAYMENT_COMMIT

```json
{
  "msg_type": "PAYMENT_COMMIT",
  "tx_id": "uuid",
  "from": "HUB_PID",
  "to": "PID_X",
  "signature": "..."
}
```

#### 6.6.2. Применение изменений

```python
def apply_commit(participant, tx_id):
    lock = get_prepare_lock(tx_id)
    if not lock:
        return  # Идемпотентность
    
    for effect in lock.effects:
        if effect["direction"] == "outgoing":
            # Увеличить долг участника
            update_debt(
                debtor=participant.pid,
                creditor=effect["edge"][1],
                delta=effect["delta"]
            )
        elif effect["direction"] == "incoming":
            # Увеличить долг перед участником
            update_debt(
                debtor=effect["edge"][0],
                creditor=participant.pid,
                delta=effect["delta"]
            )
    
    delete_prepare_lock(tx_id)
```

### 6.7. Фаза ABORT

```json
{
  "msg_type": "PAYMENT_ABORT",
  "tx_id": "uuid",
  "from": "HUB_PID",
  "to": "PID_X",
  "payload": {
    "reason": "Timeout on PID_Y"
  },
  "signature": "..."
}
```

Участник освобождает резерв без изменения долгов.

### 6.8. Стейт-машина PAYMENT

```
        ┌─────┐
        │ NEW │
        └──┬──┘
           │ PREPARE (locks created)
           ▼
      ┌──────────┐
      │ PREPARED │
      └────┬─────┘
           │
    ┌──────┴──────┐
    │             │
    ▼             ▼
┌─────────┐  ┌─────────┐
│COMMITTED│  │ ABORTED │
└─────────┘  └─────────┘
```

Примечание (реализация Hub v0.1, **с 2026-09-25**, программа 019, стадия 4): хаб исполняет REST-платёж (`POST /payments`) **одной транзакцией БД** и **не сохраняет** промежуточных состояний: строка платежа вставляется сразу `COMMITTED` вместе с деньгами (конвертом операции, записями журнала, долгами и строкой аудита) либо `ABORTED` для окончательного отказа; неудача, после которой транзакция откатана, не оставляет строки. `NEW` и `PREPARED` для `PAYMENT` хабом не записываются, и миграция `030` это закрепляет ограничением `type <> 'PAYMENT' OR state IN ('COMMITTED','ABORTED')` (ограда устаревшей записи платежа; клиринг и прочие типы вне её). Диаграмма выше описывает протокольную стейт-машину **сетевого** режима: `PREPARED` и резервирование участников (6.5.3) остаются описанием зарезервированных сценариев — сетевого `PAYMENT_PREPARE_ACK` и межхабового 2PC (9.5, 8.6), — а не того, что хаб хранит для REST-платежа. Публичный статус платежа, как и прежде, — только `COMMITTED`/`ABORTED`.

*Историческое (до 2026-09-25):* в БД фиксировались `NEW → PREPARED → COMMITTED/ABORTED` с резервами `prepare_locks` между коммитами; `ROUTED` и `PREPARE_IN_PROGRESS` не использовались как устойчивые состояния.

### 6.9. Таймауты

> Таблица ниже — проектные ориентиры этапов, а не неизменяемые SLA и не отдельные долговечные PREPARE/COMMIT текущего REST-платежа. Фактический общий deadline и бюджет повторов читаются из `PAYMENT_TOTAL_TIMEOUT_SECONDS` и `COMMIT_RETRY_ATTEMPTS`; маршрутизация также ограничена `ROUTING_PATH_FINDING_TIMEOUT_MS` и подписанными constraints. Конфликтные повторы охватывают всю транзакцию. Неопределённый исход COMMIT не означает ABORT: клиент разрешает исход повтором того же `tx_id` и payload (§9.1, Приложение E).

| Этап | Таймаут | Действие при истечении |
|------|---------|------------------------|
| Routing (поиск пути) | 500 мс | ABORT (no routes); сборка графа — в пределах общего таймаута (027, стадия 1) |
| PREPARE | 3 сек | ABORT (timeout) |
| COMMIT | 5 сек | Retry, затем ABORT |
| Общий | 10 сек | ABORT |

Конкурентные ошибки PostgreSQL `40001`/`40P01` сначала обрабатываются whole-UoW retry. Если
конфликт достигает границы сервиса, публичный ответ — существующий `409/E008` с безопасным
признаком `details.retryable=true`, а не `500/E010`; диагностический текст драйвера не раскрывается.

Timeout и отмена запроса не оставляют устойчивые `NEW`/`PREPARED`: cleanup дренируется до
завершения до закрытия владеющей session. При неоднозначности после COMMIT сначала перечитывается
состояние; `COMMITTED` имеет приоритет и не регрессирует в `ABORTED`.

---

## 7. Клиринг

### 7.1. Обзор

Клиринг — автоматический взаимозачёт долгов в замкнутых циклах.

### 7.2. Поиск циклов

> **Текущее поведение Hub (программа 023, срез (d), 2026-09-28).** Исполнение клиринга — **план потока
> на снимке** эквивалента: максимальное суммарное погашение допустимого долга (`max Σ T_e` при нулевом
> балансе каждого участника и `0 ≤ T_e ≤` долга; допустимы только рёбра с `amount > 0`, линией
> кредитор → должник `active`, консентом `auto_clearing` и в периметре). План раскладывается на
> простые циклы **без ограничения длины**; каждый цикл — отдельное вхождение с объявленной суммой
> `c ≤ min` своих рёбер (§7.6), исполняемое через денежную границу (`SERIALIZABLE`, лок эквивалента,
> стоп/hold, перепроверка строк). Оптимальность обещается только на снимке: при конкурентных изменениях
> устаревший цикл пропускается, хвост плана отбрасывается и строится новый план. Вызывающие — ожидаемый
> `POST /clearing/auto`, периодический раннер (только в развёртывании отдельного хаба,
> `CLEARING_PERIODIC_ENABLED=true`; по умолчанию выключен) и симулятор в периметре рана; параметра глубины
> у исполнения нет. **С 2026-10-19 (044 `T4406`)** в развёртывании, где обнаружено использование симулятора
> (строка `simulator_runs` в базе или `SIMULATOR_DB_ENABLED = false`), `POST /clearing/auto` и диагностика
> `GET /clearing/cycles` отказывают (409 E008, `details.reason` — как у периодического раннера, решение 9
> программы 023): оба маршрута принимают токен любого участника и действуют на весь эквивалент, поэтому на
> сервере с прогонами посетителей открывали бы чужие участники и долги и гасили бы циклы чужого прогона;
> клиринг симулятора идёт только в периметре своего рана. Это обнаружение, а не доказательство: база, из
> которой удалены строки прогонов, не отказывает. Триггерного поиска нет. Описанные ниже триггерный и периодический поиск по длинам и
> SQL-детекторы — **исторический** дизайн версии 0.1; диагностика `GET /clearing/cycles` с 2026-10-08
> (программа 035) отвечает циклами того же плана и `max_depth` не принимает, SQL/DFS-детекторы удалены
> из кода 2026-10-09 (035 A2b; сид с того же дня читает планировщик; административная копия `GET /admin/clearing/cycles` удалена 2026-10-07,
> программа 032 S5). Спецификация —
> `specs/023-clearing-as-flow/spec.md`.

#### 7.2.1. Триггерный поиск (после каждой транзакции)

```python
def find_cycles_triggered(changed_edges, max_length: int):
    """
    Поиск коротких циклов вокруг изменённых рёбер.

    max_length задаётся конфигурацией `clearing.trigger_cycles_max_length`
    (по умолчанию 4). Для перф‑проверок допускается временное изменение
    этого параметра, но требуется жёстко ограничивать «стоимость» поиска
    (лимиты по времени/кол-ву кандидатов).
    """
    cycles = []

    for edge in changed_edges:
        # Поиск циклов длины 3
        cycles += find_triangles(edge)

        # Поиск циклов длины 4
        cycles += find_quadrangles(edge)

    return deduplicate(cycles)
```

#### 7.2.2. Периодический поиск

| Длина цикла | Частота | Алгоритм |
|-------------|---------|----------|
| 3 узла | После каждой TX | SQL JOIN |
| 4 узла | После каждой TX | SQL JOIN |
| 5 узлов | Каждый час | DFS с ограничением |
| 6 узлов | Раз в сутки | DFS с ограничением |

#### 7.2.3. SQL для поиска треугольников

```sql
SELECT DISTINCT 
    d1.debtor as a,
    d1.creditor as b,
    d2.creditor as c,
    LEAST(d1.amount, d2.amount, d3.amount) as clear_amount
FROM debts d1
JOIN debts d2 ON d1.creditor = d2.debtor 
             AND d1.equivalent = d2.equivalent
JOIN debts d3 ON d2.creditor = d3.debtor 
             AND d3.creditor = d1.debtor
             AND d2.equivalent = d3.equivalent
WHERE d1.equivalent = :equivalent
  AND LEAST(d1.amount, d2.amount, d3.amount) > :min_amount
ORDER BY clear_amount DESC
LIMIT 100;
```

### 7.3. Транзакция CLEARING

```json
{
  "tx_id": "uuid",
  "type": "CLEARING",
  "payload": {
    "equivalent": "UAH",
    "cycle": ["PID_A", "PID_B", "PID_C", "PID_A"],
    "amount": 50.00
  },
  "signatures": [...],
  "state": "NEW"
}
```

Инициатора у клиринга нет: цикл закрывает хаб, никто из участников его не запрашивает, а кто участвовал — видно по рёбрам цикла (`transactions.initiator_id = NULL`, миграция 036; решение владельца В-8 от 2026-10-04, программа 028, F-028-45). Инициатор остаётся только у платежа.

### 7.4. Режимы согласия

#### 7.4.1. Авто-согласие (по умолчанию)

Если у всех участников цикла `policy.auto_clearing = true`:
- Клиринг применяется без явного подтверждения
- **Будущее, не реализовано:** уведомление участника о сумме клиринга (списании его долгов) — `CLEARING_NOTICE` — и, так же, о полученном платеже. Механизм доставки не выбран; постоянное соединение не обязательно (решение владельца В-9 от 2026-10-04, программа 028, F-028-46: канал `/api/v1/ws` удалён). Сейчас участник узнаёт результат через REST.

#### 7.4.2. Явное согласие

(Зарезервировано; не реализовано в Hub v0.1.)

Если хотя бы у одного `policy.auto_clearing = false` (будущая версия):
- Отправляется `CLEARING_PROPOSE` всем участникам
- Ожидается `CLEARING_ACCEPT` от всех
- При `CLEARING_REJECT` от кого-либо → `REJECTED`

### 7.5. Сообщения клиринга

#### CLEARING_PROPOSE

(Зарезервировано; не реализовано в Hub v0.1.)

```json
{
  "msg_type": "CLEARING_PROPOSE",
  "tx_id": "uuid",
  "from": "HUB_PID",
  "to": "PID_A",
  "payload": {
    "equivalent": "UAH",
    "cycle": ["PID_A", "PID_B", "PID_C", "PID_A"],
    "amount": 50.00,
    "your_effect": {
      "debt_to_reduce": ["PID_A", "PID_B", 50.00],
      "debt_from_reduce": ["PID_C", "PID_A", 50.00]
    },
    "expires_at": "ISO8601"
  },
  "signature": "..."
}
```

#### CLEARING_ACCEPT

(Зарезервировано; не реализовано в Hub v0.1.)

```json
{
  "msg_type": "CLEARING_ACCEPT",
  "tx_id": "uuid",
  "from": "PID_A",
  "payload": {},
  "signature": "..."
}
```

### 7.6. Применение клиринга

С 2026-09-28 (программа 023) `amount` — **объявленная** сумма вхождения плана, фиксируемая до мутации:
`0 < amount ≤` залоченной сумме каждого ребра цикла; ребро уменьшается ровно на `amount`, строка удаляется
только в нуле (версия намерения `CLEARING` v2 и её сверка). Прежнее правило «`amount` = минимум цикла»
сохраняется для исторических вхождений v1.

```python
def apply_clearing(cycle, amount, equivalent):
    """
    Уменьшить долги по всем рёбрам цикла на amount
    """
    for i in range(len(cycle) - 1):
        debtor = cycle[i]
        creditor = cycle[i + 1]
        
        current_debt = get_debt(debtor, creditor, equivalent)
        new_debt = current_debt - amount
        
        if new_debt <= 0:
            delete_debt(debtor, creditor, equivalent)
        else:
            update_debt(debtor, creditor, equivalent, new_debt)
```

#### 7.6.1. Конкурентная граница платежей и клиринга

Примечание (реализация Hub v0.1; **заменено 2026-10-03**, программа 027, стадия 2, `T2704`). У
REST-платежей **нет долговечных резервов** (таблица `prepare_locks` удалена миграцией `031`) и нет
блокировки на эквивалент: конфликтуют только операции, делящие **линию** пары. Правило — «блокируй то, что
проверяешь; читай после блокировки».

- **Изоляция.** Денежные писатели (платёж, staged-фаза симулятора, инжект, клиринг, спад и рост доверия) —
  `READ COMMITTED`; уровень рабочей транзакции проверяется на границе, другой уровень — отказ (`E010`).
  `REPEATABLE READ` и `SERIALIZABLE` недопустимы: снимок берётся до ожидания блокировки и читает долг,
  уже изменённый её держателем.
- **Участники (с 2026-10-04, 028 `F-028-28`).** Первые блокировки каждого писателя (платёж, staged-фаза — весь
  периметр, клиринг, инжект, создание линии) — `FOR SHARE` строк всех его участников в порядке `participants.id`,
  статус читается тем же оператором; заморозка (админ, событие инжекта) берёт строку `FOR UPDATE`, событие
  инжекта — заранее, вместе с остальными своими участниками. Один порядок: участники → линии → строка
  эквивалента → долги; `40P01` от позднего захвата повторяет владелец транзакции.
- **Линии пар.** Каждый писатель берёт `FOR UPDATE` все незакрытые (`active`) линии каждой пары,
  долг которой он читает или пишет, в обоих направлениях, одним глобальным порядком (`trust_lines.id`) на
  весь набор транзакции, и только после этого читает долги, лимит, политику и запрос закрытия. Staged-фаза,
  не знающая маршрутов заранее, берёт до первого платежа все незакрытые линии между участниками прогона
  (ими ограничены её маршруты); создание линии (публичное, инжект, сидер симулятора) — обе линии пары.
  Событие инжекта долгов не пишет (с 2026-10-06, 030 S3b эффект `inject_debt` удалён). Долг пары существует только при живой линии этой пары, поэтому два писателя одной
  пары всегда встречаются на строке линии. **Решение — только по захваченным строкам** (уточнено 2026-10-04,
  §15-ревью стадии 2): линия, которой нет среди строк, захваченных писателем, для его транзакции не
  существует, даже если её создали после захвата; создание линии само захватывает линии пары и ждёт
  писателя в полёте. Ожидание блокировок staged-фазы, инжекта и клиринга ограничено бюджетом владельца
  (`min(PAYMENT_TOTAL_TIMEOUT_SECONDS, COMMIT_TIMEOUT_SECONDS)`; `55P03` — таймаут владельца, у инжекта —
  переходный отказ, событие остаётся в очереди).
- **Клиринг** берёт линии пар цикла, затем строку эквивалента `FOR SHARE`, затем строки долгов цикла
  `FOR UPDATE` (с проверкой версии); закреплённого соединения и исключительного лока нет.
- **Проверки операции** (дельта платежа, нейтральность клиринга) считаются по строкам самой операции —
  долгам её пар, удерживаемым её блокировками, а не по всем долгам участника.
- **Стоп/hold.** Каждый денежный писатель и создание линии читают строку эквивалента `FOR SHARE` после линий и
  до долгов и держат её до коммита; деактивация, hold, его снятие и удаление эквивалента берут её `FOR UPDATE` (или
  изменяют) и потому ждут писателей в полёте, а писатель после них читает стоп (или отсутствие строки) и
  отказывает. Baseline сверки берёт эту строку `FOR NO KEY UPDATE`, SEED — `FOR SHARE`: SEED либо предшествует
  baseline и входит в него, либо видит baseline и получает отказ.
- **Повторы.** Владелец транзакции повторяет её **целиком** при `40P01` (блокировка, взятая позже и вне
  порядка, например по устаревшему маршруту), `DebtVersionConflict`, `23505` ровно на уникальности строки
  долга и `40001`; повтор из того же savepoint'а повтором не считается.
- **Исход.** Подтверждённая occurrence клиринга (стабильный идентификатор) разрешает повтор; неизвестный
  исход коммита вслепую не повторяется. Отмена после коммита сохраняет фактически закоммиченную сумму
  клиринга.

*Историческое описание (2026-09-25 — 2026-10-03, программа 019, стадия 5, `T1909`; заменено выше).* У
REST-платежей **нет долговечных резервов** (таблица `prepare_locks` удалена миграцией `031`): платёж —
одна транзакция без промежуточных состояний, видимых другим транзакциям. Граница с клирингом:

- **Изоляция и повторы.** Конкурентные денежные операции (платёж, staged-фаза симулятора, инжект,
  клиринг) исполняются в `SERIALIZABLE` (уровень рабочей транзакции проверяется на границе) и при
  конфликте повторяют **всю** транзакцию на свежем снимке в ограниченном бюджете; повтор из того же
  снимка (откат savepoint'а) повтором не считается. Конфликт — `40001`, `40P01` и `23505` ровно на
  уникальности строки долга (две конкурентные вставки одной новой пары).
- **Одна advisory-идентичность эквивалента в двух режимах.** Платёж, staged-фаза и инжект держат её
  **разделяемой** (друг друга не ждут); клиринг — **исключительной**. Staged-операция берёт полный набор
  эквивалентов в одном глобальном порядке до защищаемых записей.
- **Свежий снимок клиринга.** Клиринг берёт исключительный лок на закреплённом соединении **до** своего
  авторитетного снимка (ожидает завершения разделяемых держателей), откатывает транзакцию захвата и
  только затем читает; лок держится через разрешение коммита и все разрешённые повторы.
- **Стоп/hold.** Каждый денежный писатель проверяет стоп/hold через применимую границу блокировки строки
  эквивалента (`FOR SHARE`); клиринг держит `FOR SHARE` до своего денежного коммита. Операции оператора
  (деактивация, hold, удаление эквивалента) изменяют эту строку и потому ждут писателей, уже прочитавших
  её, а писатель, читающий после них, получает конфликт и на повторе — отказ.
- **Строки долга** перечитываются в каждой попытке (`FOR UPDATE` цикла у клиринга).
- **Исход.** Подтверждённая occurrence клиринга (стабильный идентификатор) разрешает повтор; неизвестный
  исход коммита вслепую не повторяется. Отмена после коммита сохраняет фактически закоммиченную сумму
  клиринга.
- **Очистка сессионного лока** требует подтверждённого освобождения; если освобождение не подтверждено,
  соединение инвалидируется и физически закрывается, а не возвращается в pool.
- Advisory-идентичность не меняет направление Debt, TrustLine, flow или audit payload.

Смешанные версии не поддерживаются: развёртывание и откат (`031` и обратно) требуют согласованной
остановки всех денежных писателей (`docs/ru/05-deployment.md`).

### 7.7. Стейт-машина CLEARING

```
     ┌─────┐
     │ NEW │
     └──┬──┘
        │
          ▼
┌───────────┐
│ COMMITTED │
└───────────┘
```

Примечание (реализация Hub v0.1): клиринг выполняется атомарно в одной БД-транзакции.
Состояния `PROPOSED`, `WAITING`, `REJECTED` зарезервированы для расширенного режима с явным согласием,
но в текущем MVP не используются как устойчивые состояния.

---

## 8. Межхабовое взаимодействие

> **Статус раздела (проектный Этап 3 — федерация хабов).** В текущей реализации `Hub v0.1` тип участника `type = "hub"` зарезервирован в модели данных, но сетевой межхабовый протокол, обнаружение хабов и межхабовый клиринг ещё не реализованы и не входят в `api/openapi.yaml`. Запуск разработки требует отдельной программы в [`specs/README.md`](../../specs/README.md) с учётом требований §8.9.

### 8.1. Принцип «Hub как участник»

Каждый Hub в федерации — обычный участник протокола:
- Имеет `PID` и пару ключей Ed25519
- Может открывать TrustLines с другими Hub'ами
- Участвует в платежах и клиринге как обычный узел

### 8.2. Регистрация Hub'а

```json
{
  "pid": "HUB_A_PID",
  "public_key": "...",
  "profile": {
    "type": "hub",
    "name": "Community A Hub",
    "description": "Локальное сообщество A",
    "endpoint": "https://hub-a.example.com",
    "supported_equivalents": ["UAH", "HOUR"]
  },
  "status": "active"
}
```

### 8.3. Межхабовые TrustLines

Hub A открывает линию доверия Hub B:

```json
{
  "from": "HUB_A_PID",
  "to": "HUB_B_PID",
  "equivalent": "UAH",
  "limit": "100000.00",
  "policy": {
    "auto_clearing": true,
    "settlement_schedule": "weekly",
    "max_single_payment": "10000.00"
  }
}
```

**Направление линии (`from → to` = `creditor → debtor`, §3.3 и §6.3.1):** запись `from: "HUB_A_PID", to: "HUB_B_PID", limit: "100000.00"` означает, что **`HubA` доверяет `HubB`** и даёт **`HubB` право платить в сторону `HubA`** (`capacity(HubB → HubA)`). Чтобы платежи проходили в обе стороны, дружественные хабы открывают встречные линии друг другу (`HubA → HubB` и `HubB → HubA`). Для возникновения нового долга в направлении **`HubA → HubB`** (при платеже `A@HubA → B@HubB` и нулевом встречном долге) необходима активная линия **`from: "HUB_B_PID", to: "HUB_A_PID"`** (либо встречный долг `debt[HubB → HubA] > 0` при наличии активной линии у пары `{HubA, HubB}`).

### 8.4. Маршрутизация между сообществами, цепочка доверия и роли сторон

Рядовые участники разных хабов **не открывают** линии доверия напрямую друг другу через границу серверов: каждый хаб хранит только свой локальный граф сообщества и корреспондентские записи соседних хабов (`Participant` с `type = "hub"`). Платёж от участника `A@HubA` к участнику `B@HubB` на сумму `M` идёт эстафетой через сами хабы:

```
A@HubA → ... → HubA → HubB → ... → B@HubB
```

**Три звена доверия (`creditor → debtor`), необходимые для платежа (при нулевых встречных долгах):**
1. **Внутри `HubA`:** `HubA` доверяет `A` напрямую или через местных посредников (`HubA → ... → A`).
2. **Между хабами:** `HubB` доверяет `HubA` (`TrustLine(from=HUB_B_PID, to=HUB_A_PID)`, либо погашается уже существующий встречный долг `debt[HUB_B → HUB_A]`).
3. **Внутри `HubB`:** получатель `B` доверяет своему `HubB` напрямую или через местных посредников (`B → ... → HubB`).

**Кто является плательщиком и получателем и как меняются позиции в каждой книге:**
- **Инициатор:** покупатель `A@HubA` подписывает платёжное поручение в адрес `B@HubB`.
- **В книге `HubA`** (маршрут `PID_A → ... → HUB_A_PID → HUB_B_PID`): плательщик `A` уходит в `−M`, собственный узел `HUB_A_PID` остаётся транзитным с чистой позицией `0` (`+M − M = 0`), а корреспондентский счёт соседа `HUB_B_PID` (`type = "hub"`) получает `+M` (растёт `debt[HUB_A → HUB_B]` или гасится `debt[HUB_B → HUB_A]`). Сумма позиций в БД `HubA` остаётся `0`.
- **На мосту между серверами:** плательщиком перед `HubB` выступает `HubA` — он подписывает межхабовый запрос своим ключом `Ed25519`.
- **В книге `HubB`** (маршрут `HUB_A_PID → HUB_B_PID → ... → PID_B`): корреспондентский счёт `HUB_A_PID` (`type = "hub"`) уходит в `−M` (зеркальная запись того же долга `debt[HUB_A → HUB_B]`), собственный узел `HUB_B_PID` остаётся в `0`, а продавец `B` получает `+M`. Сумма позиций в БД `HubB` остаётся `0`.

**Алгоритм:**
1. `HubA` получает запрос от `A`
2. `HubA` определяет, что `B` принадлежит `HubB`
3. `HubA` ищет маршрут: `A → ... → HubA`
4. Шаг `HubA → HubB` добавляется к маршруту
5. `HubB` ищет маршрут: `HubB → ... → B`
6. Составной маршрут согласованно проводится через межхабовый протокол координации (§8.6, §8.9) в обеих книгах

### 8.5. Протокол межхабового платежа

#### 8.5.1. INTER_HUB_PAYMENT_REQUEST

```json
{
  "msg_type": "INTER_HUB_PAYMENT_REQUEST",
  "from": "HUB_A_PID",
  "to": "HUB_B_PID",
  "payload": {
    "tx_id": "uuid",
    "original_sender": "PID_A",
    "final_recipient": "PID_B",
    "equivalent": "UAH",
    "amount": "500.00",
    "incoming_routes": [
      {"path": ["PID_A", "PID_X", "HUB_A_PID", "HUB_B_PID"], "amount": "500.00"}
    ]
  },
  "signature": "..."
}
```

#### 8.5.2. INTER_HUB_PAYMENT_ACCEPT

```json
{
  "msg_type": "INTER_HUB_PAYMENT_ACCEPT",
  "from": "HUB_B_PID",
  "to": "HUB_A_PID",
  "payload": {
    "tx_id": "uuid",
    "outgoing_routes": [
      {"path": ["HUB_A_PID", "HUB_B_PID", "PID_Y", "PID_B"], "amount": "500.00"}
    ]
  },
  "signature": "..."
}
```

### 8.6. Координация 2PC между Hub'ами

```
HubA                              HubB
  │                                 │
  │ INTER_HUB_PAYMENT_REQUEST       │
  │────────────────────────────────►│
  │                                 │
  │◄────────────────────────────────│
  │ INTER_HUB_PAYMENT_ACCEPT        │
  │                                 │
  │      Local PREPARE (both)       │
  │─────────────┬───────────────────│
  │             │                   │
  │ INTER_HUB_PREPARE_OK            │
  │◄────────────┼───────────────────│
  │             │                   │
  │             ▼                   │
  │ INTER_HUB_COMMIT                │
  │────────────────────────────────►│
  │                                 │
  │      Local COMMIT (both)        │
  │                                 │
```

### 8.7. Межхабовый клиринг и погашение взаимных долгов

Межхабовые долги закрываются двумя способами:

1. **Двусторонний встречный зачёт (гасится сразу при платеже):** обратный платёж `B2@HubB → A2@HubA` на шаге `HUB_B → HUB_A` автоматически уменьшает ранее накопленный долг `debt[HUB_A → HUB_B]` по стандартному правилу ёмкости (§6.3.1), освобождая взаимный лимит без ожидания клиринга.
2. **Кольцевой клиринг между 3 и более хабами:**

```
HubA → HubB → HubC → HubA
```

Внутри БД одного хаба (например, `HubA`) видны только два его смежных внешних плеча (`debt[HUB_C → HUB_A]` и `debt[HUB_A → HUB_B]`), которые образуют незамкнутый транзитный путь `HUB_B → HUB_A → HUB_C`, а не локальный цикл. Поэтому поиск и проведение межхабового кольца на сумму `S = min(debt)` координируются между хабами-участниками цикла: в книге каждого хаба согласованно уменьшаются его два внешних корреспондентских плеча на `S`, при этом позиция собственного узла хаба остаётся `0`, позиции двух соседей в этой книге меняются на `+S` и `−S` (сумма позиций каждого хаба по всем книгам кольца не меняется), а **личные балансы обычных участников (`A`, `B` и др.) вообще не затрагиваются**. Внутренние циклы между жителями каждого сообщества гасятся его локальным клирингом независимо.

### 8.8. Транспорт между Hub'ами

| Вариант | Протокол | Использование |
|---------|----------|---------------|
| **REST** | HTTPS + JSON | Простой вариант |
| **gRPC** | HTTP/2 + Protobuf | Высокая производительность |
| **WebSocket** | WSS + JSON | Двусторонние уведомления |

### 8.9. Нулевая сумма федерации и требования к спецификации Этапа 3

Внутри одной БД равенство `∑ net_balance = 0` выполняется автоматически (§11.2.1). Между независимыми БД хабов общая нулевая сумма всей федерации сохраняется тогда и только тогда, когда для каждой пары хабов `(A, B)` выполняется **зеркальное равенство корреспондентских позиций**:

```text
net_A(HubB) + net_B(HubA) = 0
```

(в терминах чистых требований хабов друг к другу: `S_AB + S_BA = 0`).

Перед реализацией Этапа 3 отдельная рабочая спецификация в `specs/` обязана определить четыре инженерных блока:

1. **Двухфазное бронирование / координация между разными БД** (долговечные межхабовые резервы либо идемпотентное пошаговое проведение с компенсацией) **без поломки быстрого одношагового (`1-TX`) пути локальных платежей** (миграции `030`–`031`, ограничение `chk_transaction_payment_terminal`).
2. **Разбор обрывов связи, таймаутов и отката одного из серверов (`PITR`)** — согласование исхода по `tx_id` и обнаружение потери хвоста при восстановлении соседа из резервной копии (смена эпохи журнала).
3. **Периодическая подписанная двусторонняя сверка зеркальных счетов** (`net_A(HubB) + net_B(HubA) = 0` и реестр межхабовых `tx_id`) с автоматической блокировкой (`hold`) межхабовой пары при любом расхождении.
4. **Протокол поиска и согласованного списания кольцевых долгов между 3 и более хабами.**

---

## 9. Обработка ошибок и восстановление

### 9.1. Идемпотентность операций

**Правило:** любая операция с одинаковым `tx_id` должна давать одинаковый результат.

```python
def handle_commit(tx_id):
    tx = get_transaction(tx_id)
    
    if tx.state == "COMMITTED":
        return SUCCESS  # Уже применено
    
    if tx.state == "ABORTED":
        return FAIL  # Уже отменено
    
    # Применить изменения
    apply_changes(tx)
    tx.state = "COMMITTED"
    save_transaction(tx)
    return SUCCESS
```

### 9.2. Таймауты и повторы

| Операция | Таймаут | Повторов | Действие |
|----------|---------|----------|----------|
| PREPARE | 3 сек | 2 | ABORT |
| COMMIT | 5 сек | 3 | Retry |
| Межхабовый запрос | 10 сек | 2 | ABORT |

### 9.3. Восстановление после сбоя Hub'а

> **Реализация Hub v0.1 с 2026-09-25 (программа 019, стадия 4).** Восстанавливать после сбоя хабу нечего: REST-платёж — одна транзакция БД, и сбой процесса либо откатывает её целиком (строки нет, повтор того же `tx_id` исполняется заново), либо застаёт её уже закоммиченной (повтор получает сохранённый результат, 9.1). Незавершённых платежей в БД не бывает — миграция `030` запрещает нетерминальное состояние `PAYMENT`, — поэтому фоновый цикл восстановления и жнец резервов (`app/core/recovery.py`) удалены вместе с запуском. Переход на эту реализацию требует осушения базы старой версией (`docs/ru/05-deployment.md`, перевод для миграции `030`). Псевдокод 9.3.1–9.3.2 ниже описывает восстановление **сетевого/межхабового** режима с долговечными промежуточными состояниями (зарезервировано, 9.5) и **исторически** — поведение хаба до этой даты.

#### 9.3.1. При запуске Hub'а

```python
def recover_on_startup():
    # Найти незавершённые транзакции
    pending = get_transactions_in_state(["PREPARE_IN_PROGRESS", "ROUTED"])
    
    for tx in pending:
        if tx.created_at < now() - TIMEOUT:
            # Таймаут истёк — отменить
            abort_transaction(tx)
        else:
            # Продолжить с места остановки
            resume_transaction(tx)
```

#### 9.3.2. Очистка prepare_locks

*Историческое / сетевой режим (см. примечание к 9.3):* хаб с 2026-09-25 резервов `prepare_locks` для платежа не пишет; таблица и её читатели (маршрутизация, исключение пар в клиринге) остаются до стадии 5 программы 019 (`T1909`, миграция `031`).

```python
def cleanup_stale_locks():
    stale = get_prepare_locks_older_than(MAX_LOCK_AGE)
    for lock in stale:
        tx = get_transaction(lock.tx_id)
        if tx.state in ["COMMITTED", "ABORTED"]:
            delete_lock(lock)
        else:
            # Транзакция в неопределённом состоянии
            mark_for_manual_review(lock)
```

### 9.4. Протокол восстановления состояния участника

При сбое участника (клиентского приложения) во время операции необходим протокол восстановления для гарантии eventual consistency.

#### 9.4.1. Состояния участника после сбоя

```
┌─────────────────────────────────────────────────────────────┐
│              Стейт-машина восстановления                    │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│   ┌──────────┐     online      ┌──────────────┐            │
│   │ OFFLINE  │────────────────►│  RECOVERING  │            │
│   │ (сбой)   │                 │              │            │
│   └──────────┘                 └──────┬───────┘            │
│                                       │                     │
│                         ┌─────────────┼─────────────┐      │
│                         │             │             │      │
│                         ▼             ▼             ▼      │
│                   ┌─────────┐   ┌─────────┐   ┌─────────┐  │
│                   │COMMITTED│   │ ABORTED │   │UNCERTAIN│  │
│                   │ (sync)  │   │ (sync)  │   │(escalate)│  │
│                   └─────────┘   └─────────┘   └─────────┘  │
│                         │             │             │      │
│                         └─────────────┼─────────────┘      │
│                                       ▼                     │
│                              ┌───────────────┐             │
│                              │ SYNCHRONIZED  │             │
│                              │  (нормальная  │             │
│                              │   работа)     │             │
│                              └───────────────┘             │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

#### 9.4.2. Сообщения протокола восстановления

**RECOVERY_QUERY** — запрос состояния операции:

```json
{
  "msg_type": "RECOVERY_QUERY",
  "tx_id": "uuid",
  "from": "PID_recovering",
  "to": "PID_neighbor",
  "payload": {
    "my_last_known_state": "PREPARE_ACK_SENT",
    "timestamp": "ISO8601"
  },
  "signature": "..."
}
```

**RECOVERY_RESPONSE** — ответ о состоянии:

```json
{
  "msg_type": "RECOVERY_RESPONSE",
  "tx_id": "uuid",
  "from": "PID_neighbor",
  "to": "PID_recovering",
  "payload": {
    "tx_state": "COMMITTED | ABORTED | UNKNOWN",
    "my_effects_applied": true,
    "evidence": {
      "commit_signature": "...",
      "commit_timestamp": "ISO8601"
    }
  },
  "signature": "..."
}
```

#### 9.4.3. Алгоритм восстановления

```python
class ParticipantRecoveryService:
    """
    Сервис восстановления состояния участника после сбоя.
    """
    
    async def recover_pending_operations(
        self,
        participant_id: str
    ) -> list[RecoveryResult]:
        """
        Восстановить состояние всех pending операций.
        """
        results = []
        
        # 1. Получить все операции в неопределённом состоянии
        pending_locks = await self.get_local_prepare_locks(participant_id)
        
        for lock in pending_locks:
            result = await self.recover_single_operation(
                participant_id, lock.tx_id, lock
            )
            results.append(result)
        
        return results
    
    async def recover_single_operation(
        self,
        participant_id: str,
        tx_id: str,
        local_lock: PrepareLock
    ) -> RecoveryResult:
        """
        Восстановить состояние одной операции.
        """
        # 2. Определить соседей по данной операции
        neighbors = self.get_neighbors_from_lock(local_lock)
        
        # 3. Опросить соседей о состоянии операции
        responses = await self.query_neighbors(tx_id, neighbors)
        
        # 4. Принять решение на основе ответов
        decision = self.decide_from_responses(responses)
        
        if decision == RecoveryDecision.COMMITTED:
            # Применить эффекты локально
            await self.apply_effects(local_lock.effects)
            await self.delete_lock(local_lock)
            return RecoveryResult(tx_id, "COMMITTED")
            
        elif decision == RecoveryDecision.ABORTED:
            # Освободить резерв
            await self.release_reservation(local_lock)
            await self.delete_lock(local_lock)
            return RecoveryResult(tx_id, "ABORTED")
            
        else:  # UNCERTAIN
            # Эскалация на Hub или ручное разрешение
            await self.escalate_to_hub(tx_id, responses)
            return RecoveryResult(tx_id, "ESCALATED")
    
    async def query_neighbors(
        self,
        tx_id: str,
        neighbors: list[str]
    ) -> list[RecoveryResponse]:
        """
        Опросить соседей по цепочке операции.
        """
        tasks = [
            self.send_recovery_query(tx_id, neighbor)
            for neighbor in neighbors
        ]
        
        responses = await asyncio.gather(*tasks, return_exceptions=True)
        
        return [r for r in responses if isinstance(r, RecoveryResponse)]
    
    def decide_from_responses(
        self,
        responses: list[RecoveryResponse]
    ) -> RecoveryDecision:
        """
        Принять решение на основе ответов соседей.
        
        Правила:
        - Если хотя бы один сосед подтвердил COMMITTED → COMMITTED
        - Если все соседи ответили ABORTED → ABORTED
        - Если нет консенсуса → UNCERTAIN
        """
        committed_count = sum(1 for r in responses if r.tx_state == "COMMITTED")
        aborted_count = sum(1 for r in responses if r.tx_state == "ABORTED")
        
        if committed_count > 0:
            # Хотя бы один подтвердил коммит — операция завершена
            return RecoveryDecision.COMMITTED
        elif aborted_count == len(responses) and len(responses) > 0:
            # Все соседи отменили
            return RecoveryDecision.ABORTED
        else:
            # Неопределённость
            return RecoveryDecision.UNCERTAIN
```

#### 9.4.4. Гарантии протокола восстановления

| Свойство | Гарантия |
|----------|----------|
| **Safety** | Участник не применит COMMITTED эффекты к ABORTED операции |
| **Liveness** | При доступности хотя бы одного соседа — восстановление завершится |
| **Consistency** | Все участники придут к одному состоянию операции |
| **Idempotency** | Повторное восстановление безопасно |

#### 9.4.5. Таймауты восстановления

| Этап | Таймаут | Действие |
|------|---------|----------|
| RECOVERY_QUERY | 5 сек | Повторить или пропустить соседа |
| Общее восстановление | 30 сек | Эскалация на Hub |
| Hub resolution | 5 мин | Ручное разрешение админом |

### 9.5. Онлайн/оффлайн и «асинхронность» (практическая интерпретация)

В документации встречаются два разных смысла «асинхронности»:

1) **Клиентский уровень (UX):** пользователь/клиент может быть оффлайн, а уведомлений в Hub v0.1 нет (будущая доработка, §7.4.1). После восстановления связи клиент **всегда** сверяет состояние через REST.

2) **Протокольный уровень (согласования/ACK):** некоторые протокольные сценарии требуют **ответов** от участников или соседних hub'ов (ACK/голоса) в пределах дедлайна (`timeout_at`/`expires_at`). Именно здесь появляются состояния вроде `PREPARE_IN_PROGRESS`, `PROPOSED`, `WAITING`, `REJECTED`.

Ниже — минимальная матрица требований к онлайности по сценариям.

| Сценарий | Требуются ответы участников (онлайн) | Что происходит при оффлайне/таймауте | Статус в Hub v0.1 |
|---|---|---|---|
| **PAYMENT (hub‑centric REST)** | **Нет**: получатель может быть оффлайн; промежуточные «узлы» не являются сетевыми участниками протокола | Операция завершается на Hub; получатель узнаёт о платеже, сверяя состояние через REST; уведомление участника — будущая доработка (§7.4.1, решение владельца В-9) | **Реализовано** (REST; уведомлений нет) |
| **PAYMENT с сетевым PREPARE_ACK** (`PAYMENT_PREPARE_ACK`) | **Да**: каждый участник маршрута должен подтвердить PREPARE | Таймаут → ABORT; возможен последующий recovery | **Зарезервировано** (см. примечания к состояниям в 6.8) |
| **CLEARING auto** (`policy.auto_clearing=true` по всем рёбрам) | **Нет**: явные подтверждения не требуются | Hub применяет клиринг атомарно; участники узнают пост‑фактум | **Реализовано** |
| **CLEARING explicit consent** (`CLEARING_ACCEPT/REJECT`) | **Да**: требуется явное согласие всех участников | Любой `REJECT` или истечение `expires_at` → `REJECTED`/ABORT | **Зарезервировано** (см. 7.4.2 и 7.7) |
| **Inter‑hub payment/2PC** | **Да**: оба hub'а должны обменяться сообщениями и синхронизировать фиксацию | Таймауты/ретраи; recovery/эскалация при неопределённости | **Частично описано протокольно**, не является MVP‑требованием |

Примечание: раздел 9.4 (recovery) описывает протокольный механизм «eventual consistency» для распределённого режима. В hub‑centric MVP основная практическая защита от оффлайна клиента — это **идемпотентность** и возможность повторного запроса результата операции.

### 9.6. Коды ошибок

| Код | Категория | Описание |
|-----|-----------|----------|
| `E001` | Routing | Маршрут не найден (только отказ маршрутизации) |
| `E002` | Routing | Недостаточная ёмкость |
| `E003` | TrustLine | Лимит превышен |
| `E004` | TrustLine | Линия не активна |
| `E005` | Auth | Неверная подпись |
| `E006` | Auth | Недостаточно прав |
| `E007` | Timeout | Таймаут операции |
| `E008` | Conflict | Конфликт состояний |
| `E009` | Validation | Некорректные данные; также «не найдено» (HTTP 404) |
| `E010` | Internal | Внутренняя ошибка |

С 2026-10-05 (029 `F-029-6`) ответ «не найдено» (HTTP 404: участник, линия, эквивалент, платёж) несёт `E009`, а не `E001`: `E001` означает отказ маршрутизации, и клиент, различающий отказы по коду, читал «участник не найден» как «нет маршрута». HTTP-статус и текст прежние.

Код называет класс отказа; причину отказа платежа называет `details.reason` (Приложение E, «Повтор после отказа платежа»). Текст `message` — серверная подсказка на английском, не текст для пользователя; у `E010` это только смысл кода, без внутренних подробностей.

### 9.5. Формат сообщения об ошибке

```json
{
  "msg_type": "ERROR",
  "tx_id": "uuid | null",
  "payload": {
    "code": "E003",
    "message": "Trust line limit exceeded",
    "details": {
      "trust_line_id": "uuid",
      "limit": "1000.00",
      "requested": "1500.00"
    }
  }
}
```

Денежные значения в `details` — строки (десятичные строки, как и во всех остальных сообщениях протокола), а не JSON-числа.

---

## 10. Разрешение споров

### 10.1. Типы споров

| Тип | Описание | Частота |
|-----|----------|---------|
| **Несогласие с платежом** | Участник оспаривает факт или сумму | Редко |
| **Спор о качестве** | Товар/услуга не соответствует | Средне |
| **Технический сбой** | Расхождение состояний | Редко |
| **Мошенничество** | Намеренный обман | Очень редко |

### 10.2. Статус «Спорная транзакция»

```json
{
  "tx_id": "uuid",
  "dispute_status": "disputed",
  "dispute_info": {
    "opened_by": "PID_A",
    "opened_at": "ISO8601",
    "reason": "Товар не получен",
    "evidence": ["url1", "url2"]
  }
}
```

### 10.3. Процесс разрешения

```
┌──────────────────┐
│ Транзакция OK    │
└────────┬─────────┘
         │ dispute()
         ▼
┌──────────────────┐
│    DISPUTED      │
└────────┬─────────┘
         │
    ┌────┴────┐
    │         │
    ▼         ▼
┌────────┐ ┌────────┐
│RESOLVED│ │ESCALATE│
└───┬────┘ └───┬────┘
    │          │
    ▼          ▼
(закрыть)  (арбитраж)
```

### 10.4. API для споров

#### Открытие спора

```json
{
  "action": "DISPUTE_OPEN",
  "tx_id": "uuid",
  "reason": "string",
  "evidence": ["url"],
  "requested_outcome": "refund | adjustment | investigation"
}
```

#### Ответ на спор

```json
{
  "action": "DISPUTE_RESPOND",
  "dispute_id": "uuid",
  "response": "string",
  "evidence": ["url"],
  "proposed_resolution": {...}
}
```

### 10.5. Роли в разрешении споров

| Роль | Права |
|------|-------|
| **Участник** | Открыть спор, предоставить доказательства |
| **Оператор** | Просмотр логов, запрос информации |
| **Арбитр** | Принятие решения, создание компенсаций |
| **Админ** | Заморозка участников, эскалация |

### 10.6. Компенсирующие транзакции

При подтверждении спора создаётся компенсирующая транзакция:

```json
{
  "tx_id": "uuid-compensation",
  "type": "COMPENSATION",
  "initiator": "ARBITER_PID",
  "payload": {
    "original_tx_id": "uuid-original",
    "reason": "Dispute resolution #123",
    "effects": [
      {
        "debtor": "PID_A",
        "creditor": "PID_B",
        "delta": -100.00,
        "equivalent": "UAH"
      }
    ]
  },
  "signatures": [
    {"signer": "ARBITER_PID", "signature": "..."}
  ]
}
```

### 10.7. Неизменяемость истории

**Важно:** транзакции не удаляются и не модифицируются.

- Для исправления ошибок создаются **новые транзакции**
- История всегда восстановима
- Аудит возможен по цепочке транзакций

---

## 11. Верификация целостности системы

### 11.1. Назначение

Система верификации целостности обеспечивает:
- **Обнаружение багов** в алгоритмах клиринга и платежей
- **Защиту от коррупции данных** при сбоях
- **Аудит корректности** всех операций
- **Раннее предупреждение** о проблемах

### 11.2. Фундаментальные инварианты

#### 11.2.1. Zero-Sum: тождество модели, а не проверка

**Статус: снято с публикации как пройденная проверка 2026-09-11** (программа 014, `T1402`).
Раздел сохранён, потому что само свойство верно и его стоит понимать — но понимать правильно.

**Свойство:**

```
∀ equivalent E: ∑ net_balance(participant, E) = 0
```

**Это тождество рёберной модели, а не наблюдение о состоянии базы.** Долг хранится одним ребром
`Debt(debtor, creditor, amount)`, и net-позиция считается как «кредиты минус долги». Значит каждое
ребро вносит `+amount` своему кредитору и `−amount` своему должнику — **одно и то же число с двумя
знаками**. Сумма по всем участникам телескопируется в ноль при **любом** наборе рёбер с конечными
суммами. Не «должна равняться нулю, иначе что-то сломано», а «равна нулю по построению».

**Отсюда следствие, ради которого этот раздел переписан:** запрос, вычисляющий эту сумму, **не
способен обнаружить повреждение данных**. Измерено на PostgreSQL 2026-09-11: раздутие одного долга
на один квант хранения (`0.00000001`) и равномерное раздутие всех трёх рёбер замкнутого цикла на
`7.00000000` — оба оставляют проверку пройденной; во втором случае неизменными остаются и
нетто-позиции. Прежняя редакция этого раздела приводила SQL-запрос именно такой формы и называла его
«SQL-проверкой». Запрос был верен; слово «проверка» — нет.

**Что делает система сегодня.** `zero_sum` присутствует в ответах `/api/v1/integrity/status`,
`/verify` и в чекпойнтах, но **вердикта не несёт**: `{"status": "not_verified", "reason":
"check_withdrawn"}`. Поля `passed` у него нет и схемой оно запрещено, чтобы «не проверяется» нельзя
было прочитать как «пройдено». Совокупный `status` считается только по фактически выполненным
проверкам, а список невыполненных публикуется в `unverified` — иначе ложная уверенность просто
переехала бы из строки в сводку. Вызов с платёжного пути снят: он сканировал весь эквивалент на
каждом платеже и не мог ничего найти.

**Что обнаруживает повреждение на самом деле.** Расхождение между `debts` и журналом операций, то
есть попарная сверка рёбер с историей, которая их породила. Она сделана программой 015
(`app/core/ledger/reconciliation.py`): критерий (а) — по каждому ребру `debts` минус сумма
записанных `delta` равен смещению baseline, критерий (б) — записанное изменение равно записанному
намерению операции; сверка идёт по расписанию после коммита, подтверждённый `FAILED` ставит удержание
эквивалента. Журнал с программы 018 (миграция `029`) пишет сама база: триггер на `debts` строит
запись из `OLD`/`NEW` и отвергает запись долга вне открытой операции. Это **обнаружение**, а не
защита от подделки: согласованная правка долга, журнала и намерения, отключённый триггер и неверный
baseline сверкой не ловятся (перечень — в `reconciliation.py`). `zero_sum` в ответах integrity
по-прежнему вердикта не несёт — результат сверки хранится отдельно (`debt_reconciliation_results`).

**Исторические записи не переписаны.** Строки аудита, сохранённые до снятия, несут
`zero_sum: {"passed": true}` — это свидетельство о том, что система утверждала тогда, и читать его
как текущую верификацию нельзя.

**Частота проверки:** не применяется — проверка не выполняется.

> **Граница для будущей федерации хабов (§8.9).** Тождество выше действует только внутри одной таблицы `debts` одного хаба. Когда в расчёте участвуют два независимых сервера с раздельными коммитами БД, локальная сумма в каждой БД остаётся нулевой даже при одностороннем сбое или откате одного хаба — поэтому на межхабовом уровне проверяемым инвариантом становится **зеркальное равенство корреспондентских позиций** `net_A(HubB) + net_B(HubA) = 0` (§8.9).

#### 11.2.2. Trust Limit Invariant (Инвариант лимита доверия)

**Определение (с 2026-09-29, 026 `T2601`):** операция не может увеличить долг выше лимита линии доверия (§3.3). Долг выше лимита без роста допустим.

```
∀ операция, ∀ (debtor, creditor, E):
  debt_after > debt_before  ⇒  debt_after ≤ trust_line[creditor → debtor, E].limit
```

**Где проверяется рост:** только на пути записи — `InvariantChecker.check_debt_growth` (`app/core/invariants.py`), вызываемый платежом со снимком пар до операции и завершением операции книги (`app/core/ledger/book.py`) по первому `amount_before` журнала. Отказ — `TRUST_LIMIT_VIOLATION` с `debt_before`.

**Запрос ниже — наблюдение состояния, а не проверка роста.** Строка с поддерживающей линией отдаётся как `over_limit_allowed` (долг, лимит, превышение); строка без живой линии — структурное нарушение. Снимок не видит состояния «до» и о росте отвечает «не проверено» (`growth: not_verified`).

**SQL-проверка:**
```sql
SELECT 
    d.debtor_id,
    d.creditor_id,
    d.amount as debt,
    COALESCE(tl.limit, 0) as trust_limit,
    d.amount - COALESCE(tl.limit, 0) as violation_amount
FROM debts d
LEFT JOIN trust_lines tl ON 
    tl.from_participant_id = d.creditor_id 
    AND tl.to_participant_id = d.debtor_id
    AND tl.equivalent_id = d.equivalent_id
    -- active сверяется с сохранённым лимитом (§3.3); closed или отсутствующая линия — лимит 0
    AND tl.status = 'active'
WHERE d.amount > COALESCE(tl.limit, 0);
```

**Частота проверки:** рост — в каждой денежной операции; снимок — периодически и в `POST /integrity/verify`.

#### 11.2.3. Clearing Neutrality Invariant (Инвариант нейтральности клиринга)

**Определение:** Клиринг уменьшает взаимные долги, но НЕ меняет чистые позиции участников.

```
∀ participant P in cycle:
  net_position(P, E)_before = net_position(P, E)_after
```

**Алгоритм проверки:**
```python
def verify_clearing_neutrality(cycle: list[str], amount: Decimal, equivalent: str):
    """
    Проверка, что клиринг не изменил чистые позиции участников
    """
    # Рассчитать чистые позиции ДО
    positions_before = {}
    for pid in cycle:
        positions_before[pid] = calculate_net_position(pid, equivalent)
    
    # Выполнить клиринг
    apply_clearing(cycle, amount, equivalent)
    
    # Рассчитать чистые позиции ПОСЛЕ
    positions_after = {}
    for pid in cycle:
        positions_after[pid] = calculate_net_position(pid, equivalent)
    
    # Проверить инвариант
    for pid in cycle:
        if positions_before[pid] != positions_after[pid]:
            raise IntegrityViolation(
                f"Clearing changed net position of {pid}: "
                f"{positions_before[pid]} → {positions_after[pid]}"
            )
    
    return True
```

**Частота проверки:** При каждом клиринге

#### 11.2.4. Debt Symmetry Invariant (Инвариант симметрии долга)

**Определение:** Для каждой пары участников долг может существовать только в одном направлении.

```
∀ (A, B, E): NOT (debt[A→B, E] > 0 AND debt[B→A, E] > 0)
```

**SQL-проверка:**
```sql
SELECT 
    d1.debtor_id as a,
    d1.creditor_id as b,
    d1.equivalent_id,
    d1.amount as debt_a_to_b,
    d2.amount as debt_b_to_a
FROM debts d1
JOIN debts d2 ON 
    d1.debtor_id = d2.creditor_id 
    AND d1.creditor_id = d2.debtor_id
    AND d1.equivalent_id = d2.equivalent_id
WHERE d1.amount > 0 AND d2.amount > 0;
```

**Частота проверки:** После каждой транзакции

### 11.3. Контрольные суммы состояния

#### 11.3.1. State Checksum (Контрольная сумма состояния)

**Формат:** SHA-256 хеш канонического представления всех долгов

```python
def compute_state_checksum(equivalent: str) -> str:
    """
    Вычисление контрольной суммы состояния для эквивалента
    """
    # Получить все долги, отсортированные детерминистически
    debts = db.query("""
        SELECT debtor_id, creditor_id, amount
        FROM debts
        WHERE equivalent_id = (SELECT id FROM equivalents WHERE code = :eq)
        ORDER BY debtor_id, creditor_id
    """, {"eq": equivalent})
    
    # Сформировать каноническую строку
    canonical = "|".join([
        f"{d.debtor_id}:{d.creditor_id}:{d.amount}"
        for d in debts
    ])
    
    # Вычислить SHA-256
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()
```

#### 11.3.2. Incremental Checksum (Инкрементальная контрольная сумма)

Для оптимизации при частых операциях:

```python
def update_checksum_incremental(
    current_checksum: str,
    operation: str,  # "add" | "remove" | "update"
    debt_record: DebtRecord,
    previous_amount: Decimal | None = None
) -> str:
    """
    Инкрементальное обновление контрольной суммы
    """
    delta = f"{operation}:{debt_record.debtor_id}:{debt_record.creditor_id}:"
    
    if operation == "add":
        delta += f"{debt_record.amount}"
    elif operation == "remove":
        delta += f"-{debt_record.amount}"
    elif operation == "update":
        delta += f"{previous_amount}→{debt_record.amount}"
    
    return hashlib.sha256(
        f"{current_checksum}|{delta}".encode('utf-8')
    ).hexdigest()
```

### 11.4. Audit Trail (Журнал аудита)

#### 11.4.1. Структура записи аудита

```json
{
  "audit_id": "uuid",
  "timestamp": "ISO8601",
  "operation_type": "PAYMENT | CLEARING | TRUST_LINE_*",
  "tx_id": "string",
  "equivalent": "string",
  "state_checksum_before": "sha256",
  "state_checksum_after": "sha256",
  "affected_participants": ["PID1", "PID2", ...],
  "invariants_checked": {
    "zero_sum": true,
    "trust_limits": true,
    "debt_symmetry": true
  },
  "verification_passed": true
}
```

**Hub v0.1, с 2026-09-29 (программа 024, `T2413.2`, миграция `032`).** Платёж, клиринг и операции с линиями доверия пишут эту запись как **след операции** и не вычисляют в своей транзакции контрольные суммы и проверки всего эквивалента: `state_checksum_before/after` — пустая строка, `invariants_checked` — `{}`, `verification_passed` — `null` («проверка не выполнялась»; отличается и от `false` — «проверка нашла нарушение», и от `true`). Операцию охраняют её собственные проверки по затронутым парам, которые отказывают; весь эквивалент проверяют периодические контрольные точки, `POST /integrity/verify` и сверка долгов. Замер и основание — `specs/024-core-hygiene/spec.md`, «Ш3 (`T2413`)».

#### 11.4.2. SQL-схема журнала аудита

```sql
CREATE TABLE integrity_audit_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    timestamp TIMESTAMPTZ DEFAULT NOW(),
    operation_type VARCHAR(50) NOT NULL,
    tx_id VARCHAR(64),
    equivalent_code VARCHAR(16) NOT NULL,
    state_checksum_before VARCHAR(64) NOT NULL,
    state_checksum_after VARCHAR(64) NOT NULL,
    affected_participants JSONB NOT NULL,
    invariants_checked JSONB NOT NULL,
    verification_passed BOOLEAN,  -- NULL: проверка не выполнялась (миграция 032, 2026-09-29)
    error_details JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_audit_timestamp ON integrity_audit_log(timestamp);
CREATE INDEX idx_audit_tx_id ON integrity_audit_log(tx_id);
CREATE INDEX idx_audit_failures ON integrity_audit_log(verification_passed) 
WHERE verification_passed = false;
```

### 11.5. Алгоритмы восстановления

#### 11.5.1. При обнаружении нарушения Zero-Sum

```python
async def handle_zero_sum_violation(equivalent: str, imbalance: Decimal):
    """
    Обработка нарушения инварианта нулевой суммы
    """
    # 1. Заблокировать операции с этим эквивалентом
    await lock_equivalent(equivalent)
    
    # 2. Найти последнюю корректную контрольную сумму
    last_valid = await find_last_valid_checkpoint(equivalent)
    
    # 3. Уведомить администраторов
    await alert_admins(
        severity="CRITICAL",
        message=f"Zero-sum violation in {equivalent}: imbalance = {imbalance}",
        last_valid_checkpoint=last_valid
    )
    
    # 4. Создать отчёт для ручного анализа
    report = await generate_integrity_report(equivalent, since=last_valid.timestamp)
    
    return report
```

#### 11.5.2. При обнаружении нарушения Trust Limit

**Hub v0.1, с 2026-09-29 (026 `T2601`).** Долг выше сниженного лимита — не нарушение: он показывается как `over_limit_allowed`, без статуса `critical`, без заморозки линии и без integrity hold. Рост выше лимита отказывается в самой операции и в состояние не попадает. `critical` остаётся для структурного нарушения — долга без поддерживающей живой линии. Процедура ниже — историческая модель реакции; хаб её не выполняет (и статуса `frozen` у линии нет с 028 `F-028-29`).

```python
async def handle_trust_limit_violation(
    debtor: str, 
    creditor: str, 
    equivalent: str,
    debt: Decimal,
    limit: Decimal
):
    """
    Обработка превышения лимита доверия
    """
    violation_amount = debt - limit
    
    # 1. Заморозить линию доверия
    await freeze_trust_line(creditor, debtor, equivalent)
    
    # 2. Логировать инцидент
    await log_security_incident(
        type="TRUST_LIMIT_VIOLATION",
        details={
            "debtor": debtor,
            "creditor": creditor,
            "debt": str(debt),
            "limit": str(limit),
            "violation": str(violation_amount)
        }
    )
    
    # 3. Уведомить участников
    await notify_participants([debtor, creditor], 
        message="Trust line frozen due to integrity violation")
```

### 11.6. Периодические проверки

#### 11.6.1. Расписание проверок

| Проверка | Частота | Приоритет |
|----------|---------|-----------|
| Zero-Sum | Каждые 5 мин | Critical |
| Trust Limits | Каждые 5 мин | Critical |
| Debt Symmetry | Каждые 15 мин | High |
| State Checksum | Каждый час | Medium |
| Full Audit | Раз в сутки | Low |

#### 11.6.2. Background Task для проверок

```python
async def integrity_check_task():
    """
    Периодическая задача проверки целостности
    """
    while True:
        try:
            for equivalent in await get_active_equivalents():
                report = await run_integrity_checks(equivalent)
                
                if not report.all_passed:
                    await handle_integrity_failure(report)
                else:
                    await save_checkpoint(equivalent, report.checksum)
            
            await asyncio.sleep(300)  # 5 минут
            
        except Exception as e:
            await alert_admins(severity="ERROR", message=str(e))
            await asyncio.sleep(60)  # Повторить через минуту
```

### 11.7. API для верификации

#### 11.7.1. Endpoints

| Метод | Endpoint | Описание |
|-------|----------|----------|
| GET | `/api/v1/integrity/status` | Текущий статус целостности |
| GET | `/api/v1/integrity/checksum/{equivalent}` | Контрольная сумма состояния |
| POST | `/api/v1/integrity/verify` | Запустить полную проверку |
| GET | `/api/v1/integrity/audit-log` | Журнал аудита |

#### 11.7.2. Формат ответа /integrity/status

```json
{
  "status": "healthy | warning | critical",
  "last_check": "ISO8601",
  "equivalents": {
    "UAH": {
      "status": "healthy",
      "checksum": "sha256...",
      "last_verified": "ISO8601",
      "invariants": {
        "zero_sum": {"passed": true, "value": "0.00"},
        "trust_limits": {"passed": true, "violations": 0, "details": null,
                         "over_limit_allowed": [],
                         "growth": {"status": "not_verified", "reason": "requires_operation_prestate"}},
        "debt_symmetry": {"passed": true, "violations": 0}
      }
    }
  },
  "alerts": []
}
```

---

## Приложения

### A. Канонический JSON (normative)

Канонизация нужна для того, чтобы разные реализации (клиент/сервер, разные языки) получали байтово-идентичный `message` для подписи.

**Общее правило:** подписываемый `message` — это сериализация canonical JSON от payload/объекта, из которого исключены поля подписи (например, `signatures`).

**Требования к канонизации:**
1. **Кодировка:** UTF-8
2. **Порядок ключей:** ключи объектов сортируются лексикографически (по Unicode code points) и сериализуются в этом порядке
3. **Разделители:** без пробелов (минимальная JSON запись)
4. **Строки:** стандартный JSON escaping; запрещены альтернативные эквивалентные формы (например, разные escape-последовательности для одного символа, где это применимо)
5. **Числа:**
   - запрещены `NaN`, `Infinity`, `-Infinity`
   - без ведущих `+`, без ведущих нулей (кроме числа `0`)
   - без “лишних” нулей в дробной части (например, `1.2300` недопустимо)
   - экспоненциальная форма должна быть либо запрещена, либо определена явно (рекомендуется запретить для простоты)
6. **null/boolean:** стандартные JSON `null`, `true`, `false` (в нижнем регистре)

**Примечание:** вместо собственного описания можно принять RFC 8785 (JSON Canonicalization Scheme) как норматив и ссылаться на него; тогда реализация должна соответствовать RFC.


### B. Base58 алфавит

```
123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz
```

(исключены: 0, O, I, l)

### C. Версионирование протокола

Формат версии: `MAJOR.MINOR`

| Версия | Совместимость |
|--------|---------------|
| 0.x | Экспериментальная, может ломать |
| 1.x | Стабильная, обратная совместимость |

### E. `tx_id` (normative)

`tx_id` — идентификатор операции/транзакции для идемпотентности и дедупликации.

**Базовая норма (рекомендуется для v0.1):**
- `tx_id` генерируется инициатором операции (клиентом) и повторно используется при ретраях
- формат: UUID v4 (или UUID v7, если выбран как стандарт проекта)
- для каждой новой операции должен быть новый `tx_id`

**Idempotency / конфликт payload:**
- `same tx_id` + `same canonical payload` → сервер возвращает тот же результат (идемпотентный ответ), повторно эффекты не применяются
- `same tx_id` + `different canonical payload` → сервер возвращает ошибку конфликта (например, 409) и **не** применяет изменения

**Повтор после отказа платежа (028 `F-028-43`, решение владельца 2026-10-04, В-6):**
- платёж, отказанный **после допуска** (окончательный отказ: ёмкость, политика, заморозка, удержание, таймаут, внутренняя ошибка), хранится как `ABORTED` со своей ошибкой; повтор того же `tx_id` с тем же содержимым возвращает этот сохранённый `ABORTED` и прежнюю ошибку — платёж заново **не** исполняется;
- отказ **до допуска** (проверка суммы, подписи, получателя, эквивалента, «нет маршрута» по графу) ничего не хранит; повтор того же `tx_id` исполняется заново;
- новая попытка платежа — новый `tx_id`;
- у каждого отказа машинная причина `details.reason` из закрытого множества (`api/openapi.yaml`, `PaymentRefusalDetails`; для «нет маршрута» и «недостаточно ёмкости» — ещё `max_available`); человекочитаемый текст на языке пользователя собирает клиент по `code + details.reason + details`.

**Hash-вариант (если допускается):**
- если `tx_id` может быть SHA-256, то вход в хеш должен быть определён детерминированно (через canonical JSON из Приложения A) и включать тип операции + payload + nonce (или другой источник уникальности)

### D. Платформа электронных денег (Future Extension)

> **Статус:** Опция для будущего расширения. **Не входит в scope v0.1.**

GEO может использоваться как низкоуровневая платформа для выпуска электронных денег, обеспеченных фиатом.

#### D.1. Концепция Gateway (Шлюз)

**Gateway** — особый участник сети с фиатным обеспечением:

```
┌────────────────────────────────────────────────────────────┐
│                    GATEWAY (Шлюз)                          │
├────────────────────────────────────────────────────────────┤
│  • Имеет банковский счёт с фиатными резервами             │
│  • Создаёт TrustLines для пользователей при депозите      │
│  • Погашает долги при выводе фиата (redemption)           │
│  • Должен поддерживать 100% резервирование                │
└────────────────────────────────────────────────────────────┘
```

#### D.2. Алгоритм работы

**Deposit (ввод фиата):**
```
1. User переводит X фиата → Gateway (банковский перевод)
2. Gateway создаёт: TrustLine(Gateway → User, limit=X, equivalent=UAH)
3. User может "тратить" до X внутри GEO-сети
```

**Redemption (вывод фиата):**
```
1. User запрашивает вывод amount
2. Gateway проверяет: debt[Gateway → User] ≥ amount
3. Gateway уменьшает долг в GEO (DEBT_REDUCTION транзакция)
4. Gateway переводит фиат на счёт User
```

**Платёж внутри сети:**
```
User_A → Gateway → User_B  (через стандартный PAYMENT)
```

#### D.3. Ключевые операции

| Операция | GEO-действие | Банковское действие |
|----------|--------------|---------------------|
| **Deposit** | TrustLine создание | Приём фиата |
| **Payment** | Стандартный PAYMENT | — |
| **Redemption** | Уменьшение долга | Вывод фиата |

#### D.4. Регуляторные требования

По директиве **2000/46/EC** (Electronic Money Directive):
- Gateway = эмитент электронных денег
- Требуется лицензия финрегулятора
- Обязательно 100% резервирование
- Аудит резервов: `∑ debts[Gateway→*] ≤ fiat_reserves`

#### D.5. Риски

| Риск | Описание | Митигация |
|------|----------|-----------|
| Банкротство Gateway | Потеря средств пользователей | Страхование, регулирование |
| Мошенничество | Недостаточное резервирование | Аудит, прозрачность |
| Регуляторный | Запрет деятельности | Лицензирование |

#### D.6. Полный протокол Gateway

```python
class GatewayService:
    """
    Участник-шлюз для ввода/вывода фиата.
    
    Любой участник может стать Gateway, если:
    1. Прошёл верификацию сообщества (verification_level ≥ 2)
    2. Имеет резервы для обеспечения обязательств
    3. Согласился с правилами Gateway
    """
    
    async def register_as_gateway(
        self,
        participant_id: str,
        supported_currencies: list[str],
        bank_details: BankDetails,
        initial_reserve: Decimal
    ) -> GatewayRegistration:
        """
        Регистрация участника как Gateway.
        """
        # Проверить верификацию
        participant = await self.get_participant(participant_id)
        if participant.verification_level < 2:
            raise InsufficientVerification()
        
        # Создать профиль Gateway
        gateway = Gateway(
            pid=participant_id,
            currencies=supported_currencies,
            bank_details=bank_details,
            reserve_balance=initial_reserve,
            status="pending_approval"
        )
        
        return await self.save_gateway(gateway)
    
    async def deposit(
        self,
        gateway_pid: str,
        user_pid: str,
        fiat_amount: Decimal,
        fiat_currency: str,
        proof_of_payment: str  # Подтверждение банковского перевода
    ) -> DepositResult:
        """
        Пользователь вносит фиат → Gateway создаёт TrustLine.
        
        1. Проверить proof_of_payment (вручную или через банковский API)
        2. Создать/увеличить TrustLine от Gateway к User
        3. Обновить учёт резервов
        """
        # Проверить Gateway
        gateway = await self.get_gateway(gateway_pid)
        if gateway.status != "active":
            raise GatewayNotActive()
        
        # Определить эквивалент
        equivalent = self.currency_to_equivalent(fiat_currency)
        
        # Создать или увеличить TrustLine
        trust_line = await self.get_or_create_trust_line(
            from_pid=gateway_pid,
            to_pid=user_pid,
            equivalent=equivalent
        )
        
        new_limit = trust_line.limit + fiat_amount
        await self.update_trust_line_limit(trust_line.id, new_limit)
        
        # Обновить учёт резервов Gateway
        await self.update_gateway_reserve(
            gateway_pid, 
            fiat_currency, 
            delta=fiat_amount
        )
        
        return DepositResult(
            trust_line_id=trust_line.id,
            new_limit=new_limit,
            equivalent=equivalent
        )
    
    async def withdraw(
        self,
        gateway_pid: str,
        user_pid: str,
        amount: Decimal,
        equivalent: str,
        bank_details: UserBankDetails
    ) -> WithdrawResult:
        """
        Gateway погашает долг пользователя → выводит фиат.
        
        1. Проверить, что Gateway должен User достаточно
        2. Уменьшить долг в GEO
        3. Инициировать банковский перевод
        """
        # Проверить долг Gateway перед User
        debt = await self.get_debt(
            debtor=gateway_pid,
            creditor=user_pid,
            equivalent=equivalent
        )
        
        if debt.amount < amount:
            raise InsufficientBalance(
                f"Gateway owes {debt.amount}, requested {amount}"
            )
        
        # Уменьшить долг (создать DEBT_REDUCTION транзакцию)
        tx = await self.create_debt_reduction(
            debtor=gateway_pid,
            creditor=user_pid,
            equivalent=equivalent,
            amount=amount,
            reason="fiat_withdrawal"
        )
        
        # Инициировать банковский перевод
        fiat_currency = self.equivalent_to_currency(equivalent)
        transfer = await self.initiate_bank_transfer(
            from_account=gateway.bank_details,
            to_account=bank_details,
            amount=amount,
            currency=fiat_currency,
            reference=tx.tx_id
        )
        
        return WithdrawResult(
            tx_id=tx.tx_id,
            bank_transfer_id=transfer.id,
            status="pending_transfer"
        )
    
    async def get_gateway_stats(
        self,
        gateway_pid: str
    ) -> GatewayStats:
        """
        Статистика Gateway для аудита.
        """
        # Сумма всех обязательств Gateway (TrustLines)
        total_liabilities = await self.sum_outgoing_trust_lines(gateway_pid)
        
        # Фактические резервы
        reserves = await self.get_gateway_reserves(gateway_pid)
        
        # Reserve ratio
        reserve_ratio = reserves / total_liabilities if total_liabilities > 0 else Decimal("inf")
        
        return GatewayStats(
            total_liabilities=total_liabilities,
            reserves=reserves,
            reserve_ratio=reserve_ratio,
            is_fully_reserved=reserve_ratio >= 1.0
        )
```

### E. Товарные талоны (Commodity Tokens)

> **Статус:** Future Extension. **Не входит в scope v0.1.**

Товарные талоны — обязательства, номинированные в количестве товара, а не в деньгах.

#### E.1. Концепция

```
┌────────────────────────────────────────────────────────────┐
│               ТОВАРНЫЙ ТАЛОН (Commodity Token)              │
├────────────────────────────────────────────────────────────┤
│                                                            │
│  Пример: "Колионовские яйца"                              │
│                                                            │
│  • 1 талон = 10 яиц                                       │
│  • Эмитент: Фермер Шляпников                              │
│  • Погашение: Реальные яйца с фермы                       │
│                                                            │
│  Отличия от денежных обязательств:                        │
│  • Номинация в товаре, не в валюте                        │
│  • Погашается товаром, не деньгами                        │
│  • Цена в фиате может меняться                            │
│                                                            │
└────────────────────────────────────────────────────────────┘
```

#### E.2. Расширенная модель эквивалента

```python
class EquivalentType(Enum):
    FIAT_REFERENCE = "fiat"      # Привязка к фиатной валюте (UAH, USD)
    TIME_UNIT = "time"           # Час работы
    COMMODITY_TOKEN = "commodity" # Товарный талон
    ABSTRACT = "abstract"        # Абстрактная единица сообщества

class CommoditySpec:
    """Спецификация товарного талона"""
    commodity_name: str          # "Яйца куриные"
    unit: str                    # "шт" | "кг" | "л"
    quantity_per_token: Decimal  # 10 (яиц за 1 талон)
    quality_grade: str           # "C1" | "organic"
    producer_pid: str            # PID производителя/эмитента

class RedemptionRules:
    """Правила погашения товарного талона"""
    redemption_locations: list[str]  # Адреса точек выдачи
    min_redemption_amount: Decimal   # Минимум для погашения
    advance_notice_hours: int        # За сколько часов уведомить
    expiration_date: date | None     # Срок годности талона
    seasonal_availability: str | None # "март-октябрь"

class CommodityEquivalent(Equivalent):
    """Эквивалент для товарного талона"""
    code: str                    # "EGG_KOLIONOVO"
    type: EquivalentType = EquivalentType.COMMODITY_TOKEN
    precision: int = 0           # Обычно целые числа
    
    commodity_spec: CommoditySpec
    redemption_rules: RedemptionRules
```

#### E.3. Жизненный цикл товарного талона

```
┌─────────────────────────────────────────────────────────────┐
│              Жизненный цикл товарного талона                │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  1. ЭМИССИЯ                                                │
│     Фермер создаёт эквивалент EGG_KOLIONOVO                │
│     Фермер открывает TrustLines покупателям                │
│     Лимит TrustLine = макс. количество талонов             │
│                                                             │
│  2. ОБРАЩЕНИЕ                                              │
│     Покупатели получают талоны (платят фермеру услугами)   │
│     Талоны передаются между участниками как обычные долги  │
│     Клиринг работает стандартно                            │
│                                                             │
│  3. ПОГАШЕНИЕ                                              │
│     Держатель талона приезжает на ферму                    │
│     Фермер выдаёт товар и создаёт REDEMPTION транзакцию    │
│     Долг фермера уменьшается                               │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

#### E.4. Транзакция REDEMPTION

```json
{
  "tx_id": "uuid",
  "type": "COMMODITY_REDEMPTION",
  "initiator": "FARMER_PID",
  "payload": {
    "equivalent": "EGG_KOLIONOVO",
    "redeemer": "CUSTOMER_PID",
    "amount": 50,
    "commodity_delivered": {
      "quantity": 500,
      "unit": "шт",
      "delivery_date": "2025-03-15",
      "delivery_location": "Ферма Колионово"
    }
  },
  "signatures": [
    {"signer": "FARMER_PID", "signature": "..."},
    {"signer": "CUSTOMER_PID", "signature": "..."}
  ],
  "state": "COMMITTED"
}
```

### F. Конвертация между эквивалентами (Exchange)

> **Статус:** Future Extension. **Не входит в scope v0.1.**

#### F.1. Концепция

GEO не конвертирует эквиваленты автоматически, но предоставляет инфраструктуру для рыночного обмена.

```
┌────────────────────────────────────────────────────────────┐
│                    Exchange в GEO                          │
├────────────────────────────────────────────────────────────┤
│                                                            │
│  Участник A хочет обменять UAH на HOUR                    │
│                                                            │
│  1. A публикует offer: "Продаю 100 UAH за 2 HOUR"         │
│  2. B видит offer и соглашается                           │
│  3. Система исполняет атомарный обмен:                    │
│     - A получает +2 HOUR от B                             │
│     - B получает +100 UAH от A                            │
│                                                            │
│  Цена определяется рынком (order book)                    │
│                                                            │
└────────────────────────────────────────────────────────────┘
```

#### F.2. Модель данных Exchange

```python
class ExchangeOffer:
    """Предложение обмена"""
    id: UUID
    creator_pid: str
    
    # Что продаю
    sell_equivalent: str
    sell_amount: Decimal
    
    # Что хочу получить
    buy_equivalent: str
    buy_amount: Decimal
    
    # Расчётная цена (для order book)
    price: Decimal  # buy_amount / sell_amount
    
    status: str  # "open" | "partial" | "filled" | "cancelled"
    filled_amount: Decimal = Decimal("0")
    
    expires_at: datetime
    created_at: datetime

class ExchangeMatch:
    """Совпадение офферов"""
    offer_a: ExchangeOffer  # Продавец
    offer_b: ExchangeOffer  # Покупатель
    
    matched_amount_a: Decimal  # Сколько A продаёт
    matched_amount_b: Decimal  # Сколько B продаёт
    
    execution_price: Decimal
```

#### F.3. Протокол Exchange

```python
class ExchangeService:
    async def create_offer(
        self,
        creator_pid: str,
        sell_equivalent: str,
        sell_amount: Decimal,
        buy_equivalent: str,
        buy_amount: Decimal,
        expires_at: datetime
    ) -> ExchangeOffer:
        """Создать предложение обмена"""
        
        # Проверить, что у создателя есть capacity продать
        capacity = await self.check_sell_capacity(
            creator_pid, sell_equivalent, sell_amount
        )
        if not capacity.sufficient:
            raise InsufficientCapacity()
        
        offer = ExchangeOffer(
            creator_pid=creator_pid,
            sell_equivalent=sell_equivalent,
            sell_amount=sell_amount,
            buy_equivalent=buy_equivalent,
            buy_amount=buy_amount,
            price=buy_amount / sell_amount,
            expires_at=expires_at
        )
        
        # Попробовать сразу найти match
        matches = await self.find_matches(offer)
        if matches:
            await self.execute_matches(offer, matches)
        
        return await self.save_offer(offer)
    
    async def execute_match(
        self,
        offer_a: ExchangeOffer,
        offer_b: ExchangeOffer,
        amount: Decimal
    ) -> ExchangeTransaction:
        """
        Атомарно исполнить обмен между двумя офферами.
        
        Создаёт две связанные PAYMENT транзакции:
        1. A → B в sell_equivalent A
        2. B → A в sell_equivalent B (= buy_equivalent A)
        """
        
        # Рассчитать суммы
        amount_a_sells = amount
        amount_b_sells = amount * (offer_a.buy_amount / offer_a.sell_amount)
        
        # Атомарная транзакция обмена
        async with self.db.transaction():
            # Платёж 1: A продаёт
            tx1 = await self.payment_engine.create_payment(
                from_pid=offer_a.creator_pid,
                to_pid=offer_b.creator_pid,
                equivalent=offer_a.sell_equivalent,
                amount=amount_a_sells,
                description=f"Exchange: {offer_a.id}"
            )
            
            # Платёж 2: B продаёт (встречный)
            tx2 = await self.payment_engine.create_payment(
                from_pid=offer_b.creator_pid,
                to_pid=offer_a.creator_pid,
                equivalent=offer_b.sell_equivalent,
                amount=amount_b_sells,
                description=f"Exchange: {offer_b.id}"
            )
            
            # Обновить filled_amount
            offer_a.filled_amount += amount_a_sells
            offer_b.filled_amount += amount_b_sells
            
        return ExchangeTransaction(tx1=tx1, tx2=tx2)
```

### G. Защита от спама через TrustLines

> **Статус:** Future Extension. **Не входит в scope v0.1.**

TrustLines могут использоваться для фильтрации нежелательных коммуникаций.

#### G.1. Концепция

```
┌────────────────────────────────────────────────────────────┐
│            Фильтрация коммуникаций через доверие           │
├────────────────────────────────────────────────────────────┤
│                                                            │
│  Проблема: спам в сообщениях, запросах на TrustLine       │
│                                                            │
│  Решение: разрешать коммуникацию только от участников     │
│  в пределах N звеньев в сети доверия                      │
│                                                            │
│  Пример (N=2):                                            │
│  • Alice ← доверяет ← Bob ← доверяет ← Charlie            │
│  • Charlie может писать Alice (2 звена)                   │
│  • Dave (не связан) — не может                           │
│                                                            │
│  Дополнительно:                                           │
│  • "Стоимость" сообщения в единицах доверия              │
│  • Reputation-based filtering                             │
│                                                            │
└────────────────────────────────────────────────────────────┘
```

#### G.2. Политика коммуникаций

```python
class CommunicationPolicy:
    """Политика приёма сообщений участника"""
    
    # Максимальное расстояние в сети доверия
    max_trust_distance: int = 3  # Принимать от участников в 3 звеньях
    
    # Минимальный уровень репутации отправителя
    min_sender_reputation: int = 0
    
    # Whitelist (всегда принимать)
    whitelist: list[str] = []
    
    # Blacklist (никогда не принимать)
    blacklist: list[str] = []
    
    # Требовать "оплату" за сообщение
    require_message_fee: bool = False
    message_fee_equivalent: str | None = None
    message_fee_amount: Decimal | None = None

class SpamFilter:
    async def can_send_message(
        self,
        sender_pid: str,
        recipient_pid: str,
        message_type: str
    ) -> FilterResult:
        """Проверить, может ли отправитель связаться с получателем"""
        
        policy = await self.get_communication_policy(recipient_pid)
        
        # Проверить whitelist/blacklist
        if sender_pid in policy.blacklist:
            return FilterResult(allowed=False, reason="blacklisted")
        if sender_pid in policy.whitelist:
            return FilterResult(allowed=True)
        
        # Проверить расстояние в сети доверия
        distance = await self.calculate_trust_distance(sender_pid, recipient_pid)
        if distance > policy.max_trust_distance:
            return FilterResult(
                allowed=False, 
                reason=f"trust_distance {distance} > {policy.max_trust_distance}"
            )
        
        # Проверить репутацию
        reputation = await self.get_reputation_score(sender_pid)
        if reputation < policy.min_sender_reputation:
            return FilterResult(
                allowed=False,
                reason=f"reputation {reputation} < {policy.min_sender_reputation}"
            )
        
        return FilterResult(allowed=True)
    
    async def calculate_trust_distance(
        self,
        from_pid: str,
        to_pid: str
    ) -> int:
        """
        Расстояние в графе доверия (BFS).
        
        Возвращает минимальное количество звеньев TrustLine.
        """
        if from_pid == to_pid:
            return 0
        
        visited = {from_pid}
        queue = [(from_pid, 0)]
        
        while queue:
            current, distance = queue.pop(0)
            
            # Получить всех, кто доверяет current или кому доверяет current
            neighbors = await self.get_trust_neighbors(current)
            
            for neighbor in neighbors:
                if neighbor == to_pid:
                    return distance + 1
                
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, distance + 1))
        
        return float('inf')  # Не связаны
```

### H. Контрциклическая функция

> **Статус:** Концептуальное описание. Требует реального использования для валидации.

#### H.1. Теоретическая основа

Кредитные сети взаимного доверия (как WIR в Швейцарии) демонстрируют **контрциклическое поведение**:

```
┌────────────────────────────────────────────────────────────┐
│               Контрциклическая функция GEO                 │
├────────────────────────────────────────────────────────────┤
│                                                            │
│  ЭКОНОМИЧЕСКИЙ СПАД:                                      │
│  • Фиатные деньги в дефиците                             │
│  • Банки сокращают кредитование                          │
│  • Бизнесы не могут платить друг другу                   │
│                                                            │
│  GEO В ЭТОЙ СИТУАЦИИ:                                    │
│  • Взаимный кредит НЕ зависит от банков                  │
│  • Участники продолжают обмениваться через TrustLines    │
│  • Клиринг освобождает "застрявшие" долги               │
│  • Ликвидность сохраняется внутри сообщества            │
│                                                            │
│  РЕЗУЛЬТАТ:                                               │
│  • Когда обычная экономика сжимается — GEO расширяется  │
│  • Смягчение последствий кризиса для участников          │
│                                                            │
└────────────────────────────────────────────────────────────┘
```

#### H.2. Метрики контрциклического эффекта

```python
class ContracyclicalMetrics:
    """Метрики для отслеживания контрциклического эффекта"""
    
    async def calculate_metrics(
        self,
        period: DateRange
    ) -> ContracyclicalReport:
        """
        Рассчитать метрики контрциклического поведения.
        """
        return ContracyclicalReport(
            # Объём транзакций в GEO
            geo_transaction_volume=await self.sum_transactions(period),
            
            # Количество активных участников
            active_participants=await self.count_active(period),
            
            # Средняя загрузка TrustLines
            trust_line_utilization=await self.avg_utilization(period),
            
            # Объём клиринга (освобождённые долги)
            clearing_volume=await self.sum_clearings(period),
            
            # Velocity — скорость оборота
            velocity=await self.calculate_velocity(period),
            
            # Сравнение с внешними индикаторами
            correlation_with_gdp=await self.correlate_with_external(
                "gdp_growth", period
            ),
            correlation_with_unemployment=await self.correlate_with_external(
                "unemployment_rate", period
            )
        )
    
    async def detect_countercyclical_behavior(
        self,
        period: DateRange
    ) -> bool:
        """
        Определить, демонстрирует ли сеть контрциклическое поведение.
        
        True если:
        - Внешняя экономика сжимается (GDP↓, unemployment↑)
        - GEO активность растёт (volume↑, participants↑)
        """
        external = await self.get_external_indicators(period)
        internal = await self.calculate_metrics(period)
        
        economy_contracting = (
            external.gdp_growth < 0 or 
            external.unemployment_delta > 0
        )
        
        geo_expanding = (
            internal.transaction_volume_growth > 0 and
            internal.active_participants_growth > 0
        )
        
        return economy_contracting and geo_expanding
```

#### H.3. Стимулирование контрциклического эффекта

Для усиления контрциклической функции можно:

1. **Информировать участников** о роли GEO как альтернативы при кризисах
2. **Облегчить onboarding** в периоды экономического стресса
3. **Увеличить лимиты клиринга** при обнаружении спада
4. **Публиковать метрики** для демонстрации эффекта

---

## Связанные документы

- [00-overview.md](00-overview.md) — Обзор проекта
- [01-concepts.md](01-concepts.md) — Ключевые концепции
- [03-architecture.md](03-architecture.md) — Архитектура системы
- [04-api-reference.md](04-api-reference.md) — Справочник API
