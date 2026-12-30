# Запуск и границы deployment-поддержки

**Статус:** проверяемые entrypoints текущего репозитория. Этот документ не обещает
production-ready HA, backup/restore, zero-downtime upgrade, TLS termination или
оркестрацию кластера: таких подтверждённых контрактов в репозитории сейчас нет.

[Состав серверной поставки и команды сборки](../../delivery/README.md) описывают автономный GEO и совместную проверку с XLO.

## Локальный Windows stack

Выберите один лаунчер для одного checkout; их lifecycle не рассчитан на одновременное управление одним стеком.
Требуются Python 3.11 с зависимостями проекта, Node/npm для UI и доступный PostgreSQL.
Подготовка окружения — в [README](../../README.md) и [локальном PostgreSQL runbook](backend/postgres-local-portable.md).

| Лаунчер | Компоненты | Порты по умолчанию |
|---|---|---|
| `scripts/run_local.ps1` | Backend + Admin UI | `18000`, `5173` |
| `scripts/run_full_stack.ps1` | Backend + Admin UI + Simulator UI v2 (real) | `18000`, `5173`, `5176` |

```powershell
.\scripts\run_local.ps1 -Action start -DbSlug local
.\scripts\run_local.ps1 -Action status
.\scripts\run_local.ps1 -Action stop
```

Для полного стека используйте `run_full_stack.ps1` с теми же `-Action start|status|stop|restart`.
Параметры портов различаются: `run_local` принимает `-BackendPort` и `-UiPort`,
`run_full_stack` — `-BackendPort`, `-AdminUiPort`, `-SimulatorUiPort`.
Только `run_local` имеет `-AutoPorts`; без него занятый порт приводит к отказу.
Параллельным задачам нужны отдельные checkout, `DbSlug` и порты: один slug не изолирует ownership-файлы checkout.

Оба лаунчера используют профиль `ENV=dev` и собственную PostgreSQL-базу
`geov0_dev_<DbSlug>` на `127.0.0.1:5432`. Параметры подключения — `-PgHost`, `-PgPort`,
`-PgUser`, пароль — `GEO_DEV_PG_PASSWORD`; локальное умолчание пользователя/пароля — `geo`.
Они задают `DATABASE_URL` и `ADMIN_TOKEN` для backend и пишут UI `.env.local`.
`GEO_DEV_ADMIN_TOKEN` позволяет заменить локальный admin-токен. Это dev-entrypoints;
для staging/prod используйте явную deployment-конфигурацию.

Runtime-логи и versioned ownership metadata находятся под `.local-run/`.
Сервисы останавливаются только при совпадении repository identity, PID, start fingerprint
и listener порта. Чужой или неподтверждённый процесс вызывает отказ; legacy bare PID-файлы
не дают права его остановить. Не удаляйте metadata ради обхода конфликта: сначала выясните
владельца через `status`, логи и listener порта. Для перехода между лаунчерами остановите стек
тем entrypoint, который его запустил.

Mutating lifecycle `run_local`, `run_full_stack` и `run_real_simulator` защищён общим
repository-scoped OS mutex. Конкурентная команда отказывает. `run_local status` — read-only;
обычный stop полного стека проверяет владение всеми сервисами до первой остановки.
При startup failure лаунчер откатывает только доказанно свои процессы; ошибка rollback
выводится отдельно и не превращает неудачный старт в успех. После отказа проверьте `status`
и stderr-логи перед повторным запуском.

## Docker Compose

Базовый `docker-compose.yml` production-like: backend подключается к Postgres и
Redis и требует безопасные секреты. Для локальных dev-дефолтов подключайте overlay:

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

Compose создаёт persistent named volume `postgres_data`. Его удаление уничтожает
локальные данные и не является обычной командой остановки. Порты можно изменить
через `GEO_DB_PORT`, `GEO_REDIS_PORT` и `GEO_API_PORT`.

Перед запуском base Compose вне dev задайте как минимум безопасные значения
`JWT_SECRET`, `ADMIN_TOKEN`, `SIMULATOR_SESSION_SECRET` и допустимый
`SIMULATOR_CSRF_ORIGIN_ALLOWLIST`. Backend fail-fast guard отклоняет dev-заглушки
в `staging`/`prod`.

`ENV` — канонический ключ окружения. Поддерживаемый legacy `ENVIRONMENT`
участвует в проверке конфликта; неподдерживаемое значение legacy игнорируется при
явном `ENV`, но без `ENV` приводит к точной startup-ошибке конфигурации. Это
правило одинаково для process environment, `.env` и constructor input Pydantic.

Base Compose собирает канонический production-like образ из `docker/Dockerfile`:
он копирует приложение по явному allowlist. Dev overlay переключается на корневой
`Dockerfile` с `COPY . .` для reload; его context ограничивает `.dockerignore`, в
том числе для `.local-run`, `.venv`, любых `node_modules` и `*.db`. Blocking CI job
`dev-image-content` перед сборкой создаёт sentinel-файлы этих классов и проверяет
содержимое `/app` внутри готового образа. Зелёный source-policy тест без фактической
сборки не заменяет этот job.

`scripts/run_real_simulator.ps1` поднимает dev Compose и Simulator UI, имеет `start`,
`doctor`, `stop`. При старте допустимо только `-Community none` (умолчание):
`-Action seed` и выбранная community отказывают до изменения Compose. Сценарий реального
симулятора создаётся при старте run, а Compose-база `geov0` не является disposable seed target.
Этот лаунчер не управляет процессами `run_local`.

### Периодический клиринг (отдельный хаб)

Периодический раннер клиринга (программа 023) **выключен по умолчанию** — в dev/test и на стенде
симулятора. Развёртывание отдельного хаба включает его явно:

```powershell
$env:CLEARING_PERIODIC_ENABLED = "true"   # только отдельный хаб, не БД симулятора
# Для dev-профиля:
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

Base Compose передаёт переменную (`${CLEARING_PERIODIC_ENABLED:-false}`); dev overlay её не включает.
`ENV=prod` сам по себе клиринг не включает: продовое демо симулятора тоже бывает `prod`. Поддерживается
только база хаба без данных симулятора: при строке реального рана симулятора в базе или
`SIMULATOR_DB_ENABLED=false` каждый проход отказывает, отказ записывается фоновой задачей `clearing`,
и `/health` отвечает `degraded`. Пустая история ранов соответствия не доказывает (`cleanup-simulator`
удаляет раны, но не долги) — гарантия в раздельных базах хаба и симулятора.

### Сверка целостности

`app/core/maintenance_jobs.py` запускает checkpoints и сверку журнала долгов при старте,
затем по `INTEGRITY_CHECKPOINT_INTERVAL_SECONDS` (по умолчанию сутки). Неположительный
интервал нормализуется в 300 секунд; `INTEGRITY_CHECKPOINT_ENABLED=false` выключает и
обнаружение нарушений. Это не способ снять причину integrity hold.

Незавершённая попытка (ошибка, timeout, занятый Redis-lock) повторяется по recovery-расписанию,
а не через сутки. До завершения проверки job сообщает failed/pending, readiness — degraded.
При использовании Redis lock имеет TTL: `INTEGRITY_CHECKPOINT_LOCK_TTL_SECONDS > 0` задаёт его явно,
иначе используется 300 секунд. TTL не доказывает максимальную длительность сверки:
долгая попытка может пересечься с другим процессом. Без Redis каждый процесс ведёт цикл отдельно.

Сверка читает журнал и может нагружать БД; размер сохранённого превью находок не ограничивает
объём проверяемых данных. Диагностика удержаний и явное снятие после более позднего `PASSED` —
в [runbook целостности](runbook-integrity-hold.md).

**Ручной прогон — после правки базы, восстановления или удержания, не дожидаясь суток:**

```powershell
.\.venv\Scripts\python.exe scripts\reconcile_debts.py --all             # каждый эквивалент, активный или нет
.\.venv\Scripts\python.exe scripts\reconcile_debts.py --equivalent UAH  # повторяемый
docker compose exec app python scripts/reconcile_debts.py --all         # в Compose
```

Это та же сверка с той же реакцией (`FAILED` ставит удержание в той же транзакции, без повторного прогона, — fail-closed с
2026-10-19, 047 `T4704`; сохранённый `FAILED` без удержания удерживается без проверки; снимает удержание только
администратор), на базе из `DATABASE_URL`. Печатает по эквиваленту вердикт, `entries_read`, число находок,
`missing_evidence` и сами находки. Код выхода: `0` — все `PASSED`; `1` — есть `FAILED` или `UNVERIFIABLE`; `2` —
проверки не было (ошибка аргументов, неизвестный код, нет эквивалентов, база недоступна, ошибка сверки — такой
эквивалент печатается `NOT CHECKED`); `2` никогда не означает «всё хорошо». Если в тот же момент публикует свой
прогон хаб, последним сохранённым может остаться его вердикт — команда это печатает; при суточной каденции это
редкость.

### Сессии участников и Redis

Refresh-токен одноразовый, и каждый токен называет хранилище, которое будет знать о его использовании
(claim `rsm`); токен принимается, только если это хранилище — текущее (программа 029, F-029-31).

- **С Redis** (`REDIS_ENABLED=true`) отзыв использованных токенов и идентификатор хранилища (ключ
  `geo:refresh_store_id`) лежат в Redis; сессии переживают рестарт backend, все процессы backend делят
  одно хранилище.
- **Redis потерял всё** (пересоздан пустым, `FLUSHALL`): недействительны **все** refresh-токены,
  участники входят заново (challenge → login), использованные токены не оживают.
- **Redis потерял часть данных — гарантия одноразовости НЕ держится** (перекрёстное ревью S1 программы
  029, 2026-10-05). Загрузка более старого снимка RDB после сбоя, окно `appendfsync everysec` у AOF,
  переключение на отставшую реплику: идентификатор хранилища записан давно и переживает откат, а недавно
  записанный ключ отзыва `jwt:jti:revoked:*` теряется — использованный refresh может быть принят ещё раз
  в пределах окна потери. Сохранность данных Redis поэтому — **условие гарантии**, а не вопрос удобства;
  поставляемый Compose не задаёт Redis persistence policy и не объявляет named volume для Redis. Чем ограничен ущерб: операции с
  деньгами требуют подписи участника (платежи, операции с линиями доверия, `PATCH /participants/me`);
  один bearer-токен даёт чтения и `POST /clearing/auto`. Решение — строка `specs/BACKLOG.md`, получатель
  «перед мобильным приложением».
- **Redis обязан работать с `maxmemory-policy noeviction`** (значение Redis по умолчанию; поставляемый
  Compose `maxmemory` не задаёт). При политике с вытеснением запись об отзыве использованного токена
  (ключ с TTL) может быть вытеснена, а идентификатор хранилища останется — использованный refresh
  заработал бы снова. Backend при старте читает `CONFIG GET maxmemory-policy` и не стартует при любом
  другом значении. Если Redis не разрешает `CONFIG` (управляемый сервис), backend пишет одну запись
  уровня ERROR `lifespan.redis_eviction_policy_unverified` и стартует: соблюдение политики тогда
  гарантирует оператор. Проверка делается один раз при старте; смену политики на работающем Redis
  она не видит.
- **Без Redis** (значение по умолчанию) отзыв живёт в памяти процесса, и refresh-токен принимает только
  выпустивший его процесс: после каждого рестарта участник входит заново, когда истечёт access-токен.
  Сам access-токен рестартом не отзывается. Несколько процессов backend без Redis не поддерживаются:
  refresh, выпущенный одним процессом, другой отклонит.
- **Включение или выключение Redis** — один повторный вход для всех.
- Недоступный Redis при включённом `REDIS_ENABLED` — отказ (старт не проходит, запрос получает ошибку),
  а не молчаливый переход на память.

### Логирование

Приложение настраивает логирование само при старте: уровень — `LOG_LEVEL` (читается один раз, смена —
рестартом; неизвестное имя уровня останавливает старт), формат — время, уровень, имя логгера, сообщение,
в stderr. Если корневой логгер уже настроен (например, `uvicorn --log-config`), настройка приложения
не применяется (программа 029, F-029-3).

### Health и perimeter transport

- `/healthz` и `/api/v1/healthz` — liveness: HTTP 200, пока процесс отвечает.
- `/health` и `/api/v1/health` — readiness: `status: degraded` сопровождается
  HTTP 503. Оба Docker-образа используют этот путь в `HEALTHCHECK`; Docker
  помечает контейнер `unhealthy`, но сам по себе не обещает restart.
- `/health/db` и `/api/v1/health/db` публично сообщают только reachable/latency и
  не возвращают exception text или dialect. Полная диагностика доступна как
  `GET /api/v1/admin/health/db` только с `X-Admin-Token`.
- WebSocket-канала нет: `/api/v1/ws` удалён 2026-10-04 (программа 028, F-028-46).

## Миграции и данные

### Предусловие на свежей базе: ширина `alembic_version.version_num`

Alembic управляет схемой; применённые ревизии не переписываются. Вход
`migrations/env.py` сам создаёт/расширяет `alembic_version.version_num` до `VARCHAR(128)`
и фиксирует предусловие до выполнения ревизий. Отказ прерывает миграции; ручной DDL в обычном пути не нужен.
При явных `ENV` и PostgreSQL `DATABASE_URL` команда для подготовленной базы:

```powershell
.\.venv\Scripts\python.exe -m alembic -c migrations/alembic.ini upgrade head
```

Пока проект в разработке, базы прежних версий пересобираются по решению владельца
от 2026-10-19 ([решения и умолчания](09-decisions-and-defaults.md)). Для **собственной disposable
базы лаунчера** остановите стек и используйте один из вариантов:

```powershell
.\scripts\run_local.ps1 -Action reset-db -DbSlug local
# Альтернатива: пересоздать базу и запустить полный стек
.\scripts\run_full_stack.ps1 -ResetDb -DbSlug local
```

Reset удаляет данные `geov0_dev_<DbSlug>`, применяет миграции и исполняет seed-рецепт.
`scripts/dev_database.py` ограничивает сброс loopback-хостом и именем базы; при открытых
сеансах он отказывает, не завершает их принудительно. Перед сбросом проверьте slug, целевой
сервер и допустимость потери данных. При отказе readiness из-за расхождения journal/baseline
сначала сохраните evidence и разберите причину: reset уничтожает это доказательство.
Старые SQLite-файлы tooling не читает, не переносит и не удаляет.

Тестовый reset — другой механизм: `GEO_TEST_ALLOW_DB_RESET=1` применим только к проверенной
`geov0_test_*`, никогда к developer/production DB. Seed-рецепт не восстанавливает production-данные;
он работает с пустой disposable базой и отказывает для Compose-базы `geov0`.

### Ограничения перехода со старых версий

[Архив инструкций для старых установок](archive/migration-notes-028-031.md) сохраняет порядок остановки записи, пять шагов для 030 и диагностику ранних INJECT. Сверьте исходную ревизию до запуска миграций.

Следующие ограничения нужны, если требуется сохранить старую базу вместо пересборки.
Это не обещание online upgrade: остановите API, симулятор, клиринг, сидеры и прочих писателей,
дождитесь завершения транзакций, сохраните резервную копию и проверьте путь на её отдельной копии.

| Переход | Предусловие и отказ | Ограничение отката |
|---|---|---|
| `029_debt_journal_by_the_database` | Нет `debt_operations` в `OPEN`; новый код передаёт журнал триггерам и пишет `schema_version=2`. Смешанные писатели не поддерживаются. | Downgrade отказывает при любом конверте v2; после работы нового кода нужен restore предшествующей копии. |
| `030_payment_rows_are_terminal` | Старым кодом завершить все `PAYMENT` до `COMMITTED`/`ABORTED` и осушить `prepare_locks`; миграция проверяет оба условия и ничего не завершает сама. CHECK отвергает старую вставку `PAYMENT/NEW`. | Downgrade снимает CHECK под остановкой писателей; восстановление незавершённых платежей текущим кодом не поставляется. |
| `031_drop_prepare_locks` | Таблица резервов пуста; миграция блокирует её и отказывает при строках, затем удаляет. | Downgrade восстанавливает пустую схему, не прежние резервы. |

Точные preflight и downgrade принадлежат [ревизиям Alembic](../../migrations/versions/).
Старые команды `RECOVERY_ENABLED` и обращения к `prepare_locks` не применимы к текущей схеме.
Исторические некратные шагу эквивалента записи журнала могут дать `FAILED` после обновления;
погашение долга не меняет неизменяемый журнал. Не переписывайте журнал и не обнуляйте hold вручную —
используйте [runbook целостности](runbook-integrity-hold.md) и решение владельца данных.

## Проверка перед передачей

Минимальный локальный milestone:

```powershell
.\scripts\verify_local.ps1 -TaskSlug premerge_slice
```

Он включает PostgreSQL concurrency-тесты без `slow`, но не Playwright E2E,
`slow` и container smoke. Их запускают отдельно, когда изменён соответствующий контракт. Наличие
workflow-файла не означает, что опубликованный CI завершился успешно.

## Непокрытые production-обязанности

Подготовка к пилоту описана в [регламенте оператора хаба](backend/hub-operations.md). В нём разделены доступные проверки, требования 058 к инфраструктуре и критерии приёмки учения G11.

Владелец deployment обязан отдельно выбрать и проверить:

- secret management и rotation;
- TLS/reverse proxy и trusted network boundaries;
- Postgres backup, restore drill, retention и disaster recovery;
- monitoring/alerting и log retention;
- rollout/rollback, capacity и multi-replica semantics;
- эксплуатацию Redis и persistent volumes.

До появления исполнимых scripts, инфраструктурного кода и runtime evidence эти
пункты остаются целевыми требованиями, а не реализованными возможностями.
