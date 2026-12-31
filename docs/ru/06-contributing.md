# GEO Hub: Как вносить вклад

```text
Статус: Stable
Область: core
Последнее обновление: 2026-08-11
```

**Версия:** 0.1  
**Дата:** Ноябрь 2025

---

## Содержание

1. [Начало работы](#1-начало-работы)
2. [Структура проекта](#2-структура-проекта)
3. [Разработка](#3-разработка)
4. [Code Style](#4-code-style)
5. [Тестирование](#5-тестирование)
6. [Pull Request процесс](#6-pull-request-процесс)
7. [Архитектурные решения](#7-архитектурные-решения)
8. [Создание аддонов](#8-создание-аддонов)
9. [Документация](#9-документация)
10. [Сообщество](#10-сообщество)

---

## 1. Начало работы

### 1.1. Требования

- Python 3.11+ с Windows Python Launcher (`py`)
- PostgreSQL 16+ (для прод и для dev через Docker Compose)
- Redis 7+ (опционально; используется в текущем dev-стеке через Docker Compose)
- Git
- Docker + Docker Compose (рекомендуется)
- Node.js (только для Admin UI): см. `admin-ui/package.json` (требуется Node 20+)

### 1.2. Fork и клонирование

```bash
# Fork репозитория через GitHub UI

# Клонировать ваш fork
git clone https://github.com/YOUR_USERNAME/geo-hub.git
cd geo-hub

# Добавить upstream
git remote add upstream https://github.com/geo-protocol/geo-hub.git
```

### 1.3. Настройка окружения

Создайте окружение для canonical verifier из PowerShell:

```powershell
# Создать виртуальное окружение
py -m venv .venv

# Установить зависимости (runtime + dev)
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
```

### 1.4. Запуск через Docker

```bash
# Локальная разработка всегда использует base + dev overlay
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d db redis

# Применить миграции (через конфиг из репозитория)
# По умолчанию миграции применяются автоматически при старте контейнера приложения.
# При необходимости можно выполнить вручную:
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec app alembic -c migrations/alembic.ini upgrade head

# Запустить приложение
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

Запуск Admin UI (всегда обращается к backend Admin API; режима mock нет):

```bash
npm --prefix admin-ui install

# В PowerShell:
#   $env:VITE_API_BASE_URL = 'http://localhost:8000'   # Docker default
#   # Если вы меняли GEO_API_PORT (например 18000), используйте его здесь.
#   # Если запускаете локально через scripts/run_local.ps1, дефолт: http://127.0.0.1:18000

npm --prefix admin-ui run dev
```

### 1.5. Проверка установки

Запустите проверочные команды из PowerShell:

```powershell
# Запустить canonical backend gate
.\scripts\verify_local.ps1 -TaskSlug contributor_install -BackendOnly

# Проверить blocking Ruff scope (версия закреплена в requirements-dev.txt)
.\.venv\Scripts\python.exe -m ruff check app migrations --no-cache

# (опционально)
# mypy app/

# Открыть документацию (Swagger UI)
Start-Process http://localhost:8000/docs
# (или http://127.0.0.1:18000/docs при запуске через scripts/run_local.ps1)
```

---

## 2. Структура проекта

```
GEOv0/
├── app/
│   ├── __init__.py
│   ├── hub_app.py           # Точка входа GEO Core (поставка)
│   ├── main.py              # Точка входа разработки, Core и симулятор
│   ├── application.py       # Общая сборка приложения
│   ├── settings.py          # Настройки Core
│   ├── config.py            # Настройки разработки, Core и симулятор
│   │
│   ├── api/                 # HTTP endpoints
│   │   ├── router.py        # Главный роутер Core
│   │   ├── v1/              # Версия API
│   │   │   ├── auth.py
│   │   │   ├── participants.py
│   │   │   ├── trustlines.py
│   │   │   └── payments.py
│   │   │
│   │   └── v1/admin.py      # Admin API endpoints
│   │
│   ├── core/                # Бизнес-логика
│   │   ├── auth/
│   │   ├── participants/
│   │   ├── trustlines/
│   │   ├── payments/
│   │   ├── clearing/
│   │   ├── ledger/          # Книга и сверка
│   │   └── simulator/       # Симулятор, только разработка
│   │
│   ├── schemas/             # Pydantic схемы (API DTO)
│   │   ├── participant.py
│   │   ├── trustline.py
│   │   ├── balance.py
│   │   └── ...
│   │
│   ├── db/                  # База данных
│   │   ├── base.py
│   │   ├── session.py
│   │   └── models/          # SQLAlchemy модели
│   │
│   └── utils/               # Утилиты (security, validation, observability)
│
├── migrations/              # Alembic миграции
├── tests/                   # Тесты
├── admin-ui/                # Admin UI (Vue 3 + TypeScript + Vite)
├── simulator-ui/v2/         # Интерфейс симулятора
├── delivery/                # Сборка поставки
├── docs/                    # Документация
├── docker/                  # Docker файлы
│
├── requirements-core.txt    # Зависимости GEO Core
├── requirements-tools.txt   # Зависимости миграций и утилит
├── requirements.txt         # Полный набор разработки
├── requirements-dev.txt     # Backend dev deps (pinned)
└── README.md
```

### 2.1. Слои архитектуры

```
┌─────────────────────────────────────┐
│            API Layer                │  ← HTTP/WS handlers
│  (app/api/)                         │     Валидация, сериализация
├─────────────────────────────────────┤
│           Core Layer                │  ← Бизнес-логика
│  (app/core/)                        │     Services, Engines
├─────────────────────────────────────┤
│          Schemas Layer              │  ← Pydantic модели
│  (app/schemas/)                     │     DTO, схемы
├─────────────────────────────────────┤
│            DB Layer                 │  ← SQLAlchemy
│  (app/db/)                          │     ORM модели, сессии
└─────────────────────────────────────┘
```

---

## 3. Разработка

### 3.1. Создание новой ветки

```bash
# Синхронизировать с upstream
git fetch upstream
git checkout main
git merge upstream/main

# Создать feature branch
git checkout -b feature/my-feature
```

### 3.2. Именование веток

| Тип | Формат | Пример |
|-----|--------|--------|
| Feature | `feature/description` | `feature/multi-path-payments` |
| Bugfix | `fix/description` | `fix/routing-cycle-detection` |
| Docs | `docs/description` | `docs/api-examples` |
| Refactor | `refactor/description` | `refactor/payment-engine` |

### 3.3. Запуск в режиме разработки

```powershell
$env:ENV = "dev"

# Запустить с hot reload
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 18000

# Логирование в debug режиме
$env:DEBUG = "true"
$env:LOG_LEVEL = "DEBUG"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 18000
```

### 3.4. Работа с базой данных

```powershell
# Создать новую миграцию
.\.venv\Scripts\python.exe -m alembic -c migrations/alembic.ini revision --autogenerate -m "Add column X to table Y"

# Применить миграции
.\.venv\Scripts\python.exe -m alembic -c migrations/alembic.ini upgrade head

# Откатить последнюю миграцию
.\.venv\Scripts\python.exe -m alembic -c migrations/alembic.ini downgrade -1

# Просмотреть историю
.\.venv\Scripts\python.exe -m alembic -c migrations/alembic.ini history
```

Эти команды работают **только против PostgreSQL**: `migrations/env.py` отказывает на любом
другом URL, а приложение с программы 017 другого движка и не знает (`DATABASE_URL` — только
`postgresql+asyncpg`). Собственную базу лаунчера `geov0_dev_<DbSlug>` `scripts/run_local.ps1`
мигрирует сам.

На **свежей** PostgreSQL-базе первому `upgrade head` нужно предусловие — колонка
`alembic_version.version_num` шириной `VARCHAR(128)`, иначе переход 010 → 011 падает с
`StringDataRightTruncationError`. С 2026-09-21 (`T1701`) его выполняет сам `migrations/env.py`,
поэтому вручную делать ничего не нужно ни на одном из путей запуска. Подробности, история и SQL
для инструмента, обходящего вход миграций, — в
[`05-deployment.md`](05-deployment.md#предусловие-на-свежей-базе-ширина-alembic_versionversion_num).

---

## 4. Code Style

### 4.1. Python

Используем:
- **Ruff** — blocking CI-линтер для `app migrations` (замена flake8, isort, pyupgrade)
- **Black** — blocking CI-форматтер для `app` (с 2026-10-30; применённые миграции вне области)
- **mypy** — опционально (не закреплён в зависимостях репозитория)

```powershell
# Проверка
.\.venv\Scripts\python.exe -m ruff check app migrations --no-cache

# (опционально)
# mypy app/

# Автоисправление Ruff в blocking scope
.\.venv\Scripts\python.exe -m ruff check --fix app migrations

# Black — blocking для app/ (миграции исключены в pyproject)
.\.venv\Scripts\python.exe -m black --check app
```

### 4.2. Конфигурация (pyproject.toml)

```toml
[tool.ruff]
target-version = "py311"
line-length = 88

[tool.ruff.lint]
select = [
    "E",   # pycodestyle errors
    "W",   # pycodestyle warnings
    "F",   # pyflakes
    "I",   # isort
    "B",   # flake8-bugbear
    "C4",  # flake8-comprehensions
    "UP",  # pyupgrade
]

[tool.mypy]
python_version = "3.11"
strict = true
```

### 4.3. Правила написания кода

**Сервисы:**
```python
# app/core/payments/service.py

class PaymentService:
    """
    Исполнение платежей.
    
    Отвечает за:
    - Маршрутизацию и проверку ёмкости
    - Блокировки линий (money_boundary) и 1-TX запись через Book
    - Идемпотентность по tx_id
    """
    
    def __init__(
        self,
        db: AsyncSession,
        routing: RoutingService,
        event_bus: EventBus,
    ) -> None:
        self._db = db
        self._routing = routing
        self._events = event_bus
    
    async def create_payment(
        self,
        from_pid: str,
        to_pid: str,
        equivalent: str,
        amount: Decimal,
        *,
        max_hops: int = 4,
    ) -> Transaction:
        """
        Создать и исполнить платёж.
        
        Args:
            from_pid: PID плательщика
            to_pid: PID получателя
            equivalent: Код эквивалента
            amount: Сумма платежа
            max_hops: Максимальная длина пути
            
        Returns:
            Transaction с результатом
            
        Raises:
            InsufficientCapacity: Недостаточно ёмкости
            ParticipantNotFound: Участник не найден
        """
        # Реализация...
```

**Модели Pydantic:**
```python
# app/models/payment.py

class PaymentCreate(BaseModel):
    """Запрос на создание платежа."""
    
    to: str = Field(..., description="PID получателя")
    equivalent: str = Field(..., min_length=1, max_length=16)
    amount: Decimal = Field(..., gt=0, decimal_places=8)
    description: str | None = Field(None, max_length=500)
    
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "to": "5HueCGU8rMjx...",
                "equivalent": "UAH",
                "amount": "100.00",
                "description": "За услуги"
            }
        }
    )
```

**API endpoints:**
```python
# app/api/v1/payments.py

@router.post(
    "",
    response_model=PaymentResponse,
    status_code=201,
    summary="Создать платёж",
    responses={
        201: {"description": "Платёж успешно выполнен"},
        400: {"description": "Недостаточно ёмкости"},
        404: {"description": "Участник не найден"},
    },
)
async def create_payment(
    request: PaymentCreate,
    current_user: Annotated[Participant, Depends(get_current_user)],
    payment_service: Annotated[PaymentService, Depends(get_payment_service)],
) -> PaymentResponse:
    """
    Создать новый платёж.
    
    Находит маршруты через сеть доверия и атомарно исполняет платёж
    в одной транзакции PostgreSQL через Book.
    """
    tx = await payment_service.create_payment(
        from_pid=current_user.pid,
        to_pid=request.to,
        equivalent=request.equivalent,
        amount=request.amount,
    )
    return PaymentResponse.from_transaction(tx)
```

---

## 5. Тестирование

### 5.1. Структура тестов

```
tests/
├── conftest.py              # Общие fixtures
├── unit/                    # Unit тесты
│   ├── core/
│   │   ├── test_routing.py
│   │   ├── test_payments.py
│   │   └── test_clearing.py
│   └── models/
├── integration/             # Интеграционные тесты
│   ├── test_payment_flow.py
│   └── test_clearing_flow.py
└── e2e/                     # End-to-end тесты
    └── test_api.py
```

### 5.2. Запуск тестов

```powershell
# Backend tier по умолчанию: исключает slow и postgres
.\scripts\verify_local.ps1 -TaskSlug contributor_backend -BackendOnly

# Конкретный модуль через canonical selector
.\scripts\verify_local.ps1 -TaskSlug contributor_payments -BackendOnly `
  -BackendSelector tests/integration/test_payments_idempotency.py

# Явный slow milestone; postgres по-прежнему исключён
.\scripts\verify_local.ps1 -TaskSlug contributor_super_smoke -BackendOnly `
  -BackendSelector tests/integration/test_simulator_super_smoke.py -IncludeExpensive

# Coverage запускается отдельным debug-срезом только после canonical gate;
# прямой pytest не является документированным required path.
```

### 5.3. Fixtures

```python
# tests/conftest.py

@pytest.fixture
async def db_session():
    """Тестовая сессия БД с откатом."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    async with AsyncSession(engine) as session:
        yield session
        await session.rollback()

@pytest.fixture
def participant_factory(db_session):
    """Фабрика для создания участников."""
    async def _create(
        display_name: str = "Test User",
        **kwargs,
    ) -> Participant:
        p = Participant(
            pid=generate_pid(),
            public_key=generate_keypair()[0],
            display_name=display_name,
            **kwargs,
        )
        db_session.add(p)
        await db_session.flush()
        return p
    
    return _create
```

### 5.4. Примеры тестов

```python
# tests/unit/core/test_routing.py

class TestRoutingService:
    """Тесты маршрутизации."""
    
    async def test_find_direct_path(
        self,
        routing_service: RoutingService,
        alice: Participant,
        bob: Participant,
    ):
        """Находит прямой путь между участниками."""
        # Arrange
        await create_trust_line(alice, bob, limit=1000)
        
        # Act
        paths = await routing_service.find_paths(
            source=alice.pid,
            target=bob.pid,
            equivalent="UAH",
            amount=Decimal("100"),
        )
        
        # Assert
        assert len(paths) == 1
        assert paths[0].path == [alice.pid, bob.pid]
        assert paths[0].capacity >= Decimal("100")
    
    async def test_no_path_when_insufficient_trust(
        self,
        routing_service: RoutingService,
        alice: Participant,
        bob: Participant,
    ):
        """Не находит путь при недостаточном доверии."""
        # Arrange
        await create_trust_line(alice, bob, limit=50)
        
        # Act & Assert
        with pytest.raises(NoRouteFound):
            await routing_service.find_paths(
                source=alice.pid,
                target=bob.pid,
                equivalent="UAH",
                amount=Decimal("100"),
            )
```

---

## 6. Pull Request процесс

### 6.1. Подготовка PR

Запустите обязательные проверки из PowerShell:

```powershell
# Убедиться, что все проверки проходят
.\.venv\Scripts\python.exe -m ruff check app migrations --no-cache

# 1. Запустить Super Smoke (обязательно!)
.\scripts\verify_local.ps1 -TaskSlug contributor_pr_super_smoke -BackendOnly `
  -BackendSelector tests/integration/test_simulator_super_smoke.py -IncludeExpensive

# 2. Запустить canonical full gate
.\scripts\verify_local.ps1 -TaskSlug contributor_pr_full
```

Затем создайте commit в используемой оболочке:

```bash
# Commit с понятным сообщением
git commit -m "feat(payments): add multi-path routing support

- Implement light multi-path algorithm
- Add path splitting logic
- Update routing service interface

Closes #123"
```

### 6.2. Commit messages

Используем [Conventional Commits](https://www.conventionalcommits.org/):

```
<type>(<scope>): <description>

[optional body]

[optional footer]
```

**Типы:**
- `feat` — новая функциональность
- `fix` — исправление бага
- `docs` — документация
- `style` — форматирование
- `refactor` — рефакторинг
- `test` — тесты
- `chore` — прочее (зависимости, CI)

### 6.3. Checklist перед PR

- [ ] Код соответствует style guide
- [ ] Добавлены/обновлены тесты
- [ ] Все тесты проходят
- [ ] Обновлена документация (если нужно)
- [ ] Добавлены type hints
- [ ] Нет TODO/FIXME в коде
- [ ] PR описывает изменения

### 6.4. Code Review

После создания PR:
1. CI автоматически запустит проверки
2. Минимум 1 approve от maintainer'а
3. Все комментарии разрешены
4. Ветка актуальна с main

---

## 7. Архитектурные решения

### 7.1. ADR (Architecture Decision Records)

Для значимых решений создаём ADR в `docs/adr/`:

```markdown
<!-- Пример шаблона ADR (исторический шаблон; текущее ядро использует 1-TX через Book, см. specs/019) -->
# ADR-001: Выбор модели координации платежей

## Статус
Принято (исторический пример шаблона)

## Контекст
Нужен механизм координации платежей через несколько участников...

## Решение
(Исторический пример: в раннем MVP проектировался 2PC с координатором на hub'е; с программы 019 заменён атомарным 1-TX исполнением через `Book`.)

## Последствия
- Простая реализация
- Возможные блокировки при сбоях
- Нужен механизм таймаутов
```

### 7.2. Принципы дизайна

1. **Простота важнее универсальности**
   - Не добавлять абстракции "на будущее"
   - YAGNI (You Aren't Gonna Need It)

2. **Явное лучше неявного**
   - Никакой магии
   - Чёткие интерфейсы
   - Type hints везде

3. **Тестируемость по умолчанию**
   - Dependency injection
   - Маленькие, изолированные функции
   - Нет глобального состояния

4. **Fail fast**
   - Валидация на входе
   - Явные ошибки
   - Нет silent failures

---

## 8. Создание аддонов

### 8.1. Структура аддона

```
geo_addon_telegram/
├── __init__.py
├── addon.py           # Главный класс аддона
├── handlers.py        # Event handlers
├── routes.py          # Дополнительные API routes
├── config.py          # Конфигурация
└── pyproject.toml
```

### 8.2. Базовый класс

```python
# addon.py
from app.addons.base import AddonBase

class TelegramNotificationsAddon(AddonBase):
    """Telegram уведомления для GEO Hub."""
    
    name = "telegram_notifications"
    version = "1.0.0"
    
    async def on_load(self, app) -> None:
        """Инициализация при загрузке."""
        self.config = TelegramConfig.from_env()
        self.bot = TelegramBot(self.config.token)
        
    async def on_unload(self) -> None:
        """Очистка при выгрузке."""
        await self.bot.close()
    
    def register_hooks(self, event_bus) -> None:
        """Подписка на события."""
        event_bus.subscribe("payment.committed", self.on_payment)
        event_bus.subscribe("trustline.created", self.on_trustline)
    
    async def on_payment(self, event: PaymentEvent) -> None:
        """Отправить уведомление о платеже."""
        await self.bot.send_message(
            chat_id=self._get_chat_id(event.to_pid),
            text=f"💰 Получен платёж: {event.amount} {event.equivalent}",
        )
```

### 8.3. Регистрация в pyproject.toml

```toml
[project.entry-points."geo_hub.addons"]
telegram_notifications = "geo_addon_telegram.addon:TelegramNotificationsAddon"
```

### 8.4. Установка аддона

```bash
pip install geo-addon-telegram

# Или для разработки
pip install -e ./geo-addon-telegram
```

---

## 9. Документация

### 9.1. Структура документации

```
docs/
├── 00-overview.md         # Обзор проекта
├── 01-concepts.md         # Концепции
├── 02-protocol-spec.md    # Спецификация протокола
├── 03-architecture.md     # Архитектура
├── 04-api-reference.md    # API
├── 05-deployment.md       # Развёртывание
├── 06-contributing.md     # Этот файл
└── adr/                   # Architecture Decision Records
```

### 9.2. Docstrings

Используем Google style:

```python
def find_paths(
    self,
    source: str,
    target: str,
    amount: Decimal,
    *,
    max_hops: int = 4,
) -> list[PaymentPath]:
    """
    Найти пути для платежа.
    
    Использует BFS для поиска путей через граф доверия.
    Возвращает до 3 путей с достаточной ёмкостью.
    
    Args:
        source: PID источника
        target: PID назначения
        amount: Требуемая сумма
        max_hops: Максимальная длина пути (default: 4)
        
    Returns:
        Список найденных путей, отсортированных по ёмкости
        
    Raises:
        NoRouteFound: Нет пути с достаточной ёмкостью
        ParticipantNotFound: Участник не существует
        
    Example:
        >>> paths = await routing.find_paths("alice", "bob", Decimal("100"))
        >>> print(paths[0].path)
        ['alice', 'charlie', 'bob']
    """
```

### 9.3. API документация

Автоматически генерируется из:
- Pydantic моделей
- Docstrings endpoints
- OpenAPI decorators

---

## 10. Сообщество

### 10.1. Каналы связи

- **GitHub Issues** — баги и фичи
- **GitHub Discussions** — вопросы и идеи
- **Telegram** — @geo_protocol_dev

### 10.2. Как сообщить о баге

1. Проверить, нет ли уже такого issue
2. Создать issue с шаблоном:
   - Описание проблемы
   - Шаги для воспроизведения
   - Ожидаемое поведение
   - Фактическое поведение
   - Версия и окружение

### 10.3. Как предложить фичу

1. Создать Discussion с идеей
2. Обсудить с сообществом
3. Если одобрено — создать Issue
4. Реализовать (или ждать волонтёра)

### 10.4. Code of Conduct

Мы следуем [Contributor Covenant](https://www.contributor-covenant.org/).

Коротко:
- Уважайте друг друга
- Конструктивная критика
- Фокус на том, что лучше для проекта

---

## Связанные документы

- [00-overview.md](00-overview.md) — Обзор проекта
- [03-architecture.md](03-architecture.md) — Архитектура
- [05-deployment.md](05-deployment.md) — Развёртывание

---

**Спасибо за ваш вклад в GEO!** 🙏
