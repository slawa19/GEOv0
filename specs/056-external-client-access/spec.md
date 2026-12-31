# 056 — Доступ внешних клиентов к GEO Hub

- **Date:** 2026-12-30
- **Status:** Gate 2 пройден. [PR №390](https://github.com/slawa19/GEOv0/pull/390) проверен 30.12.2026. Стенд GEO-D2 поставлен локально.
- **Status authority:** [Решение владельца от 30.12.2026](../README.md#статус-авторизации).
- **Owner surface:** HTTP/auth/config: `app/api/deps.py`, `app/api/router.py`, `app/api/v1/{auth,participants,clearing}.py`, `app/core/auth/`, `app/core/participants/service.py`, `app/schemas/{auth,participant}.py`, `app/config.py`, `app/main.py`, `app/core/maintenance_jobs.py`; согласованные OpenAPI, behavioral tests и RU-документы. Денежное ядро read-only.
- **Context:** универсальный API участника одного хаба. 057 отдельно расширяет направление запроса max-flow; 058 владеет эксплуатацией адресов доступа и восстановлением. Здесь — публичные schema/config/startup проверки идентичности, там — provisioning и recovery.

## Problem

Внешнему клиенту нужны идентичность хаба до входа, привязанный к ней вход и browser-доступ к собственным операциям. Сейчас CORS допускает только локальные origins, login проверяет подпись одной строки challenge, а активный участник может читать чужие профили и запускать хаб-широкий клиринг. Одно расширение CORS откроет эти существующие полномочия внешнему браузеру.

Цель — публичный периметр участника без изменения модели взаимного кредита. Это задачи подключения, приватности и доступа. Денежная потеря не воспроизводилась; спецификация не объявляет дефект денежного ядра.

## Current / Intended / Optimal

### Current behavior — чтение рабочего дерева 2026-12-30

До подготовки выполнены status, последние 30 commits, история owner paths и reference scans. В дереве есть пользовательские изменения документации; они сохранены. Следующие выводы основаны на коде, runtime не запускался.

| Поверхность | Свежий факт |
|---|---|
| Discovery/CORS | `app/api/router.py:22` перечисляет routers без hub-info. `app/main.py:145` задаёт один CORS: localhost/127.0.0.1, credentials=true, любые headers/methods. |
| Login | `app/schemas/auth.py:22` не имеет версии. `app/core/auth/service.py:90` проверяет raw `challenge.encode("utf-8")`, без hub/domain. |
| Challenge | Генерация уже даёт 32 случайных bytes → unpadded base64url (`app/core/auth/service.py:40`). Подпись проверяется до атомарного `UPDATE ... used=false RETURNING` (`:98`). Expiry есть в SELECT (`:70`), но отсутствует в UPDATE (`:102`); DELETE expired выполняется в обоих hot paths (`:28`, `:65`). |
| Статусы | `_active_participant_from_token` уже отклоняет неactive с 403 (`app/api/deps.py:157`). Login/refresh читают участника без аналогичного guard (`app/core/auth/service.py:83`, `:146`). |
| Error code | `UnauthorizedException` сейчас HTTP401/E006 (`app/utils/exceptions.py:60`). Целевой login 401/E005 ниже — намеренное локальное изменение, а не текущий факт. |
| Чужие профили | List/search/`{pid:path}` требуют только participant JWT (`app/api/v1/participants.py:20`, `:43`, `:107`). `ParticipantProfile` допускает дополнительные поля (`app/schemas/participant.py:8`). |
| Регистрация | Обязательное имя и type `person|business|hub` наследуются из общей базы (`app/schemas/participant.py:16`). Подписываются эффективные name/type/public_key и optional profile (`app/core/participants/service.py:58`). |
| Глобальный клиринг | GET cycles и POST auto требуют participant JWT (`app/api/v1/clearing.py:76`, `:226`); действуют на весь эквивалент, имеют собственный simulator perimeter. |
| Собственные данные | Trustline list привязан к caller, detail скрыт от третьего лица через 404 (`app/api/v1/trustlines.py:72`, `:92`). Balance получает caller id (`app/api/v1/balance.py:24`, `:42`). Payment detail доступен инициатору/получателю, иначе 404 (`app/core/payments/read.py:64`). |
| Платежи | POST использует `PaymentService.pay` на собственных сессиях (`app/api/v1/payments.py:113`, `:149`). Повтор tx_id проверяет initiator/fingerprint (`app/core/payments/service.py:992`); detail возвращает сохранённые status, tx_id, from, to, equivalent и amount (`app/core/payments/read.py:49`). |
| Локальный Admin | `/integrity/summary` читается с X-Admin-Token (`admin-ui/src/api/realApi.ts:411`, writer `:248`; consumers `admin-ui/src/pages/DashboardPage.vue:124`, `admin-ui/src/pages/IntegrityPage.vue:143`). Public CORS только с participant headers сломает этот preflight. |

### Intended behavior — источники намерения

[OpenAPI](../../api/openapi.yaml):2062–2148 задаёт текущий auth, :2150/:2338 — participant reads, :5123 — signed registration. [API reference](../../docs/ru/04-api-reference.md):117–129 различает participant/admin/simulator dependencies, :152 требует одноразовый 32-byte challenge. Это текущие контракты, а не уже принятые изменения ниже.

[Реестр](../README.md), «Отложено решением владельца», фиксирует решение 2026-10-20 скрыть чужих участников от неадминов до не-демо применения. [Обзор](../../docs/ru/00-overview.md) и [протокол](../../docs/ru/02-protocol-spec.md):7 сохраняют попарные линии кредитор → должник и однохабовую транзакцию платежа. [Решения](../../docs/ru/09-decisions-and-defaults.md):404 закрепляют общий runner клиринга.

### Optimal target

Согласованно изменить auth/API schemas, dependencies, CORS и документацию. Использовать существующие Ed25519, canonical_json, active/admin checks и lifecycle фоновых задач. Новых доменных сущностей, таблиц, колонок, индексов, Alembic migrations — 0. CORS не заменяет серверную авторизацию.

## Proposed contract

### T-GEO-01 — идентичность хаба и discovery

Семь новых Settings:

| Параметр | Правило |
|---|---|
| HUB_ID | `^[a-z0-9][a-z0-9-]{2,62}$`; обязателен staging/prod, default `hub-dev-local` только dev/test. Стабилен для книги, не выводится из Host/URL шлюза. |
| HUB_DISPLAY_NAME | Optional непустое имя, default HUB_ID; в auth signature не входит. |
| HUB_LEDGER_EPOCH | Строгий integer ≥1, default 1; повышается оператором после recovery с возможной потерей хвоста по процедуре 058. |
| HUB_ROOT_PUBKEY_B64 | Канонический Base64 публичного Ed25519 ключа: 32 bytes/44 символа. Приватного корневого ключа на API-сервере нет. |
| HUB_DESCRIPTOR_PATH | Внешний JSON-файл `{descriptor, root_sig_b64}`, проверяемый на старте; не загрузка через API и не запись БД. |
| AUTH_ALLOW_LEGACY_RAW_CHALLENGE | Default true dev/test, false staging/prod. Явное включение — временная совместимость, видимая клиенту. |
| CORS_PUBLIC_API_ORIGINS | Default `*` либо список допустимых HTTP(S) origins с проверкой на старте существующей нормализацией; public credentials=false. |

Staging/prod **обязательно требуют обе** descriptor-настройки ROOT и PATH. Отсутствие обеих/одной и невалидный файл блокируют старт. Dev/test допускают обе либо ни одной; частичная конфигурация ошибочна. Это одно правило, без противоречивого «recommended» для production: публичное обещание проверенного descriptor не должно исчезать молча.

Descriptor содержит `domain="geo-hub-descriptor-v1"`, `hub_id`, `revision`, `ledger_epoch`, `api_endpoints`, `issued_at`, `expires_at`. Revision/epoch — строгие integer ≥1; timestamps — integer UTC seconds; при старте `issued_at <= now + 300` и `expires_at > max(issued_at, now)` согласно XLO 002 §7 и T-CORE-02. Подпись над `canonical_json(descriptor)` — канонический Base64 от 64 bytes. Проверяются domain, подпись, hub_id/epoch против Settings. Endpoints: 1..8 различных HTTPS origins без userinfo/query/fragment/непустого path; staging/prod требуют ≥2 различных hostname без literal loopback/private IP. Это синтаксическая проверка, не доказательство независимости провайдеров/DNS. Файл читается один раз при старте. Оператор контролирует `expires_at`, до истечения срока заменяет подписанный файл на следующую ревизию и перезапускает хаб по [058 §1](../058-hub-operations/spec.md). Клиент проверяет срок при использовании. Сервер не перечитывает файл в фоне.

GET `/api/v1/hub-info` без auth, с общим API rate limit и `Cache-Control: no-store`, возвращает `hub_id`, `display_name`, `api_version:"1"`, отсортированные активные коды `active_equivalents` из БД, `auth_v2_required = not AUTH_ALLOW_LEGACY_RAW_CHALLENGE`, `ledger_epoch`, `hub_descriptor:{descriptor,root_sig_b64}|null`. Null допустим только dev/test. Ошибка БД не превращается в 200 с пустым списком. Для этого discovery GET CORS всегда `*`, credentials=false.

Клиенту нужен независимый заранее закреплённый root key/HUB_ID: ключ, полученный из того же hub-info, не является независимым якорем доверия. Без истории приложение не доказывает межзапусковую монотонность revision/epoch или неизменность HUB_ID. Оператор повышает revision при смене endpoints/epoch; provisioning, pinning и recovery — 058. Descriptor не обнаруживает rollback книги без изменения epoch и не гарантирует RPO=0.

### T-GEO-03 — вход v2 и challenge lifecycle

Для незарегистрированного PID `POST /auth/challenge` сохраняет 404 E009 ([проверка участника](../../app/core/auth/service.py#L38), подтверждено на GEO-D). Клиент переходит к подписанной саморегистрации. Это отдельный случай от отказа в проверке подписи при входе.

Challenge сохраняет существующий формат: 32 CSPRNG bytes → 43 ASCII base64url символа, `^[A-Za-z0-9_-]{43}$`, без padding, существующий TTL. `LoginRequest` получает optional строгое `auth_version: Literal[1,2]`. Отсутствие означает legacy 1 только при разрешающем флаге. Для v2 подписываются точные bytes штатной функции:

```python
canonical_json({"domain": "geo-auth-v1", "hub_id": settings.HUB_ID, "challenge": challenge})
```

Legacy проверяет прежнюю UTF-8 строку. Fallback v2→v1 запрещён; hub_id берётся из Settings. Ключ участника, формат подписи, TokenPair, JWT TTL и refresh store/restart semantics сохраняются.

| Случай | Целевой ответ |
|---|---|
| Неверный формат challenge; legacy/нет версии при выключенном флаге | 400/E009 |
| Неизвестный PID при login, неизвестный/used/expired challenge; неверная подпись, включая другой hub/domain | 401/E005 |
| Найденный неactive участник при валидном login либо валидном refresh | 403/E006 |
| Неверный type/value auth_version, нарушенная структура | 422 стандартного envelope |
| Active, валидная подпись, успешный единственный claim | 200 TokenPair |

401/E005 вводится локально для отказа login с согласованным OpenAPI: единый отказ проверки входа, без раскрытия его внутренней причины. Глобальный UnauthorizedException, protected JWT и refresh error codes не меняются ради этой операции. Неactive проверяется до выдачи пары/расхода refresh claim; невалидная подпись/токен не обязаны раскрывать статус участника.

Подпись проверяется до claim. Условный UPDATE содержит id, used=false и expiry на момент claim: актуальное время SQL statement либо свежую отметку перед UPDATE, а не старую до ожидания. Ровно один конкурентный запрос получает RETURNING. Invalid signature не расходует challenge, отказ транзакции не оставляет частичный claim. Existing JWT routes сохраняют active dependency.

DELETE expired переносится из create_challenge/login в часовой auth cleanup через существующий supervised lifecycle и stop event `maintenance_jobs.py`: отдельная короткая DB transaction, только `expires_at <= now`, первый проход после старта, далее 3600 s после попытки. Ошибка откатывается и видна как failure job, следующая попытка по каденции; stop/cancellation штатно завершает loop. Новый scheduler/distributed lock не нужен: DELETE идемпотентен. Expiry проверяет login независимо от cleanup.

### T-GEO-04 — разрешения и саморегистрация

| Операции | Целевой доступ |
|---|---|
| POST participants/auth; GET hub-info; существующие public health | Без participant JWT; signature/validation/rate-limit сохраняются. |
| GET/PATCH participants/me; trustlines/payments/balance/equivalents | Bearer активного участника и прежняя предметная авторизация. Admin header не подменяет participant identity. |
| GET participants, participants/search, participants/{pid:path} | `deps.require_admin`; /me остаётся перед catch-all. |
| GET clearing/cycles, POST clearing/auto | `deps.require_admin`; прежние simulator 409 и runner checks сохраняются. |
| GET integrity/summary | Прежний `require_participant_or_admin`, не анонимный доступ. Остальные admin/integrity/simulator permissions сохраняются. |

В test/staging/prod и dev при ADMIN_DEV_MODE=false отсутствие/ошибка X-Admin-Token →403/E006, включая participant Bearer. Существующее явно включённое dev-only IP allowlist исключение (`app/api/deps.py:203`) сохраняется; безусловный запрет без header для такого dev не обещается.

Публичный registration type — person|business, default person; hub →422. Общая ParticipantBase/DB/read schemas и доверенное внутреннее создание hub сохраняются. Нельзя сузить общий read type. Shared caller `scripts/seed_recipe.py:552` требует проверки recipe types до смены request schema; доверенный seeding не получает публичный обходной параметр.

Имя можно опустить; явный null →422; строка — 1..255. При отсутствии имени оно **не входит в signed payload**, после derive PID и проверки подписи сохраняется `user-{pid[:6]}`. Переданное имя подписывается исходным. Эффективный type, включая default person, всегда подписан; public_key и optional non-null profile сохраняют прежние правила. Общий exclude_unset использовать нельзя: он удалит default type и сломает старые bytes. Старые person/business регистрации с явным именем сохраняют подпись, 201 и 409 дубля. Имя не уникально и не заменяет PID.

### T-GEO-02 — CORS по origin, route и методу

Один небольшой ASGI dispatcher выбирает политику существующего CORSMiddleware. Классификация по известным route+method, не по startswith; OPTIONS использует Access-Control-Request-Method. Неизвестная операция не получает public policy.

1. GET hub-info — всегда `*`, credentials=false.
2. Для остальных localhost/127.0.0.1 origins по прежнему regex имеют приоритет: прежний служебный credentials=true и headers. Это сохраняет локальные Admin/Simulator и X-Admin-Token на summary.
3. Для внешнего разрешённого origin — public credentials=false, headers `Authorization, Content-Type, X-Request-ID`, только операции ниже. При настройке `*` вернуть `Access-Control-Allow-Origin: *`, при списке — совпавший origin и `Vary: Origin`. X-Admin-Token/X-Simulator-Owner и cookie credentials не разрешаются.
4. Остальные операции остаются с localhost policy. Неподходящий external origin не получает CORS разрешение; это не запрет прямого CLI/HTTP.

| Public route с /api/v1 | Методы |
|---|---|
| auth/challenge, auth/login, auth/refresh | POST |
| participants | POST |
| participants/me | GET, PATCH |
| trustlines | GET, POST |
| trustlines/{id} | GET, PATCH, DELETE |
| payments | GET, POST |
| payments/{tx_id}, payments/capacity, payments/max-flow | GET |
| balance, balance/debts, equivalents, integrity/summary | GET |
| health, healthz, health/db | GET; также существующие root aliases |

GET participants/search/PID, clearing, остальные integrity, admin, simulator остаются служебными. OPTIONS не запускает предметный handler/JWT, фактический запрос проверяет штатную dependency. Разрешённый origin должен читать и success, и error envelope; ради одного preflight нельзя открыть служебные headers внешним origins.

В текущем [обработчике 500](../../app/main.py#L216) ответ E010 создаётся вне обычного CORS. Для разрешённого запроса к публичному маршруту, включая localhost и 127.0.0.1, применить ту же политику origin, маршрута и метода ко всем ответам, включая необработанный 500. Выставлять `Access-Control-Expose-Headers: X-Request-ID` на фактическом ответе, включая 2xx. Входящее разрешение заголовка при OPTIONS не даёт права читать его в ответе. Не расширять доступ к служебным маршрутам и заголовкам.

## Compatibility and call-sites

Изменения API намеренные: production legacy=false, admin-only справочник/global clearing, запрет hub self-registration, optional name и discovery. Сначала согласовать OpenAPI/examples и обновить helpers, затем включать новый deployment профиль. Legacy flag обеспечивает временный переход без доменной привязки v1. Смена флага не меняет книгу. Конкретная дата переключения — часть авторизации реализации.

Инвентаризация выполнена `git grep` и чтением callers: AuthService — `app/api/v1/auth.py:39/:51/:134` и service tests; active dependency — balance, clearing, equivalents, participants, payments, trustlines, а общая active chain также participant-or-admin и simulator actor. Их fallback/ownership не менять. Raw подписанты: `tests/conftest.py:913/:969`, `scripts/diagnose_simulator_sse.py:90`, `scripts/measure_payment_pool_usage.py:127` и API tests (`git grep -n 'auth/login' -- tests scripts`).

Registration — HTTP и recipe seeder; trusted insert — `app/core/simulator/real_scenario_seeder.py:312`, `app/core/simulator/inject_executor.py:555`. Admin UI использует admin participants, Simulator — actions participants-list (`simulator-ui/v2/src/api/simulatorApi.ts:307`), поэтому global participant справочник им не нужен. API clearing tests используют Bearer: передвинуть credentials на admin, сохранив реальные assertions runner/409. `app/openapi_postprocess.py:187/:226` выводит auth statuses из dependencies: сверить generated/canonical schema и security изменённых операций.

Внутренний adversarial-проход 2026-12-30 отдельно проверил list/search/PID и порядок /me, root health aliases, OPTIONS method, summary admin header, общую schema/seeder, direct HTTP мимо CORS, claim/status и отсутствие server-only history у descriptor. Ограничения отражены выше. Это чтение reachable paths и проверка проекта текста, не runtime/независимое ревью. Перед реализацией inventory повторяется на свежем дереве.

## Non-goals

- Правки Book/Debt/PaymentService/PaymentRouter/capacity/TrustLineService/ClearingService, money boundaries, retry, денежной семантики или aliases from/to.
- Новые доменные сущности/таблицы/миграции, федерация, межхабовый расчёт, reserve/hold, рейтинг/членство, participant UI/PWA и SDK.
- Proxy/IP/logging, backup/PITR, provisioning/перевыпуск descriptor и процедуры epoch — 058; направление max-flow — 057. Выдуманные исключительные сценарии не входят.

## Проверка на переусложнение — 2026-12-30, AGENTS §19.2

1. **Потеря:** внешний browser не получает API, активный participant читает чужой профиль/имеет global clearing authority; вход не связан с hub. Это реальные product/security paths. Денежной потери не измеряли; проекты репродьюсеров ниже не объявляются actual.
2. **Протокол:** обзор/протокол сохраняют ключ участника, попарное доверие и собственные signed операции. Новые bytes только для login; денежный canonical_json и runner не меняются.
3. **Противник:** внешний HTTP caller/participant без admin и подмена адреса относительно независимо pinned root. Внутрипроцессный код/оператор с доступом к книге этим не блокируются; честный bump epoch — обязанность оператора.
4. **Дешевле:** CORS allowlist не закрывает прямой HTTP; существующие dependencies дешевле ролей/ACL. HUB_ID разделяет login bytes, но не подтверждает сменные адреса относительно независимого ключа: descriptor нужен выбранному профилю 058. Таблица revision, новая identity и distributed cleanup lock не нужны.
5. **Цена:** 0 DB entities/migrations, 1 GET, 7 settings, 1 CORS dispatcher, 1 часовой job. Hub-info — 1 SELECT equivalents; status guards используют уже читаемого participant, дополнительных SELECT/UPDATE login/refresh не требуют. Cleanup удаляет по одному DELETE из двух hot paths. Оценка реализации 250–450 строк без tests/docs; runtime/tests ещё не измерены, числовой gate не выдумывается.
6. **Границы:** штатные подтверждённые HTTP paths и установленные ограничения доступа. Старое состояние схемы БД не репродьюсер; задачи на исключительные сценарии не вводятся. Зависимость 058 не разрешает рефакторинг денежных механизмов.

## Verification plan

План принят до разработки. Фактические наблюдения и границы прогона приведены в [результатах](#проверка-реализации).

| Проект selector | Падающий сценарий и positive/anti-vacuum |
|---|---|
| `tests/integration/test_p056_external_access.py` | JWT A читает list/search/PID B → target403 в test/dev-bypass-off (сейчас проходит dependency); admin читает непустой B, собственные GET/PATCH /me A работают. Global cycles/auto: participant403, admin прежний result, simulator stand прежний409; не прятать runner assertions за новым403. |
| `tests/integration/test_p056_auth_v2.py` | Для неизвестного PID с корректно оформленным запросом login→401/E005 (сейчас 401/E006). Первый вход проходит через challenge→404, регистрацию→201, challenge→200 и login v2→200. Valid v2→200, raw при legacy=false→400; сейчас версии нет. Transcript другого hub/domain→401/E005, корректный того же hub проходит. Реальный admin freeze: valid login/refresh suspended→403 без пары/claim; active controls→200. Остальные статусы через штатные transitions либо честный service test, не выдуманный endpoint. |
| `tests/integration/test_p056_registration.py` | Signed hub self-register→422, omitted name→201/user-prefix; сейчас обратное по schema. Старые person/business signed bytes и default person проходят; null→422; invalid signature не создаёт row; trusted hub read валиден. |
| `tests/integration/test_p056_hub_info.py` | Route→200/no-store с реальными active equivalents и auth flag; сейчас route отсутствует. Неактивный code исключён, активный сохранён; DB failure не маскируется пустым200. Valid startup проходит, missing/partial/bad descriptor staging/prod блокирует; dev без обеих возвращает null. |
| `tests/unit/test_p056_cors_policy.py` | Реальный ASGI preflight+actual external POST registration/login, GET/PATCH me, DELETE trustline получают CORS; сейчас внешний origin не разрешён. GET participants preflight, admin/clearing/simulator и external admin header не получают public разрешение; local summary с X-Admin-Token проходит. |

Дополнительные обязательные проверки:

- PostgreSQL barrier: два valid v2 login доходят до claim, ровно один TokenPair, повтор401. Сохранить подход `tests/integration/test_p029_s1_login_challenge_is_used_once_postgres.py`, без sleep. Invalid signature не расходует challenge; expiry между SELECT/claim через управляемое время/barrier→401/0 tokens. Это усиление срока, существующая single-use не объявляется новым механизмом.
- Cleanup удаляет expired, сохраняет живой challenge, который затем проходит login. Без cleanup hot path работает; SQL failure rollback/видимый job failure; stop/cancellation корректны. Отсутствие запуска не равно 0 удалённых.
- Config/startup проверяются реальным lifespan. При фиксированном времени, валидной подписи и сроке проверить допуск issued_at=now+300 и отказ для now+301. bad signature/domain/id/epoch/expiry/origins и partial config дают отказ без секретов/абсолютных путей. Межзапусковая монотонность/DNS/доступность шлюзов не объявляются проверенными сервером.
- Allowed public origin читает 400/401/403/422/429/500 envelope; missing/bad bearer остаётся отказом, public credentials=false. Local Admin summary — обязательный positive regression. В браузере с localhost и с разрешённого внешнего origin (отдельно для * и списка) прочитать JSON и `response.headers.get("X-Request-ID")` на 2xx, 4xx и принудительном необработанном 500 E010. Для E010 сверить значение с `error.request_id`. Для запрещённого origin и внешнего запроса к админке проверить отсутствие разрешения, включая ответы об ошибках.
- Денежная регрессия: отправитель и получатель сверяют status, tx_id, from, to, equivalent и точную сумму amount, третий участник получает 404; тот же signed tx_id возвращает тот же result, другая сумма→409 без нового долга. Decimal strings, amount representation, from/to и trustline counterparty authorization сохраняются. Refresh token-type/rotation/store/restart tests остаются.

Targeted canonical command **после создания selectors**:

```powershell
.\scripts\verify_local.ps1 -TaskSlug p056_access -BackendOnly -BackendSelector tests/integration/test_p056_external_access.py,tests/integration/test_p056_auth_v2.py,tests/integration/test_p056_registration.py,tests/integration/test_p056_hub_info.py,tests/unit/test_p056_cors_policy.py,tests/contract/test_openapi_contract.py
```

Дополнительно существующие selectors: `tests/integration/test_auth_refresh.py`, `test_auth_token_type_enforced.py`, `test_participants_uniqueness.py`, `test_participants_type_default.py`, `test_p029_s1_login_challenge_is_used_once_postgres.py`, `test_payment_idempotency_postgres.py`, `test_p035_a8_payment_read_side_answers_as_before.py`, `test_p044_t4406_global_clearing_routes_refuse_where_simulator_is_used.py`, `test_p054_C_denial_matrix.py`, `test_p054_E_statuses.py`. Перечень здесь продолжает integration directory; при запуске передать полные существующие paths. Обновить credentials/fixtures, не ослабляя assertions.

Milestone после последней правки: `scripts/verify_local.ps1 -TaskSlug p056_milestone` и применимый Admin/Simulator smoke по штатным entrypoints. В отчёте — selectors, collected count, exit code и открытые artifacts. CI только по конкретным jobs/SHA после отдельно авторизованного push.

**Запрещено:** подменять authorization CORS; оставлять alias обхода list/search/PID; ослаблять money tests ради нового403; открывать admin headers внешнему origin; править migrations/generated fixtures/денежное ядро; tests читать Markdown; объявлять self-reported descriptor доказательством pinning/rollback detection.

**Приёмка по [AGENTS §15](../../AGENTS.md).** Gate 1 — две независимые внешние проверки спецификации и сводка до кода. Gate 2 — две проверки одной реализации после тестов, включая совместимость, разграничение доступа и ошибки CORS. Ревью потребности XLO не входит в пару.

## Tasks

- [x] **T5600:** утвердить target, OpenAPI delta и границу 057/058; обновить реестр авторизации до реализации.
- [x] **T5601:** получить и открыть failing reproducers текущего кода с непустыми positive controls.
- [x] **T5602:** Settings/discovery/descriptor startup contract без DB migrations.
- [x] **T5603:** versioned login, active login/refresh, expiry claim, перенос cleanup; targeted gates.
- [x] **T5604:** admin dependencies, registration compatibility и trusted seed/read schemas.
- [x] **T5605:** route/method CORS, local Admin summary и Simulator regressions.
- [x] **T5606:** согласованные OpenAPI/generated schema/helpers/RU docs, regression/milestone.
- [x] **T5690:** внутренний разбор, Gate 2 и сводка решений, fresh gates и приёмка главной сессией. Доставка только авторизованной фазой.

## Changelog

30.12.2026. Решения Gate 1 приведены ниже, реализация и Gate 2 — в [отчёте](#проверка-реализации). До правки каталог вернул участнику `assert (200 == 403)`, регистрация без имени дала `assert 422 == 201`. Источник — `.local-run/access056-first.log`.

- **2026-12-30:** создан draft по текущим paths/истории и актуальным источникам. Выполнены read-only inventory и внутренний adversarial текста; реализация, tests/runtime, независимое review, CI и доставка не выполнялись.


### 30.12.2026 · GEO-S и GEO-R

[Общая проверка 056–058](../README.md#geo-r-30122026). Claude Fable 5.2 и Gemini Carbon Medium дали REVISE. Замечания сверены с исходниками и контрактами. После исправлений Claude проверил изменения и дал PASS.

| Замечание | Проверка | Решение |
|---|---|---|
| Обе модели. Первый вход и проверка платежа | На GEO-D неизвестный PID дал 404 E009. В read.py:49–56 и браузерном ответе есть шесть полей | Зафиксированы переход к регистрации, отдельный отказ login и сверка результата обеими сторонами |
| Gemini. Срок и CORS | XLO 002 T-CORE-02 задаёт допуск 300 с. Локально 200 без Expose-Headers и 500 E010 без Allow-Origin | Согласованы проверка времени при старте, режимы списка и звёздочки, проверки локальных и внешних origins |

## Проверка реализации

30.12.2026. [Испытания D и D2](../../docs/ru/04-api-reference.md#подключение-локального-клиента-xlo) и журнал обмена XLO §9. Тестовый HTTPS-хаб работал с одним локальным адресом в dev, собственным ключом проверки и отдельной книгой PostgreSQL. Оба варианта CORS проверены в Chromium на реальном приложении. Для E010 в изолированном процессе заменялся обработчик healthz. При разрешённом origin идентификаторы в ответе и заголовке совпали. При запрещённом origin браузер не прочитал ответ. Отсутствие Bearer даёт стандартный 401 с JSON и заголовком корреляции.

| Источник | Наблюдение и решение |
|---|---|
| Внутренний разбор | После preflight тест повторял только GET me. Исправлен на фактическую пару метод/путь, в том числе PATCH и DELETE. |
| Fable 5.2 High, PASS | Согласован тег Health в обеих схемах. Ветка nullable допускает только null по enum, меняющей смысл замены не требуется. Ошибки формата подписи уже преобразует verify_signature. Seed riverside-town-50 и браузерная админка проверены. Container smoke не запускался. |
| Gemini 4 Carbon Medium, PASS | Дефектов в штатных сценариях не указано. Упомянутые ограничения чтения diff проверены по исходникам, тестам авторизации и запуску сида. |

Оба внешних вызова завершились с кодом 0 на общем пакете кода SHA-256 `fb476bc5b213c3a58aba34120e35e0a3a5abcb13a21d6bfbed145299e4f99932`. Документация и взаимодействие с 057 включены в [отдельное итоговое ревью](../057-bidirectional-max-flow/spec.md#проверка-реализации). Профильный запуск из раздела Verification plan, все контракты, UI и Admin smoke завершились с кодом 0. Локальные журналы лежат в `.local-run/pg056/` (p056_access, contracts056e, ui056), `.local-run/admin056/`, `.local-run/cors056/` и `.local-run/geo-d2/`. Данные доступа и состояние стенда в Git не входят.

Штатный запуск `verify_local.ps1 -TaskSlug tool056 -ToolingOnly` по всем разделам прошёл с кодом 0. Отдельно выполнен код подписи из container-smoke с локальным каталогом вместо /out. Проверка подписанного файла для prod приняла оба адреса. Docker и Podman отсутствовали, монтирование и запуск контейнера не проверены.

**Проверка изоляции.** Приёмка полного набора выявила два расхождения окружения. Вместо 200 положительная проверка циклов получила 409 E008 `simulator_real_runs_in_database`. В отдельном запуске та же группа прошла. Теперь положительный случай использует чистый клон MODE_B, а отказ при наличии симулятора остался в T4406. Проверка двух анонимных владельцев получила `Origin 'http://localhost' not in CSRF allowlist` и `assert (403, 403) == (200, 200)`. Для неё установлен только origin тестового клиента на время проверки. Параметры приложения и локальная .env не менялись. Повторная проверка обеих групп вместе с T4406 и правами 056 завершилась с кодом 0 (`iso056057.txt`).

**Simulator UI.** При первом старте тест не дождался data-ready за 20 секунд. Повтор со штатными VITE_DEMO_FIXTURES и VITE_TEST_MODE на отдельно поднятом Vite прошёл. Живая проверка сначала получила `Expected: > 0`, `Received: 0` для tx.updated после 403 на создание запуска. В локальной .env разрешён другой порт. С явным SIMULATOR_CSRF_ORIGIN_ALLOWLIST для фактического адреса тестового сервера автозапуск и отрисовка платежа прошли. Команды `npm --prefix simulator-ui/v2 run test:e2e:smoke` и `npm --prefix simulator-ui/v2 run test:e2e:live` завершились с кодом 0. Логи sim.txt и live.txt в каталоге проверок.

Итог приёмки 056 и 057, включая результат CI и ограничение локального полного прогона, приведён в [общем отчёте](../057-bidirectional-max-flow/spec.md#итог-приёмки).
