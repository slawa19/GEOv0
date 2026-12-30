import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient

import app.core.integrity as integrity_module
import app.db.session as db_session_module
import app.core.maintenance_jobs as maintenance_jobs
import app.application as main_module
from app.main import app as development_app, create_development_app
import app.utils.background_jobs as background_jobs
from app.utils.background_jobs import background_jobs_degraded


def _test_app() -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(
            redis=None,
            _bg_stop_event=asyncio.Event(),
            _bg_tasks=[],
            background_jobs={},
        )
    )


@pytest.mark.asyncio
async def test_task_factory_failure_marks_job_degraded(caplog) -> None:
    app = _test_app()

    def broken_factory():
        raise RuntimeError("factory failed")

    with caplog.at_level(logging.ERROR):
        task = background_jobs._start_supervised_background_task(
            app,
            name="integrity",
            coroutine_factory=broken_factory,
        )

    assert task is None
    assert app.state.background_jobs["integrity"]["status"] == "failed"
    assert background_jobs_degraded(app) is True
    assert "background_job.start_failed name=integrity" in caplog.text


@pytest.mark.asyncio
async def test_task_creation_failure_marks_job_degraded(monkeypatch, caplog) -> None:
    app = _test_app()

    async def worker() -> None:
        await asyncio.sleep(0)

    def fail_create_task(coroutine, *, name):
        raise RuntimeError(f"cannot create {name}")

    monkeypatch.setattr(background_jobs.asyncio, "create_task", fail_create_task)

    with caplog.at_level(logging.ERROR):
        task = background_jobs._start_supervised_background_task(
            app,
            name="integrity",
            coroutine_factory=worker,
        )

    assert task is None
    assert app.state.background_jobs["integrity"]["status"] == "failed"
    assert app.state.background_jobs["integrity"]["event"] == "start_failed"
    assert "background_job.start_failed name=integrity" in caplog.text


@pytest.mark.asyncio
async def test_unexpected_task_exception_is_observable(caplog) -> None:
    app = _test_app()

    async def fail_unexpectedly() -> None:
        raise RuntimeError("worker failed")

    with caplog.at_level(logging.ERROR):
        task = background_jobs._start_supervised_background_task(
            app,
            name="integrity",
            coroutine_factory=fail_unexpectedly,
        )
        assert task is not None
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)

    assert app.state.background_jobs["integrity"]["status"] == "failed"
    assert app.state.background_jobs["integrity"]["event"] == "unexpected_exit"
    assert "background_job.unexpected_exit name=integrity" in caplog.text


@pytest.mark.asyncio
async def test_shutdown_cancellation_is_not_reported_as_failure() -> None:
    app = _test_app()
    started = asyncio.Event()

    async def wait_forever() -> None:
        started.set()
        await asyncio.Event().wait()

    task = background_jobs._start_supervised_background_task(
        app,
        name="integrity",
        coroutine_factory=wait_forever,
    )
    assert task is not None
    await started.wait()

    app.state._bg_stop_event.set()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)

    assert app.state.background_jobs["integrity"]["status"] == "stopped"
    assert background_jobs_degraded(app) is False


@pytest.mark.asyncio
async def test_lifespan_stops_supervised_tasks_before_closing_resources(
    monkeypatch,
) -> None:
    import redis.asyncio as redis_asyncio

    import app.core.simulator.storage as simulator_storage_module
    import app.utils.security as security_module
    from app.core.simulator.runtime import runtime as simulator_runtime

    events: list[str] = []
    worker_started = asyncio.Event()

    class RedisSentinel:
        closed = False

        async def ping(self) -> None:
            events.append("redis_ping")

        async def config_get(self, name):
            return {name: "noeviction"}

        async def aclose(self) -> None:
            self.closed = True
            events.append("redis_close")

    class EngineSentinel:
        disposed = False

        async def dispose(self) -> None:
            self.disposed = True
            events.append("db_dispose")

    redis_sentinel = RedisSentinel()
    engine_sentinel = EngineSentinel()
    test_app = create_development_app()

    async def resource_using_worker() -> None:
        worker_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            events.append("task_cleanup")
            assert redis_sentinel.closed is False
            assert engine_sentinel.disposed is False

    def start_background_tasks(app) -> None:
        background_jobs._start_supervised_background_task(
            app,
            name="integrity",
            coroutine_factory=resource_using_worker,
        )

    async def runtime_shutdown() -> None:
        events.append("runtime_shutdown")

    def set_security_client(client) -> None:
        events.append("security_set" if client is not None else "security_clear")

    monkeypatch.setattr(main_module.settings, "REDIS_ENABLED", True)
    monkeypatch.setattr(main_module, "_start_configured_background_tasks", start_background_tasks)
    monkeypatch.setattr(main_module, "engine", engine_sentinel)
    monkeypatch.setattr(redis_asyncio, "from_url", lambda *args, **kwargs: redis_sentinel)
    monkeypatch.setattr(
        simulator_storage_module,
        "reconcile_stale_runs",
        AsyncMock(return_value=0),
    )
    monkeypatch.setattr(simulator_runtime, "shutdown", runtime_shutdown)
    monkeypatch.setattr(security_module, "set_redis_client", set_security_client)

    async with main_module.lifespan(test_app):
        await worker_started.wait()

    assert events.index("task_cleanup") < events.index("runtime_shutdown")
    assert events.index("task_cleanup") < events.index("redis_close")
    assert events.index("task_cleanup") < events.index("security_clear")
    assert events.index("task_cleanup") < events.index("db_dispose")
    assert test_app.state.background_jobs["integrity"] == {
        "status": "stopped",
        "event": "cancelled_for_shutdown",
    }


@pytest.mark.asyncio
async def test_clean_stop_is_not_reported_as_unexpected_exit() -> None:
    app = _test_app()

    async def stop_cleanly() -> None:
        await app.state._bg_stop_event.wait()

    task = background_jobs._start_supervised_background_task(
        app,
        name="integrity",
        coroutine_factory=stop_cleanly,
    )
    assert task is not None

    app.state._bg_stop_event.set()
    await task
    await asyncio.sleep(0)

    assert app.state.background_jobs["integrity"]["status"] == "stopped"
    assert app.state.background_jobs["integrity"]["event"] == "stopped"
    assert background_jobs_degraded(app) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["startup", "periodic"])
async def test_integrity_failure_degrades_and_later_success_recovers(
    monkeypatch,
    reason,
) -> None:
    app = _test_app()

    class SessionContext:
        async def __aenter__(self):
            # 047: the job bounds the checkpoint transaction's waits (`bound_the_waits`) before the checkpoints.
            return SimpleNamespace(execute=AsyncMock(return_value=None))

        async def __aexit__(self, exc_type, exc, traceback) -> None:
            return None

    monkeypatch.setattr(db_session_module, "AsyncSessionLocal", SessionContext)
    # The session above is a stand-in, so the reconciliation the job hosts after the checkpoints cannot run
    # on it. Since 024 `T2412.1` an error there fails the job (it was only logged), so this test - whose
    # subject is the checkpoints - gives the reconciliation a clean run of its own.
    import app.core.ledger.reconciliation as reconciliation_module

    monkeypatch.setattr(
        reconciliation_module,
        "run_scheduled_reconciliation",
        AsyncMock(return_value={"error": 0, "hold_errors": 0}),
    )
    compute = AsyncMock(side_effect=RuntimeError("checkpoint failed"))
    monkeypatch.setattr(
        integrity_module,
        "compute_and_store_integrity_checkpoints",
        compute,
    )

    completed = await maintenance_jobs._run_integrity_checkpoints_once(
        app,
        reason=reason,
    )

    assert completed is False
    assert app.state.background_jobs["integrity"]["status"] == "failed"
    assert background_jobs_degraded(app) is True

    compute.side_effect = None
    completed = await maintenance_jobs._run_integrity_checkpoints_once(
        app,
        reason=reason,
    )

    assert completed is True
    assert app.state.background_jobs["integrity"]["status"] == "running"
    assert background_jobs_degraded(app) is False


@pytest.mark.asyncio
async def test_root_and_versioned_health_report_background_degradation(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        development_app.state,
        "background_jobs",
        {"integrity": {"status": "failed", "event": "periodic_error"}},
        raising=False,
    )

    async with AsyncClient(app=development_app, base_url="http://test") as client:
        root_health = await client.get("/health")
        versioned_health = await client.get("/api/v1/health")
        root_liveness = await client.get("/healthz")
        versioned_liveness = await client.get("/api/v1/healthz")

    assert root_health.status_code == 503
    assert root_health.json()["status"] == "degraded"
    assert versioned_health.status_code == 503
    assert versioned_health.json()["status"] == "degraded"
    assert root_liveness.status_code == 200
    assert root_liveness.json() == {"status": "ok"}
    assert versioned_liveness.status_code == 200
    assert versioned_liveness.json() == {"status": "ok"}


# The payment recovery loop and `main._record_recovery_iteration` were removed by programme 019 stage 4
# (no payment is persisted in an intermediate state any more; migration 030). Its two tests went with it
# (manifest t1901, 5.2): per-iteration reporting and recovery are held generically by
# `test_integrity_failure_degrades_and_later_success_recovers`, and cancellation-is-not-failure by
# `test_shutdown_cancellation_is_not_reported_as_failure`. The supervisor tests above used the name
# "recovery" only as a label; they now use "integrity", a job that exists.


@pytest.mark.asyncio
async def test_only_development_recovers_and_stops_simulator_runs(monkeypatch) -> None:
    from app.core.simulator.runtime import runtime
    from app.hub_app import app as core

    recover = AsyncMock(return_value=0)
    shutdown = AsyncMock()
    monkeypatch.setattr("app.core.simulator.storage.reconcile_stale_runs", recover)
    monkeypatch.setattr(runtime, "shutdown", shutdown)
    monkeypatch.setattr(main_module.settings, "REDIS_ENABLED", False)
    monkeypatch.setattr(main_module, "_start_configured_background_tasks", lambda app: None)
    monkeypatch.setattr(main_module, "engine", SimpleNamespace(dispose=AsyncMock()))

    async with core.router.lifespan_context(core):
        recover.assert_not_awaited()
    shutdown.assert_not_awaited()

    development = create_development_app()
    async with development.router.lifespan_context(development):
        recover.assert_awaited_once_with()
        shutdown.assert_not_awaited()
    shutdown.assert_awaited_once_with()
