# Документация GEO Hub

[Обзор с примером платежа](ru/00-overview.md) · [Первый запуск](../README.md#getting-started) · [План доработки документации](ru/documentation-plan.md)

## Выберите задачу

| Задача | С чего начать | Где проверить результат |
|---|---|---|
| Объяснить взаимный кредит сообществу | [Понятия](ru/01-concepts.md) и [сценарии](ru/08-test-scenarios.md) | [Симулятор](ru/simulator/README.md) и [описания сообществ](ru/seeds/README.md) |
| Подключить клиента | [Справочник API](ru/04-api-reference.md) и [протокол](ru/02-protocol-spec.md) | [OpenAPI](../api/openapi.yaml), [контрактные проверки](../tests/contract) |
| Разобрать платёж или клиринг | [Архитектура](ru/03-architecture.md) и [решения](ru/09-decisions-and-defaults.md) | [Backend](ru/backend/README.md) и [интеграционные сценарии](../tests/integration) |
| Подготовить окружение | [Развёртывание](ru/05-deployment.md) и [настройки](ru/config-reference.md) | [Запуск PostgreSQL](ru/backend/postgres-local-portable.md), [проверки](ru/10-testing-framework.md) |
| Выяснить причину блокировки операций | [Admin UI](ru/admin-ui/README.md) | [Порядок действий при integrity hold](ru/runbook-integrity-hold.md) |
| Спланировать изменение | [Программы и статус авторизации](../specs/README.md), [открытые вопросы](../specs/BACKLOG.md) | [Участие в проекте](ru/06-contributing.md), [правила документации](ru/documentation-rules.md) |

## Как читать материалы

Поддерживаемое дерево — `ru/`. Схемы запросов и ответов определяет OpenAPI, смысл операций — принятые решения и профильные документы. Для фактического поведения сверяйте реализацию, конкретный проверенный сценарий и его результат. При расхождении зафиксируйте наблюдение, согласованное поведение и предлагаемый вариант исправления.

[План для внешних клиентов](ru/documentation-plan.md) описывает пробелы и критерии приёмки. [PWA](ru/pwa/README.md) — проект приложения участника. Материалы `concept/` и [архив](ru/archive/2026-12-design.md) дают исторический контекст. Переводы EN и PL сохранены в теге `archive/docs-en-pl-frozen-2026`. Пример чтения — `git show archive/docs-en-pl-frozen-2026:docs/en/00-overview.md`.

Для автоматизации используйте [правила проекта](../AGENTS.md), [распределение работ](codex-orchestrator-rule.md) и [порядок внешнего ревью](external-review-runbook.md).
