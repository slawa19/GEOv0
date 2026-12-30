# Конфигурация GEOv0

**Статус:** справочник текущей реализации. Актуальность проверяется по
[общим настройкам](../../app/settings.py) и точкам входа [Core и Tools](../../app/core_config.py) и
[Development](../../app/config.py). Переменные Compose дополнительно задаются в
[`docker-compose.yml`](../../docker-compose.yml) и
[`docker-compose.dev.yml`](../../docker-compose.dev.yml). В проекте нет активного
YAML-файла конфигурации приложения.

## Правила загрузки

- Backend читает переменные окружения и корневой `.env` через Pydantic Settings.
- Имена чувствительны к регистру; неизвестные ключи игнорируются.
- `ENV` обязателен и нормализуется в `dev`, `test`, `staging` или `prod`.
  `ENVIRONMENT` — только совместимый legacy-alias. При явном `ENV` конфликт с
  поддерживаемым значением legacy-alias останавливает запуск; неподдерживаемое
  legacy-значение игнорируется. Без `ENV` неподдерживаемый alias вызывает точную
  startup-ошибку конфигурации.
- `GEO_ENV` не является входом `Settings`. Поле `environment` в
  `/api/v1/health` возвращает уже разрешённый `settings.ENV`, поэтому не может
  расходиться с startup guard из-за позднего чтения process environment.
- Вне `dev`/`test` обязательны сильные `JWT_SECRET` и `ADMIN_TOKEN`. Сборка с симулятором
  дополнительно требует `SIMULATOR_SESSION_SECRET` и непустой `SIMULATOR_CSRF_ORIGIN_ALLOWLIST`
  с точными HTTP(S) origins. Core и Tools эти две настройки не читают.
- `DEBUG=true` допустим только в `dev`/`test` (054-C-8, 2026-10-30): в debug-режиме
  Starlette отдаёт клиенту трассировку исключения, поэтому в остальных средах
  startup guard завершает процесс ошибкой.

## База данных и локальное состояние

`DATABASE_URL` обязателен и принимается только со схемой `postgresql+asyncpg://`
(программа 017): без него или с другим драйвером приложение отказывает при старте
(`app/settings.py`). Умолчания нет. `scripts/run_local.ps1` и `scripts/run_full_stack.ps1`
выставляют URL собственной базы лаунчера `geov0_dev_<DbSlug>` на `127.0.0.1:5432`;
тестовый тир использует отдельное пространство `geov0_test_<TaskSlug>` (см. ниже).

Прежние SQLite-файлы (`.local-run/geov0.db`, корневой `./geov0.db`) — данные
пользователя: tooling их не читает, не переносит и не удаляет.

Команды `reset-db`/`-ResetDb` пересоздают только собственную базу лаунчера
`geov0_dev_<DbSlug>`: другое имя `scripts/dev_database.py` сбросить не даёт.
`.local-run/` остаётся ignored runtime root для прочего вывода, а не fixture.

В Compose приложение использует Postgres URL из `docker-compose.yml`. Настройки
пула `DB_POOL_PRE_PING`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`,
`DB_POOL_TIMEOUT_SECONDS`, `DB_POOL_RECYCLE_SECONDS` и
`DB_POSTGRES_ISOLATION_LEVEL` применимы к PostgreSQL — единственному движку.

`DB_POSTGRES_ISOLATION_LEVEL` принимает только `READ COMMITTED` (регистр и пробелы
нормализуются). Любой другой уровень, включая `SERIALIZABLE`, вызывает `RuntimeError`
при построении `Settings`. Денежные писатели блокируют линии затрагиваемых пар
`FOR UPDATE` и читают долги после ожидания блокировки; нужен свежий statement snapshot.
Этот контракт задают `app/settings.py::_require_read_committed_isolation` и
`app/core/money_boundary.py`. Старый deployment override `SERIALIZABLE` следует удалить
или заменить на `READ COMMITTED`.

## Группы backend-параметров

Точные типы и дефолты находятся рядом с использованием в `Settings`:

- инфраструктура: `DATABASE_URL`, `REDIS_URL`, `REDIS_ENABLED`, `LOG_LEVEL`,
  `DEBUG`;
- auth: `JWT_*`, `AUTH_CHALLENGE_EXPIRE_SECONDS`, `ADMIN_TOKEN`,
  `ADMIN_DEV_MODE`, `ADMIN_DEV_ALLOWLIST`;
- payments: `PREPARE_TIMEOUT_SECONDS`, `COMMIT_TIMEOUT_SECONDS`,
  `PAYMENT_TOTAL_TIMEOUT_SECONDS`, `COMMIT_RETRY_*`. С 2026-09-25 (программа 019,
  стадия 4) восстановления застрявших платежей нет: `PREPARE_LOCK_TTL_SECONDS` удалён тогда же, а
  инертные `RECOVERY_ENABLED`, `RECOVERY_INTERVAL_SECONDS`, `PAYMENT_TX_STUCK_TIMEOUT_SECONDS` —
  2026-10-07 вместе с экраном инцидентов (программа 032 S5); в `.env` они игнорируются;
- routing/balance: `ROUTING_*`, `MAX_FLOW_MAX_HOPS`,
  `BALANCE_SUMMARY_CACHE_TTL_SECONDS`;
- service controls: `RATE_LIMIT_*`, `METRICS_ENABLED`, `CLEARING_ENABLED`,
  `FEATURE_FLAGS_*`, `INTEGRITY_CHECKPOINT_*`, `CLEARING_PERIODIC_ENABLED`,
  `CLEARING_PERIODIC_INTERVAL_SECONDS`. Периодический клиринг (программа 023) по умолчанию выключен;
  его включает развёртывание **отдельного хаба** (`CLEARING_PERIODIC_ENABLED=true`, base Compose передаёт
  переменную с умолчанием `false`), из `ENV` он не выводится. Флаги мультипути делают ровно следующее
  (033 A, пункт 7): `FEATURE_FLAGS_MULTIPATH_ENABLED=false` ограничивает платёжную маршрутизацию одним путём,
  что равносильно `ROUTING_MAX_PATHS=1` (`app/core/payments/service.py`), и не влияет на `GET /payments/max-flow`;
  `FEATURE_FLAGS_FULL_MULTIPATH_ENABLED=true` лишь включает поле `paths` в ответе `GET /payments/max-flow`
  (`app/core/payments/router.py`) — алгоритм, `max_amount` и маршрутизацию платежей не меняет;
- `SIMULATOR_DB_ENABLED` сохранён и в Core для проверки изоляции базы. При значении `false`
  глобальный клиринг отказывает, поскольку историю запусков нельзя проверить;
- только в сборке с симулятором действуют `SIMULATOR_VIZ_QUANTILE_REFRESH_TICKS`,
  `SIMULATOR_SESSION_*`, `SIMULATOR_MAX_ACTIVE_RUNS_PER_OWNER`,
  `SIMULATOR_CSRF_ORIGIN_ALLOWLIST`, а с 2026-09-29 (024 `T2414.1`) и прежние прямые чтения
  окружения — `SIMULATOR_ACTIONS_ENABLE`, `SIMULATOR_SCENARIO_ALLOWLIST`, `SIMULATOR_REAL_*`,
  `SIMULATOR_SSE_*` и остальные ручки рантайма симулятора. Имена и дефолты прежние; пустое или
  нечисловое значение по-прежнему даёт дефолт, а не отказ старта. Новое: они читаются вместе с
  остальными настройками, в том числе из `.env`, один раз при старте процесса;
- simulator, публичное демо (044 стадия 2, 2026-10-18): `SIMULATOR_MAX_ACTIVE_RUNS` — общий предел активных
  прогонов процесса; в коде по умолчанию `1` (консервативно), `scripts/run_full_stack.ps1` и `docker-compose.dev.yml`
  ставят `10` как профиль публичного демо. Это не гарантия ёмкости другого окружения. При
  исчерпании `POST /simulator/runs` отвечает 409 `details.conflict_kind=global_active_limit` с
  `details.max_active_runs`, экран называет это число. `SIMULATOR_RUN_IDLE_STOP_SEC` (по умолчанию `600`, `0` —
  выключено): прогон без единого SSE-подписчика дольше этого срока останавливается собственным циклом
  (`stop_source=server`, `stop_reason=idle_no_subscribers`; данные и артефакты остаются); отсчёт — от ухода
  последнего подписчика или от входа прогона в `running` (создание, `resume`, `restart`), что позже; прогон на
  паузе без подписчика тоже останавливается. `SIMULATOR_MAX_RUN_RECORDS` ограничивает число записей прогонов в
  памяти: удаляются старейшие завершённые (`stopped` и, с 044 стадии 2, `error`), проход идёт при создании и при
  остановке прогона;
- версия для `/health`: `GEO_APP_VERSION`, при его отсутствии — `APP_VERSION`, иначе `dev`. Оговорка (§15-ревью
  `T2414`, `specs/BACKLOG.md`): имя `GEO_APP_VERSION` из `.env` побеждает `APP_VERSION` процессного окружения —
  задавайте версию одним именем в одном месте;
- Admin graph include limits: `ADMIN_GRAPH_INCLUDE_MAX_AUDIT_EVENTS`, `ADMIN_GRAPH_INCLUDE_MAX_TRANSACTIONS`
  (`ADMIN_GRAPH_INCLUDE_MAX_INCIDENTS` удалён 2026-10-07 вместе с коллекцией `incidents`, программа 032 S5).

In-memory fallback rate limiter хранит не более `10_000` bucket/host-записей
(`app/api/deps.py`, константа `_RATE_LIMIT_MAX_ENTRIES`). Это защитный внутренний
потолок, а не дополнительная environment-настройка: `RATE_LIMIT_*` по-прежнему
задают окно и число запросов. Для общего лимита нескольких replicas нужен Redis;
локальный fallback не является распределённым rate limiter.

Не переносите дефолты из этого документа в новый параллельный конфиг: изменение
контракта выполняется согласованно в классе настроек профиля, Compose/env-примере, тестах и
этом справочнике.

## Идентификация хаба, вход и CORS

| Настройка | Значение и область применения |
|---|---|
| `TRUSTED_PROXY_IPS` | IP-адреса или сети CIDR доверенных шлюзов через запятую. По умолчанию пусто. Шлюз заменяет входящий `X-Forwarded-For`. Для лимитов хаб разбирает цепочку справа налево до первого недоверенного адреса. Для прямого подключения заголовок игнорируется |
| `PRIVACY_REDACT_CLIENT_IP` | По умолчанию включено в staging/prod, выключено в dev/test. При включении аудит оставляет IP и User-Agent пустыми, а лимиты в памяти и Redis используют один суточный псевдоним адреса по UTC. При отключении в аудит попадает адрес непосредственного соединения (за шлюзом — адрес шлюза) и User-Agent. Сведения об устройстве исключены из аудита входа при любом значении |
| `HUB_ID` | Стабильный идентификатор по `^[a-z0-9][a-z0-9-]{2,62}$`. Обязателен в staging/prod, по умолчанию `hub-dev-local` в dev/test. Входит в сообщение для входа v2 |
| `HUB_DISPLAY_NAME` | Непустое отображаемое имя, по умолчанию `HUB_ID` |
| `HUB_LEDGER_EPOCH` | Целое от 1, по умолчанию 1. При возможной потере записей повысить вместе с ревизией паспорта |
| `HUB_ROOT_PUBKEY_B64`, `HUB_DESCRIPTOR_PATH` | Открытый ключ Ed25519 (32 байта в стандартном Base64) и путь к подписанному JSON-файлу. Задаются вместе. В staging/prod обязательны, в dev/test без обоих параметров `hub_descriptor=null` |
| `AUTH_ALLOW_LEGACY_RAW_CHALLENGE` | Разрешает вход v1 вместе с v2. По умолчанию `true` в dev/test и `false` в staging/prod. `auth_v2_required` в `/hub-info` имеет обратное значение |
| `CORS_PUBLIC_API_ORIGINS` | По умолчанию `*`. Для ограничения задайте точные HTTP(S) origins через запятую, например `https://client.example,https://app.example`. Не смешивайте список с `*`. Настройка действует на внешние браузерные запросы к публичным маршрутам без cookie. `GET /api/v1/hub-info` всегда доступен с любого origin. Локальные UI и `SIMULATOR_CSRF_ORIGIN_ALLOWLIST` настраиваются отдельно |

[Загрузчик](../../app/core/hub.py) читает файл при старте. Ожидаются `descriptor` и `root_sig_b64` (подпись из 64 байт в стандартном Base64). В подписанной части нужны `domain="geo-hub-descriptor-v1"`, совпадающие с настройками `hub_id` и `ledger_epoch`, целая `revision` от 1, `api_endpoints`, `issued_at` и `expires_at` в секундах Unix. На момент запуска `issued_at <= now + 300` и `expires_at > max(issued_at, now)`. Разрешены 1–8 различных HTTPS origins, в staging/prod минимум два разных имени хоста, без локальных и частных IP-литералов. Независимость провайдеров подтверждает оператор.

При ошибке проверки запуск прерывается. До истечения срока замените файл подписанной более высокой ревизией и перезапустите хаб. Закрытый ключ храните вне сервера. См. [проверку клиента](04-api-reference.md) и [регламент оператора](backend/hub-operations.md).

## Runtime-настройки Admin

**Current behavior.** `PATCH /admin/config` (единственный писатель с 2026-10-07: отдельный
`PATCH /admin/feature-flags` удалён программой 032, F-6, — флаги меняются как ключи конфигурации)
валидирует значения и изменяет объект настроек только в текущем backend-процессе.
В БД сохраняется audit-запись о действии, но не само новое значение. Поэтому
изменение не переживает restart и не синхронизируется между несколькими backend
replicas. Канонический перечень изменяемых ключей и валидация находятся в backend
schemas/routes, а REST wire shape — в
[`api/openapi.yaml`](../../api/openapi.yaml).

**Intended operational behavior.** После restart процесс снова читает значения из
deployment environment/`.env`; именно там следует задавать устойчивую конфигурацию.
Admin PATCH сейчас подходит только для временной настройки одного процесса, а
audit log подтверждает факт и причину изменения, не восстанавливает его значение.

## Тестовые overrides и артефакты

[`scripts/verify_local.ps1`](../../scripts/verify_local.ps1) по умолчанию назначает
уникальные для `TaskSlug`:

- `TEST_DATABASE_URL=postgresql+asyncpg://geo:geo@127.0.0.1:5432/geov0_test_<TaskSlug>`
  (если не задан; вместе с `GEO_TEST_ALLOW_DB_RESET=1` только для этого выведенного имени);
- pytest basetemp и cache;
- `GEO_TEST_ARTIFACT_ROOT=.local-run/test-runs/<TaskSlug>/artifacts`.

Состояние симулятора тестового процесса (артефакты ранов, загруженные сценарии) лежит под тем же корнем:
`tests/conftest.py` задаёт `SIMULATOR_STATE_DIR=<GEO_TEST_ARTIFACT_ROOT>/simulator` до импорта `app.config`
(034 S1c, 2026-10-08), у прямого pytest — `.local-run/test-runs/direct-pytest/artifacts/simulator`. Каталог
разработчика `.local-run/simulator` тесты не пишут. Настройка `SIMULATOR_STATE_DIR` доступна и вне тестов;
каталог обязан быть выделенным под симулятор — подробности в
[`simulator/backend/run-storage.md`](simulator/backend/run-storage.md), раздел 4.2.

Тир тестов идёт только на PostgreSQL (017, стадия 2c, 2026-09-23). Свою базу задавайте
явно и только после проверки URL включайте `GEO_TEST_ALLOW_DB_RESET=1`. Прямой pytest —
debug path: у него умолчания нет, `TEST_DATABASE_URL` обязателен.

## UI build-time параметры

Admin UI использует `VITE_API_BASE_URL` и `VITE_ADMIN_TOKEN` (режима mock и `VITE_API_MODE` у него
нет с 2026-10-07, 032 S4); локальный runner пишет `admin-ui/.env.local`. Playwright output можно изолировать через
`GEO_ADMIN_PLAYWRIGHT_OUTPUT_DIR`, `GEO_ADMIN_PLAYWRIGHT_REPORT_DIR` и
`GEO_SIMULATOR_PLAYWRIGHT_OUTPUT_DIR`; дефолты находятся под `.local-run/`.

`VITE_*` попадают в клиентскую сборку: `VITE_ADMIN_TOKEN` подходит для локального dev,
а не для доставки секретного токена публичным браузерам. После изменения build-time параметров UI пересобирается.

Секреты, `.env`, локальные БД, логи, PID, NDJSON и test output не являются
каноническими данными и не коммитятся.
