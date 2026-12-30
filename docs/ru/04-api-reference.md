# GEO Hub: API Reference

```text
Статус: Stable
Область: core
Последнее обновление: 2026-12-30
```

**Версия:** 0.1  
**Дата:** Январь 2026

> Формы запросов, ответы и security сверяйте с [каноническим OpenAPI](../../api/openapi.yaml). Примеры ниже иллюстрируют структуру: PID/ID, подписи и timestamps заменяются реальными значениями. Для подписанных UPDATE/CLOSE `issued_at` должен быть текущим (окно 300 с назад / 30 с вперёд); фиксированная дата примера будет отвергнута. Не отправляйте placeholders как готовый запрос.

---

## Содержание

1. [Общая информация](#1-общая-информация)
2. [Аутентификация](#2-аутентификация)
3. [Участники](#3-участники)
4. [Линии доверия](#4-линии-доверия)
5. [Платежи](#5-платежи)
6. [Баланс](#6-баланс)
7. [Клиринг](#7-клиринг)
8. [Коды ошибок](#8-коды-ошибок)

---

## 1. Общая информация

### 1.1. Base URL

```
Production:  https://hub.example.com/api/v1
Development (Docker):       http://localhost:8000/api/v1
Development (local runner): http://127.0.0.1:18000/api/v1
```

#### Подключение локального клиента XLO

Для подключения запросите `GET /hub-info` по адресу оператора. Ответ без авторизации с `Cache-Control: no-store` содержит `hub_id`, `display_name`, `api_version="1"`, отсортированные коды `active_equivalents`, `auth_v2_required`, `ledger_epoch` и `hub_descriptor`. Версия входа не меняет префикс `/api/v1`.

В публичной установке заранее получите доверенные `hub_id` и открытый корневой ключ независимым каналом. Проверьте Ed25519-подпись `hub_descriptor.root_sig_b64` над каноническим JSON вложенного `descriptor`, домен `geo-hub-descriptor-v1`, совпадение ID и эпохи с ответом, срок действия, принадлежность адреса к `api_endpoints` и отсутствие отката `revision` или `ledger_epoch` относительно сохранённых значений. При переключении шлюза повторите проверку. Локально возможен `hub_descriptor=null`. См. [настройки](config-reference.md) и [регламент оператора](backend/hub-operations.md).

Для внешнего браузера `GET /hub-info` доступен с любого origin. Остальные открытые для CORS пары метод и путь определяет [app/api/cors.py](../../app/api/cors.py). Проверьте preflight с фактическим Origin и методом. Используйте `credentials: "omit"` и при необходимости заголовки `Authorization`, `Content-Type`, `X-Request-ID`. Разрешённому origin доступен заголовок ответа `X-Request-ID`, в том числе для ошибок E010. Локальные `localhost` и `127.0.0.1` сохраняют отдельный режим для служебных UI. Права HTTP-запросов проверяются независимо от CORS.

1. Клиент создаёт отдельную ключевую пару для каждого участника. При первой регистрации подписывает данные из §2.2 и получает PID через `POST /participants` (201). Приватный ключ остаётся у клиента. Для повторного входа используйте сохранённую пару и PID.
2. Запросите `POST /auth/challenge`, подпишите сообщение из §2.1 и выполните `POST /auth/login` с `auth_version=2`. С полученным Bearer-токеном сверьте PID через `GET /participants/me` и доступный эквивалент через `GET /equivalents`. После перезапуска тестового стенда при 401 заново войдите с новым challenge. В сценарии D оператор активировал только UAH с точностью 2.
3. В пробе GEO-D оба участника прошли вход и чтение данных (200). Для браузерной проверки XLO-D клиент создаёт собственную пару участников. Продавец открывает линию доверия покупателю с лимитом не менее 500 UAH (§4), покупатель проверяет ёмкость в сторону продавца и отправляет 500 UAH (§5). При потере ответа покупатель сначала запрашивает `GET /payments/{tx_id}`. Подтверждённый результат не требует повторной оплаты. Продавец независимо сверяет статус, идентификатор, участников, эквивалент и сумму.

**Браузерная проверка D и серверная сверка GEO-C, 30.12.2026.** На собранном клиенте XLO в Chromium получена ёмкость `500.00` UAH. Проверка имитировала потерю ответа после записи. Обе стороны прочитали COMMITTED, продавец прошёл семь проверок I04. Для проверки идемпотентности тест отдельно отправил копию исходного браузерного запроса с теми же байтами и `tx_id`. Ответ снова 200 COMMITTED. В PostgreSQL одна транзакция, одна запись журнала и прирост долга покупателя перед продавцом на 500 UAH. Этот результат относится к входу v1. Вход v2 проверен отдельно на GEO-D2.

**GEO-D2, 30.12.2026.** С локального HTTPS-адреса с отдельным именем хоста Chromium прочитал паспорт, проверил подпись по заранее переданному открытому ключу и выполнил вход v2. Использованы модули подписи, HTTP и проверки I04 из прототипа XLO и адаптер v2 в испытательном сценарии GEO. После потери первого ответа отправитель и получатель сверили платёж. Повтор тех же байтов вернул 200, подписанная другая сумма с тем же идентификатором — 409, чтение третьим участником — 404. В журнале долга одно изменение на 500 UAH. Публичные шлюзы и самостоятельный клиент v2 XLO этим прогоном не проверялись.

### 1.2. Формат запросов/ответов

- **Content-Type:** `application/json`
- **Кодировка:** UTF-8
- **Даты:** ISO 8601 (`2025-11-29T12:00:00Z`)
- **Денежные суммы:** десятичные строки без экспоненты. **Сумма состояния** (лимит, использовано, доступно, ёмкость, долг, баланс, итог клиринга в событии симулятора) пишется в шаге своего эквивалента — не меньше `precision` знаков (`"100.00"` при `precision = 2`) — одинаково в `/balance`, `/trustlines`, `/payments/capacity`, `/payments/max-flow`, в `details` отказа платежа и в Interact-маршрутах симулятора (029 `F-029-5`, 2026-10-05). **Записанная сумма операции** (`amount` платежа и `routes[].amount`) отдаётся так, как подписана и сохранена, и при повторе — та же строка. Исключения (масштаб 8): отчёт `POST /clearing/auto` (§7.2) и `details.remaining_v_edge` Interact-клиринга; Admin API (сохранённый масштаб; Admin UI форматирует сам); денежные ряды `total_debt` и `clearing_volume` в `GET /simulator/runs/{run_id}/metrics` — сохранённые измерения, одна форма для всех семи рядов. `scenario.stats.total_amount` в артефакте `events.ndjson` — отчёт об операции, пишется как посчитан; уже записанные артефакты не переформатируются.

### 1.3. Стандартный ответ

Канонический контракт ответов описан в [api/openapi.yaml](../../api/openapi.yaml).

В v0.1 большинство успешных ответов — **plain JSON** (без envelope вида `{success,data}`).

**Ошибка (единый формат):**
```json
{
  "error": {
    "code": "E001",
    "message": "Human readable message",
    "details": {"any": "payload"}
  }
}
```

Ошибки несут корреляционный `error.request_id` и заголовок `X-Request-ID`; сохраните ID для диагностики. Конкретный HTTP status и форма details зависят от операции. Валидация FastAPI обычно даёт 422, явная денежная/доменная валидация — 400; POST `/payments` валидирует тело на собственном пути и может вернуть 400.

### 1.4. Пагинация

В v0.1 используется простая пагинация через query параметры `page` и `per_page`.

Форма успешного ответа зависит от конкретного эндпоинта (см. OpenAPI). Например, list-эндпоинты
возвращают объект вида `{ "items": [...] }`.

**Query параметры:**
- `page` (default: 1)
- `per_page` (default: 20, max: 200)

### 1.5. Health endpoints

Эндпоинты здоровья доступны на корне приложения и также доступны под `/api/v1/*` в виде алиасов (для клиентов, которые используют API base URL).

- `GET /healthz` → `{ "status": "ok" }`
- `GET /health` → `{ "status": "ok" }`
- `GET /health/db` → проверка доступности БД
- `GET /api/v1/healthz` → `{ "status": "ok" }`
- `GET /api/v1/health` → `{ "status": "ok" }`
- `GET /api/v1/health/db` → проверка доступности БД

### 1.6. Корреляция запросов (`X-Request-ID`)

Сервер поддерживает корреляцию запросов через заголовок `X-Request-ID`:

- если клиент отправляет `X-Request-ID`, сервер **возвращает его обратно** (echo).
- если заголовка нет, сервер **генерирует** новый идентификатор и возвращает его.

Заголовок ответа `X-Request-ID` присутствует всегда и позволяет связать ошибки клиента с логами/аудитом на сервере.

С 2026-09-29 (024 `T2414.2`) тот же идентификатор несёт и тело ошибки в `ErrorEnvelope`: `error.request_id`
(`api/openapi.yaml`) — у ошибок `GeoException`, у ошибок валидации (422) и у необработанного исключения:
оно отвечает `500` с конвертом `E010` (без текста исключения) и тем же заголовком. **Не покрыто:** конверт
действий Interact Mode (`SimulatorActionError`), ошибки самого фреймворка (`{"detail": …}` — 404 маршрута,
405, 401 схемы безопасности), режим `DEBUG` (Starlette отдаёт свою страницу) и ответ, который уже начал
передаваться (поток). В лог приложение пишет одну запись `http.unhandled_error request_id=<id> …` с
трассировкой; Starlette после ответа пробрасывает исключение серверу ASGI, и тот может записать его ещё
раз. Запись не редактируется: `exc_info` несёт текст исключения и пути трассировки.

### 1.7. Эндпоинт метрик (`/metrics`)

Метрики Prometheus доступны на корне приложения:

- `GET /metrics` (text format)

Важно: `/metrics` **не** находится под `/api/v1`.

---

## 2. Аутентификация

Границы доступа определяются dependency операции, а не только префиксом URL:

| Поверхность | Авторизация |
|---|---|
| `GET /hub-info`, регистрация, `/auth/*`, public health | Без participant Bearer; общий rate limit действует на `/api/v1` |
| `GET` и `PATCH /participants/me`, equivalents, trustlines, payments, balance | Bearer активного участника |
| `GET /participants`, `GET /participants/search`, `GET /participants/{pid}`, `GET /clearing/cycles`, `POST /clearing/auto` | Административный доступ через `X-Admin-Token` |
| `/integrity/summary` | Bearer активного участника либо `X-Admin-Token` |
| Остальные `/integrity/*`, `/admin/*`, `/admin/health/db` | Admin dependency: `X-Admin-Token`; dev-only исключение ограничено настройками и IP allowlist |
| `/simulator/*` | Собственная actor/session авторизация и ownership по OpenAPI |

Simulator разрешает actor в порядке admin token, participant Bearer, подписанная cookie `geo_sim_sid`; иначе 401. `/simulator/session/ensure` выдаёт cookie, изменяющие cookie-auth запросы проверяют Origin. Admin может выбирать owner через `X-Simulator-Owner`. Знание run ID не заменяет проверку ownership. Interact actions используют собственные схемы и idempotency key, а не подписанное тело participant payment. Публичного `/ws` нет; simulator SSE имеет отдельный run/replay контракт.

Сводка целостности `/integrity/summary` читает сохранённую reconciliation/hold и состояние запуска, не выполняет проверку; отсутствие результата — warning. Admin `/integrity/status` выполняет проверки состояния и добавляет сохранённую reconciliation; `/integrity/checksum/{equivalent}` читает checkpoint. `POST /integrity/verify` с optional `equivalent` выполняет проверки состояния и пишет аудит, но не запускает reconciliation и не снимает hold. Снятие hold — отдельный `/admin/equivalents/{code}/integrity-hold/clear` со своим контрактом отказа.

### 2.1. Challenge-Response Flow

#### Шаг 1: Получить challenge

```http
POST /auth/challenge
Content-Type: application/json

{
  "pid": "5HueCGU8rMjxEXxiPuD5BDku..."
}
```

**Response:**
```json
{
  "challenge": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
  "expires_at": "2025-11-29T12:05:00Z"
}
```

Каждый запрос создаёт новый одноразовый challenge из 32 случайных байт, 43 символа base64url без padding. Срок действия задаёт `AUTH_CHALLENGE_EXPIRE_SECONDS` (по умолчанию 300 секунд). При входе срок по `expires_at` проверяется независимо от фонового удаления просроченных записей.

#### Шаг 2. Подписать и отправить

Для `auth_version=2` подпишите Ed25519 точные UTF-8 байты канонического JSON без пробелов и конечного перевода строки. Подставьте строку challenge без декодирования и проверенный `hub_id`. В запрос передайте подпись в Base64.

```json
{"challenge":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA","domain":"geo-auth-v1","hub_id":"hub-dev-local"}
```

```http
POST /auth/login
Content-Type: application/json

{
  "pid": "5HueCGU8rMjxEXxiPuD5BDku...",
  "auth_version": 2,
  "challenge": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
  "signature": "base64_encoded_ed25519_signature",
  "device_info": {
    "platform": "android",
    "app_version": "1.0.0"
  }
}
```

Поле `auth_version` принимает только целые 1 и 2. Пропуск означает 1 (подпись самой строки challenge), допускается только при `auth_v2_required=false`. Ошибка схемы даёт 422/E009, запрещённая версия 1 или некорректный формат challenge — 400/E009. Неверная подпись, истёкший либо использованный challenge дают 401/E005. Неверная подпись не расходует challenge. Из одновременных корректных попыток до истечения срока успешна только одна.

`device_info` опционален и фиксируется в `audit_log` при успешном login (best-effort).

**Response:**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIs...",
  "expires_in": 3600,
  "participant": {
    "pid": "5HueCGU8rMjxEXxiPuD5BDku...",
    "display_name": "Alice",
    "status": "active"
  }
}
```

### 2.2. Регистрация

```http
POST /participants
Content-Type: application/json

{
  "public_key": "base64_encoded_32_bytes",
  "display_name": "Alice",
  "type": "person",
  "profile": {
    "description": "Developer"
  },
  "signature": "base64_encoded_ed25519_signature"
}
```

Подпишите канонический JSON с `public_key` и `type` (`person` по умолчанию, также разрешён `business`). Добавьте `display_name`, если передаёте имя, и переданные поля объекта `profile`, если он задан. Поле `signature` в подпись не входит. При отсутствии имени хаб после проверки подписи назначает `user-` и первые шесть символов PID. Явные `null` и пустая строка для имени недопустимы.

**Response:**
```json
{
  "pid": "5HueCGU8rMjxEXxiPuD5BDku...",
  "display_name": "Alice",
  "status": "active",
  "created_at": "2025-11-29T12:00:00Z"
}
```

### 2.3. Обновление токена

```http
POST /auth/refresh
Content-Type: application/json

{
  "refresh_token": "eyJhbGciOiJIUzI1NiIs..."
}
```

Вход и обновление выдают пару токенов только активному участнику. При корректном подтверждении личности и ином статусе оба возвращают 403/E006. После успешного обновления сохраните новую пару вместо старой.

### 2.4. Использование токена

```http
GET /participants/me
Authorization: Bearer eyJhbGciOiJIUzI1NiIs...
```

---

## 3. Участники

### 3.1. Получить текущего участника

```http
GET /participants/me
Authorization: Bearer {token}
```

**Response:**
```json
{
  "pid": "5HueCGU8rMjxEXxiPuD5BDku...",
  "display_name": "Alice",
  "profile": {
    "type": "person",
    "description": "Developer"
  },
  "status": "active",
  "verification_level": 1,
  "created_at": "2025-11-29T12:00:00Z",
  "stats": {
    "per_equivalent": [
      {
        "equivalent": "HOUR",
        "total_incoming_trust": "40.00",
        "total_outgoing_trust": "10.00",
        "total_debt": "0.00",
        "total_credit": "5.00",
        "net_balance": "5.00"
      },
      {
        "equivalent": "UAH",
        "total_incoming_trust": "5000.00",
        "total_outgoing_trust": "3000.00",
        "total_debt": "500.00",
        "total_credit": "800.00",
        "net_balance": "300.00"
      }
    ]
  }
}
```

`stats.per_equivalent` — собственные показатели участника, **по одному элементу на эквивалент**, где у него есть активная линия доверия или долг (в любую сторону); порядок — по коду эквивалента. Сумм через эквиваленты нет: эквиваленты независимы (решение владельца В-3, 2026-10-04, программа 028 F-028-36). Суммы — десятичные строки с не меньшим, чем `precision` эквивалента, числом знаков; хранимая цифра не отбрасывается.

### 3.2. Обновить профиль

```http
PATCH /participants/me
Authorization: Bearer {token}
Content-Type: application/json

{
  "display_name": "Alice Smith",
  "profile": {
    "description": "Senior Developer"
  },
  "signature": "base64_signature_of_changes"
}
```

**`profile` (рекомендуемые ключи):**
- `type` — тип участника (например, `person`, `business`, `hub`)
- `description` — свободный текст-описание
- `contacts` — объект с контактами (например, `{ "email": "...", "telegram": "..." }`)

Дополнительные ключи могут присутствовать.

### 3.3. Получить участника по PID

```http
GET /participants/{pid}
X-Admin-Token: {admin_token}
```

**Response:**
```json
{
  "pid": "5HueCGU8rMjxEXxiPuD5BDku...",
  "display_name": "Bob",
  "profile": {
    "type": "person"
  },
  "status": "active",
  "verification_level": 2,
  "public_stats": {
    "total_incoming_trust": [
      { "equivalent": "UAH", "amount": "10000.00" }
    ],
    "member_since": "2025-01-15T00:00:00Z"
  }
}
```

`public_stats` раскрывает только входящее доверие (по эквивалентам, где есть активная входящая линия) и дату вступления; долг, кредит, исходящее доверие и нетто чужого участника публично не показываются (028 F-028-36).

### 3.4. Поиск участников

`GET /participants` и `GET /participants/search` требуют административного доступа.

```http
GET /participants/search?q=alice&type=person&limit=10
X-Admin-Token: {admin_token}
```

**Query параметры:**
- `q` — поисковый запрос (по имени)
- `type` — фильтр по типу (`person`, `business`, `hub`)
- `limit` — максимум результатов (default: 20)

---

## 4. Линии доверия

### 4.1. Создать линию доверия

```http
POST /trustlines
Authorization: Bearer {token}
Content-Type: application/json

{
  "to": "target_pid",
  "equivalent": "UAH",
  "limit": "1000.00",
  "policy": {
    "auto_clearing": true,
    "can_be_intermediate": true,
    "daily_limit": null
  },
  "signature": "base64_signature"
}
```

**Response:**
```json
{
  "id": "uuid",
  "from": "my_pid",
  "to": "target_pid",
  "equivalent": "UAH",
  "limit": "1000.00",
  "used": "0.00",
  "available": "1000.00",
  "policy": {
    "auto_clearing": true,
    "can_be_intermediate": true
  },
  "status": "active",
  "created_at": "2025-11-29T12:00:00Z"
}
```

### 4.2. Список линий доверия

```http
GET /trustlines?direction=outgoing&equivalent=UAH&status=active
Authorization: Bearer {token}
```

**Query параметры:**
- `direction` — `outgoing` (я даю) | `incoming` (мне дают) | `all`
- `equivalent` — фильтр по эквиваленту
- `status` — `active` | `closed`; если параметр пропущен, выбираются только `active`
- `page`, `per_page`

**Response:**
```json
{
  "items": [
    {
      "id": "uuid",
      "from": "my_pid",
      "to": "bob_pid",
      "to_display_name": "Bob",
      "equivalent": "UAH",
      "limit": "1000.00",
      "used": "300.00",
      "available": "700.00",
      "status": "active",
      "created_at": "2025-11-29T12:00:00Z",
      "updated_at": "2025-11-29T12:00:00Z"
    }
  ]
}
```

### 4.3. Получить линию по ID

```http
GET /trustlines/{id}
Authorization: Bearer {token}
```

### 4.4. Обновить линию

```http
PATCH /trustlines/{id}
Authorization: Bearer {token}
Content-Type: application/json

{
  "operation": "TRUST_LINE_UPDATE",
  "limit": "1500.00",
  "policy": {
    "daily_limit": "500.00"
  },
  "expected": {
    "limit": "1000.00",
    "policy": {},
    "status": "active",
    "close_requested_at": null
  },
  "issued_at": "2026-10-06T10:00:00.000000Z",
  "signature": "base64_signature"
}

```

Примечание (MVP): `policy.daily_limit` принимается и сохраняется как часть policy, но **не enforced** в платёжном критическом пути (informational only). Политика PATCH сливается на верхнем уровне; отсутствующее поле или `null` не очищает всю policy. Дробные денежные значения policy передавайте строками: canonical JSON отвергает float.

С 2026-10-06 (030 S5, F-030-13) подпись берётся над `operation`, `id` из пути, новыми `limit`/`policy`, `expected` — состоянием линии, как его отдал `GET /trustlines/{id}`, — и `issued_at` (окно 300 с назад / 30 с вперёд). Линия, отличная от `expected`, — `409` `TRUSTLINE_STATE_CHANGED` с `details.current`. Семантика — протокол §5.2; канон — `api/openapi.yaml` (`TrustLineUpdateRequest`, `TrustLineExpectedState`).

### 4.5. Закрыть линию

```http
DELETE /trustlines/{id}
Authorization: Bearer {token}

{
  "operation": "TRUST_LINE_CLOSE",
  "expected": {
    "limit": "1000.00",
    "policy": {},
    "status": "active",
    "close_requested_at": null
  },
  "issued_at": "2026-10-06T10:00:00.000000Z",
  "signature": "base64_signature"
}
```

**Требования:** подпись владельца над `operation`, `id`, `expected`, `issued_at` (030 S5; протокол §5.3). Долг не обязан быть нулевым: с 2026-10-02 (026 `T2603.1`) закрытие — запрос, лимит становится 0, линия закрывается, когда поддерживаемый долг доходит до 0.

---

У DELETE trustline ответ 200 содержит `status`, `message`, полную `trustline` с `close_requested_at`; это может быть ещё active-линия с запросом закрытия. Снижение лимита ниже долга разрешено и может дать отрицательное `available`: долг не списывается. Для подписанного PATCH/DELETE expected проверяется по заблокированной строке; повтор closed-линии даёт `TRUSTLINE_CLOSED`, а расхождение expected — `TRUSTLINE_STATE_CHANGED` с текущим состоянием. Новое доверие после закрытия создаёт новый ID.

## 5. Платежи

### 5.1. Проверить ёмкость

Назначение: проверить, может ли отправитель оплатить **конкретную сумму** `amount` адресату `to` в заданном `equivalent` (с учётом текущих лимитов trustlines, встречных долгов, политик и параметров маршрутизации; ответ не резервирует ёмкость).

```http
GET /payments/capacity?to={pid}&equivalent={code}&amount={amount}
Authorization: Bearer {token}
```

**Response:**
```json
{
  "can_pay": true,
  "max_amount": "500.00",
  "routes_count": 2,
  "estimated_hops": 3
}
```

### 5.2. Рассчитать максимум (max-flow)

Укажите `equivalent` и хотя бы один конец перевода. Пропущенный конец определяется по Bearer. Для участника A доступны оба направления.

| Запрос с токеном A | Оценка |
|---|---|
| `GET /payments/max-flow?to=B&equivalent=UAH` | A → B |
| `GET /payments/max-flow?from=B&equivalent=UAH` | B → A |

Можно указать оба PID. Чужая пара даёт 403 E006 до чтения графа. Отсутствие обоих параметров или перевод себе даёт 400 E009. Если пути нет, сумма равна нулю. Оценка не резервирует средства и не разрешает подписывать платёж за другого участника.

Например, B открыл A лимит 80 UAH. После платежа A → B на 12 UAH в изолированной паре остаётся 68 UAH в направлении A → B и 12 UAH в обратном направлении за счёт погашения долга. Для второго запроса при `FEATURE_FLAGS_FULL_MULTIPATH_ENABLED=false` ответ выглядит так.

```json
{
  "max_amount": "12.00",
  "paths": [],
  "bottlenecks": [],
  "algorithm": "Edmonds-Karp (BFS)",
  "computed_at": "2026-12-30T12:00:00+00:00"
}
```

На пилоте список маршрутов скрыт даже при положительной сумме. Включение флага разрешает выдачу путей с промежуточными PID. Поле `bottlenecks` пока всегда пустое.

### 5.3. Создать платёж

```http
POST /payments
Authorization: Bearer {token}
Content-Type: application/json

{
  "tx_id": "client-generated-unique-id",
  "to": "recipient_pid",
  "equivalent": "UAH",
  "amount": "100.00",
  "description": "За услуги",
  "constraints": {
    "max_hops": 4,
    "max_paths": 3,
    "avoid": ["pid_to_avoid"],
    "timeout_ms": 5000
  },
  "signature": "base64_signature"
}
```

**`tx_id` (обязательно):** уникальный идентификатор транзакции, генерируемый клиентом. Используется для идемпотентности и дедупликации (см. [Приложение E протокола](02-protocol-spec.md)).

- Повтор запроса с тем же `tx_id` и тем же payload → сервер возвращает тот же результат (идемпотентный ответ).
- Повтор с тем же `tx_id` и другим payload → `409 Conflict`.
- Формат: строка 1–64 символа, допустимые символы: `[A-Za-z0-9._:-]`.
- `tx_id` **включается в подпись** (canonical JSON payload).

**`constraints` (опционально):**
- `max_hops` — ограничение на число hops в маршруте
- `max_paths` — ограничение на количество альтернативных путей
- `timeout_ms` — бюджет времени на маршрутизацию/выполнение
- `avoid` — список PID, которых следует избегать при построении маршрутов

> **Deprecated:** заголовок `Idempotency-Key` принимается сервером, но **игнорируется**. Для идемпотентности используйте обязательное поле `tx_id` в теле запроса. `Idempotency-Key` будет удалён в будущей версии API.

**Response (success):**
```json
{
  "tx_id": "uuid",
  "status": "COMMITTED",
  "from": "my_pid",
  "to": "recipient_pid",
  "equivalent": "UAH",
  "amount": "100.00",
  "routes": [
    {
      "path": ["my_pid", "intermediate_pid", "recipient_pid"],
      "amount": "100.00"
    }
  ],
  "created_at": "2025-11-29T12:00:00Z",
  "committed_at": "2025-11-29T12:00:01Z"
}
```

**Response (failed):**
```json
{
  "tx_id": "uuid",
  "status": "ABORTED",
  "error": {
    "code": "E002",
    "message": "Insufficient capacity",
    "details": {
      "requested": "100.00",
      "available": "50.00"
    }
  }
}
```

При потере ответа платежа повторяйте тот же `tx_id` и canonical payload. Окончательный отказ после допуска сохраняется ABORTED; новая попытка после него требует нового ID. Исчерпание конфликтных повторов с `details.retryable=true` и неопределённый исход COMMIT не разрешают считать операцию окончательно отказанной и генерировать новый ID. POST-replay может вернуть HTTP 200 с сохранённым ABORTED: проверяйте `status`/`error`. Публичных payment prepare/commit/abort/cancel endpoints нет.

### 5.4. История платежей

```http
GET /payments?direction=all&equivalent=UAH&status=COMMITTED
Authorization: Bearer {token}
```

**Query параметры:**
- `direction` — `sent` | `received` | `all`
- `equivalent` — фильтр по эквиваленту
- `status` — `COMMITTED` | `ABORTED` | `all`
- `from_date`, `to_date` — диапазон дат
- `page`, `per_page`

### 5.5. Детали платежа

```http
GET /payments/{tx_id}
Authorization: Bearer {token}
```

---

## 6. Баланс

### 6.0. Эквиваленты (справочник)

Назначение: получить read-only список эквивалентов, известных данному Hub. Используется для автодополнения и валидации в клиентских приложениях.

```http
GET /equivalents
Authorization: Bearer {token}
```

**Response:**
```json
{
  "items": [
    {
      "code": "UAH",
      "symbol": "₴",
      "description": "Ukrainian hryvnia",
      "precision": 2,
      "metadata": {"country": "UA"},
      "is_active": true,
      "created_at": "2025-11-29T12:00:00Z",
      "updated_at": "2025-11-29T12:00:00Z"
    }
  ]
}
```

### 6.1. Общий баланс

```http
GET /balance
Authorization: Bearer {token}
```

**Response:**
```json
{
  "equivalents": [
    {
      "code": "UAH",
      "total_debt": "500.00",
      "total_credit": "800.00",
      "net_balance": "300.00",
      "available_to_spend": "1200.00",
      "available_to_receive": "2000.00"
    },
    {
      "code": "HOUR",
      "total_debt": "10.00",
      "total_credit": "5.00",
      "net_balance": "-5.00",
      "available_to_spend": "15.00",
      "available_to_receive": "20.00"
    }
  ]
}
```

### 6.2. Детализация долгов

```http
GET /balance/debts?equivalent=UAH&direction=all
Authorization: Bearer {token}
```

**Response:**
```json
{
  "outgoing": [
    {
      "creditor": "bob_pid",
      "creditor_name": "Bob",
      "equivalent": "UAH",
      "amount": "300.00"
    }
  ],
  "incoming": [
    {
      "debtor": "charlie_pid",
      "debtor_name": "Charlie",
      "equivalent": "UAH",
      "amount": "800.00"
    }
  ]
}
```

### 6.3. История изменений баланса

В MVP v0.1 отдельного endpoint `GET /balance/history` **нет**. Для истории/активности используйте `GET /payments` с фильтрами `equivalent`, `from_date`, `to_date`, `direction`.

---

## 7. Клиринг

Канонический контракт — в [api/openapi.yaml](../../api/openapi.yaml).

### 7.1. Список циклов долгов (по эквиваленту)

```http
GET /clearing/cycles?equivalent=UAH
X-Admin-Token: {admin_token}
```

Ответ — циклы плана потока, который вычислил бы проход `POST /clearing/auto` на этом снимке (декомпозиция
плана, а не перечень всех циклов графа). Сам проход может отказать — эквивалент неактивен или удержан, клиринг
выключен (см. `POST /clearing/auto`); диагностика при этом всё равно показывает план. `amount` ребра — сумма
долга на снимке, а не сумма гашения по циклу. `max_depth` **не принимается** — `422` (E009), как у
`POST /clearing/auto`. В каждом процессе сервера одновременно считается один диагностический план, и у фазы
планирования есть граница времени (выбранное значение, не гарантия производительности): запрос, заставший
чужой план в своём процессе или не уложившийся в границу, получает `503` (E007,
`details.reason` = `diagnostics_busy` | `diagnostics_timeout`, `details.retry_after_seconds`) и в очередь не
встаёт (программа 035, 2026-10-08). Где обнаружено использование симулятора, диагностика отказывает `409`
(E008) — как `POST /clearing/auto` (044 `T4406`, 2026-10-19).

**Response:**
```json
{
  "cycles": [
    [
      {"debt_id": "uuid", "debtor": "A", "creditor": "B", "amount": "10.00"},
      {"debt_id": "uuid", "debtor": "B", "creditor": "C", "amount": "10.00"},
      {"debt_id": "uuid", "debtor": "C", "creditor": "A", "amount": "10.00"}
    ]
  ]
}
```

### 7.2. Автоклиринг циклов (по эквиваленту)

```http
POST /clearing/auto?equivalent=UAH
X-Admin-Token: {admin_token}
```

Один ожидаемый проход общего раннера клиринга (программа 023): план потока на свежем снимке, исполнение
цикл за циклом. `max_depth` **не принимается**: присутствие ключа в любой форме — `422` (E009) до начала
прохода; диагностика `GET /clearing/cycles` отклоняет его так же. Проход действует на весь эквивалент, поэтому
где обнаружено использование симулятора (строка `simulator_runs` в базе или `SIMULATOR_DB_ENABLED = false`) он
отказывает `409` (E008, `details.reason = simulator_real_runs_in_database | simulator_persistence_disabled`) —
правило периодического раннера (044 `T4406`, 2026-10-19; `02-protocol-spec.md` §7.2). Нормативная схема —
`api/openapi.yaml`.

**Response (пример, полный проход):**
```json
{
  "equivalent": "UAH",
  "cleared_cycles": 1,
  "status": "complete",
  "reason": null,
  "v_edge": "6.00000000",
  "v_cyc": "2.00000000",
  "remaining_cycles": 0,
  "remaining_v_edge": "0.00000000",
  "committed": [
    {
      "occurrence_id": "…",
      "plan_id": "…",
      "ordinal": 0,
      "amount": "2.00000000",
      "edges": [{"debt_id": "…", "debtor_id": "…", "creditor_id": "…"}],
      "after_cancellation": false
    }
  ],
  "error": null
}
```

Суммы этого отчёта — масштаб 8 (решение Р3 программы 023), названное исключение из правила §1.2 о шаге эквивалента; значения кратны шагу.

`status: interrupted` — не полное погашение: причина в `reason` (`lease_lost`, `budget_exhausted`,
`replan_limit`, `operational_limit`, `error`), остаток — хвост последнего известного плана (`null`, если
плана не было). Ошибка после хотя бы одного закоммиченного вхождения (например, стоп оператора) —
`200` с `reason: error` и `error.code`; до первого коммита — прежний ответ (`409/E008` на стопе).

---

## 8. Коды ошибок

### 8.1. Таблица кодов

HTTP-статус может зависеть от контекста; таблица ниже отражает типичное сопоставление, используемое бэкендом.

| Код | HTTP | Описание |
|-----|------|----------|
| `E001` | 400 | Маршрут не найден (только отказ маршрутизации); с 2026-10-05 его же несёт отказ платежа с `details.reason: no_route` (раньше — `E002`) |
| `E002` | 400 | Недостаточная ёмкость для платежа |
| `E003` | 400 | Превышен лимит линии доверия |
| `E004` | 400 | Линия доверия не активна |
| `E005` | 400/401 | Неверная подпись (400), отказ в подтверждении входа по challenge (401) |
| `E006` | 401/403 | Не авторизован / Недостаточно прав |
| `E007` | 504/503 | Таймаут операции (504); `GET /clearing/cycles` не может ответить сейчас — диагностика занята или вышла за предел (503, `details.reason`, `details.retry_after_seconds`) |
| `E008` | 409 | Конфликт состояний |
| `E009` | 400/404/410/422/429 | Ошибка валидации: доменная (400) и схемы запроса (422) / Not found (с 2026-10-05, 029 `F-029-6`; раньше 404 нёс `E001`) / курсор `Last-Event-ID` SSE-потока не может быть воспроизведён (410) / Слишком много запросов |
| `E010` | 500/503 | Внутренняя ошибка (500); аналитика real-режима симулятора (`metrics`, `bottlenecks`) без измеренных данных (503). Текст `message` у `E010` всегда общий (`Internal server error`) — исходный текст пишется только в лог под `request_id`; причину 503 несёт `details.reason` |

Собственные отказы действий симулятора (`/simulator/runs/{run_id}/actions/*`) приходят плоским конвертом
`SimulatorActionError` со строковыми кодами (`RUN_NOT_FOUND`, `SEEDING_FAILED` и т. п.), а не кодами `E0xx` этой
таблицы. Ошибка схемы запроса на этих маршрутах — тоже плоский конверт: 400 `INVALID_REQUEST`
(`app/main.py`, обработчик `RequestValidationError`), а не 422. Обычный конверт `E006`/`E009` приходит от общих
зависимостей до обработчика: отказ в личности (`require_simulator_actor`; 422 `E009` — неверная передача
`X-Simulator-Owner`) и превышение лимита запросов (429 `E009`, `deps.rate_limit`).

### 8.2. Пример ошибки

```json
{
  "error": {
    "code": "E003",
    "message": "Trust line limit exceeded",
    "details": {
      "trust_line_id": "uuid",
      "limit": "1000.00",
      "current_used": "900.00",
      "requested": "200.00"
    }
  }
}
```

---

## OpenAPI Specification

Полная OpenAPI 3.0 спецификация доступна:
- JSON: `/openapi.json`
- YAML (в репозитории): `api/openapi.yaml`
- Swagger UI: `/docs`
- ReDoc: `/redoc`

---

## Связанные документы

- [00-overview.md](00-overview.md) — Обзор проекта
- [02-protocol-spec.md](02-protocol-spec.md) — Спецификация протокола
- [03-architecture.md](03-architecture.md) — Архитектура системы
