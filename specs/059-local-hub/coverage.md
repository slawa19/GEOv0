# L0 · соответствие проверок GEO

Источник для сводного отчёта XLO. Перечень проверок не означает успешного выполнения. Для результата нужны версия, имя теста и его фактический исход. В таблице пути относительно tests/integration, кроме явно заданных. Запуск полного набора GEO из корня — `scripts/verify_local.ps1 -TaskSlug fullgeo -BackendOnly -IncludeExpensive`. Для локального хаба — `bash docker/l1/run.sh test`.

| [Сценарий](../../docs/ru/08-test-scenarios.md) | Проверка | Что отличать |
|---|---|---|
| TS-01 | test_p056_registration.py | Регистрация человека, отказ создать хаб |
| TS-02 | test_p056_auth_v2.py, test_auth_token_type_enforced.py | Вход v2 и защищённые ресурсы |
| TS-03 | test_auth_refresh.py | Истечение, обновление и повтор |
| TS-04 | test_participants_search.py, test_p056_external_access.py | Поиск служебный, снаружи доступ закрыт |
| TS-05, TS-06, TS-08 | test_scenarios.py::test_trustlines_crud | Создание, изменение и закрытие свободной линии |
| TS-07 | test_trustline_negative_constraints.py | Лимит ниже использованного |
| TS-09 | test_p026_s3_close_request_postgres.py | Запрос закрытия при долге |
| TS-10 | test_balance_read_consistency_and_capacity.py | Ёмкость для переданной суммы |
| TS-11 | test_p057_bidirectional_max_flow.py | Оценка с каждой стороны |
| TS-12 | test_scenarios.py::test_direct_payment | Прямой платёж |
| TS-13 | test_payments_insufficient_capacity.py | Недостаточно ёмкости |
| TS-14 | test_payments_multipath.py | Два маршрута |
| TS-15, TS-21 | test_admin_routing_max_paths.py | Три маршрута, изменение ограничения с двух до трёх |
| TS-16 | test_admin_feature_flags_multipath.py | Переключение режима, метаданные max-flow |
| TS-17 | test_scenarios.py::test_clearing, docker/l1/verify_ledger.py | Ручное и периодическое исполнение различаются |
| TS-18 | test_clearing_max_depth_controls_long_cycles.py | Цикл из пяти участников |
| TS-19 | Будущая функция по [028, F-028-46](../028-backlog-rework/spec.md) | Канал payment.received удалён, не отмечать PASS и не заменять SSE симулятора |
| TS-20 | test_admin_freeze_participant.py, test_p028_e3_freeze_boundary_postgres.py | Заморозка и запрет операций |
| TS-22 | test_payments_idempotency.py, test_payment_idempotency_postgres.py | Повтор и единый эффект |
| TS-23 | test_concurrent_prepare_routes_bottleneck_postgres.py | Конкуренция за общий лимит |

| Группа XLO 001 | Источник доказательств |
|---|---|
| T-GEO-01 | test_p056_hub_info.py и проверка подписанной ревизии в passport.py |
| T-GEO-02 | tests/unit/test_p056_cors_policy.py и preflight на обоих шлюзах |
| T-GEO-03 | test_p056_auth_v2.py и подпись входа по hub_id |
| T-GEO-04 | test_p056_external_access.py, test_p056_registration.py и запрет служебных маршрутов |
| T-GEO-05 | test_p057_bidirectional_max_flow.py |
| T-GEO-06 | test_p058_client_address_rate_limit.py, test_p058_auth_audit_privacy.py и переключение шлюзов в run.sh |
| T-GEO-07 | recovery.sh, сверка и обе контрольные операции в verify_ledger.py, новая эпоха в passport.py. Клиентский переход на сверку и внешний архив учитываются отдельно |

Не суммировать группы с совпадающими исходами. Открытие линии и подтверждение платежа через интерфейс входят в совместную сделку I01–I08. Тесты API не доказывают её прохождения.
