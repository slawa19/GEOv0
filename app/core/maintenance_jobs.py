"""The hub's maintenance loops - auth cleanup, integrity checkpoints with debt reconciliation, and periodic clearing - and the
decision which of them this process starts. Moved from `app/main.py` unchanged (024 `T2414.2`); the supervisor
they run under is `app/utils/background_jobs.py`."""

from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI

from app.config import settings
from app.utils.background_jobs import (
    _record_background_job_event,
    _start_supervised_background_task,
    background_job_states as _background_job_states,
)

logger = logging.getLogger(__name__)


def _emit_integrity_metric(result: str) -> None:
    try:
        from app.utils.metrics import RECOVERY_EVENTS_TOTAL

        RECOVERY_EVENTS_TOTAL.labels(
            event="integrity_checkpoints",
            result=result,
        ).inc()
    except Exception:
        logger.debug(
            "integrity.checkpoints_metric_failed result=%s",
            result,
            exc_info=True,
        )


async def _run_debt_reconciliation_once(
    session_factory, *, reason: str
) -> tuple[bool, str | None]:
    """Programme 015 steps 5a and 5b: debt reconciliation, criteria (a) and (b) - detection of change made
    around the application, and of a recorded change that disagrees with its recorded intent.

    THE ONLY HOST in the application. Not `POST /integrity/verify`, which participants can call, and not the payment
    or clearing checkpoints, which run inside the money transaction. Outside it the operator runs the same entry point
    on demand (`scripts/reconcile_debts.py`, 047 `T4702`). It runs after the checkpoints - and since
    030 F-030-7 also after they failed - in fresh transactions of its own, and its result is its own row: it never enters a
    checkpoint's `checks`, `passed`, `status` or `alerts`, and never an audit row.

    Returns False on any ERROR - the run itself, an equivalent the verifier could not verify, or a FAILED
    whose hold reaction raised - and the caller then records the job as failed (024 `T2412.1`, R-024-4;
    until then the error was only logged and the job read `*_success`). An error still never becomes a
    result, and never turns the committed checkpoints into something else. A verdict (`FAILED`,
    `UNVERIFIABLE`) is not an error of the job. It reads every equivalent, active or not - the T1544
    operator stop is a refusal to MOVE money.

    030 `T3091`: also returns the equivalents whose verification erred, comma-joined - None when the run itself
    failed (or did not name them), so every equivalent's verdict is unknown.
    """

    from app.core.ledger.reconciliation import run_scheduled_reconciliation

    try:
        counts = await run_scheduled_reconciliation(session_factory)
    except (
        Exception
    ):  # noqa: BLE001 - an error is recorded as an error; no result is substituted
        logger.exception("integrity.debt_reconciliation_failed reason=%s", reason)
        _emit_integrity_metric(f"{reason}_debt_reconciliation_error")
        return False, None
    if counts["error"] or counts["hold_errors"]:
        logger.error(
            "integrity.debt_reconciliation_errors reason=%s errors=%d hold_errors=%d",
            reason,
            counts["error"],
            counts["hold_errors"],
        )
        _emit_integrity_metric(f"{reason}_debt_reconciliation_error")
        return False, ",".join(counts.get("errored_equivalents") or ()) or None
    return True, None


#: 047 fix-delta (2026-10-18, Codex §15 P1, class 1): the Redis lock's TTL when `INTEGRITY_CHECKPOINT_LOCK_TTL_SECONDS`
#: is unset. It was `max(30, interval)`; with the daily interval that is a day, and a process killed during its run left
#: the lock for a day, so its replacement skipped the start-up run. 300 s is the recovery budget the 300 s cadence had -
#: NOT a proven maximum duration of a run: a run longer than the TTL can still overlap one of another Redis-backed process
#: (the limitation stated at `record_outcome`). An explicit TTL stays the deployment's choice.
INTEGRITY_LOCK_TTL_DEFAULT_SECONDS = 300
#: 047 fix-delta 2 (2026-10-18, Codex §15 P1 on `34c5c8c4`): a run that did not COMPLETE - skipped on a held lock
#: (`None`), or ended in an error or with verifier errors (`False`) - is retried: every `RETRY_FAST_SECONDS` while the
#: time waited since the last completed run is under the lock's TTL + `RETRY_FAST_MARGIN_SECONDS`, then every TTL,
#: without a limit. The daily interval starts only after a completed run.
RETRY_FAST_SECONDS = 30
RETRY_FAST_MARGIN_SECONDS = 60


def _integrity_lock_ttl_seconds() -> int:
    ttl = int(settings.INTEGRITY_CHECKPOINT_LOCK_TTL_SECONDS)
    return ttl if ttl > 0 else INTEGRITY_LOCK_TTL_DEFAULT_SECONDS


async def _run_integrity_checkpoints_once(app: FastAPI, *, reason: str) -> bool | None:
    """One attempt of the integrity job, ENDED by `INTEGRITY_ATTEMPT_TIMEOUT_SECONDS` (047 class-1 fix, 2026-10-18).

    Until then an attempt that blocked - a database lock wait, an unanswered Redis call - never returned: the
    equivalents after the blocked one were never verified, the job stayed `running` and `/health` healthy, and money
    moved. Past the deadline the attempt is cancelled and recorded as failed, `<reason>_timed_out` - NEVER as a
    completed check (False). The cancellation leaves no half-state: each session's close is shielded and rolls back
    whatever was not committed, and the Redis lock is released by its token on the way out (bounded) or expires.
    A Redis call past its own bound (`INTEGRITY_REDIS_CALL_TIMEOUT_SECONDS`) is recorded the same way.

    True - the attempt completed cleanly; False - it ran and recorded a failure, or timed out; None (047 fix-delta) -
    it did NOT run, because another holder has the lock. `_integrity_loop` starts its interval only on True.
    """

    deadline = float(settings.INTEGRITY_ATTEMPT_TIMEOUT_SECONDS)
    try:
        async with asyncio.timeout(deadline):
            return await _attempt_integrity_checkpoints(app, reason=reason)
    except TimeoutError as error:
        logger.error(
            "integrity.attempt_timed_out reason=%s deadline_seconds=%s",
            reason,
            deadline,
        )
        _emit_integrity_metric(f"{reason}_timed_out")
        _record_background_job_event(
            app,
            name="integrity",
            status="failed",
            event=f"{reason}_timed_out",
            error=error,
        )
        return False


async def _attempt_integrity_checkpoints(app: FastAPI, *, reason: str) -> bool | None:
    from app.core.integrity import compute_and_store_integrity_checkpoints
    from app.core.ledger.reconciliation import bound_the_waits
    from app.db.session import AsyncSessionLocal
    from app.utils.distributed_lock import redis_distributed_lock
    from app.utils.exceptions import ConflictException

    lock_ttl_seconds = _integrity_lock_ttl_seconds()

    _emit_integrity_metric(f"{reason}_start")
    checkpoint_error: Exception | None = None
    try:
        async with redis_distributed_lock(
            getattr(app.state, "redis", None),
            "geo:integrity:checkpoints",
            ttl_seconds=lock_ttl_seconds,
            wait_timeout_seconds=0.0,
            call_timeout_seconds=float(settings.INTEGRITY_REDIS_CALL_TIMEOUT_SECONDS),
        ):
            try:  # 030 F-030-7: an error of the checkpoints does not cancel the reconciliation; both are recorded
                async with AsyncSessionLocal() as session:
                    await bound_the_waits(
                        session
                    )  # 047: a blocked checkpoint fails here, not at the deadline
                    await compute_and_store_integrity_checkpoints(session)
            except (
                Exception
            ) as error:  # noqa: BLE001 - recorded below as the job's error, never as a success
                checkpoint_error = error
                logger.exception("integrity.checkpoints_failed reason=%s", reason)
                _emit_integrity_metric(f"{reason}_error")
            # After the checkpoints (committed or failed), and under the same distributed lock.
            reconciled, errored = await _run_debt_reconciliation_once(
                AsyncSessionLocal, reason=reason
            )
    except ConflictException:
        _emit_integrity_metric(f"{reason}_skipped_locked")
        # A skipped run proves nothing: a recorded failure (checkpoints or reconciliation) is kept, with its
        # event, until a run of this job completes cleanly (024 `T2412.1`, §15 fix-delta P2-1).
        if _background_job_states(app).get("integrity", {}).get("status") == "failed":
            return None
        _record_background_job_event(
            app,
            name="integrity",
            status="running",
            event=f"{reason}_skipped_locked",
        )
        return None
    except (
        TimeoutError
    ):  # 047: a Redis call past its bound - recorded as timed out by the caller, never a success
        raise
    except Exception as error:
        logger.exception("integrity.checkpoints_failed reason=%s", reason)
        _emit_integrity_metric(f"{reason}_error")
        _record_background_job_event(
            app,
            name="integrity",
            status="failed",
            event=f"{reason}_error",
            error=error,
        )
        return False

    if checkpoint_error is not None or not reconciled:
        failed = "checkpoints" if reconciled else "debt_reconciliation"
        failed = (
            f"checkpoints_and_{failed}"
            if checkpoint_error and not reconciled
            else failed
        )
        _record_background_job_event(
            app,
            name="integrity",
            status="failed",
            event=f"{reason}_{failed}_error",
            error=checkpoint_error,
        )
        if (
            errored
        ):  # 030 T3091: the equivalents whose verdict is unknown; absent - the whole run's
            _background_job_states(app)["integrity"]["errored_equivalents"] = errored
        return False

    _emit_integrity_metric(f"{reason}_success")
    _record_background_job_event(
        app,
        name="integrity",
        status="running",
        event=f"{reason}_success",
    )
    return True


async def _stopped_within(stop_event: asyncio.Event, seconds: float) -> bool:
    """Wait up to `seconds` for the stop event: True if it was set, False if the time ran out.

    The stop is checked first, on its own (047, Codex §15 P3): `wait_for` with a timeout of zero or less cancels the
    wait before it can see an event that is already set, and reports a timeout."""

    if stop_event.is_set():
        return True
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)
        return True
    except asyncio.TimeoutError:
        return False


async def _integrity_loop(app: FastAPI) -> None:
    """The start-up run, then one run every interval after the previous run COMPLETED.

    047 fix-delta 2 (2026-10-18, Codex §15 P1 twice, class 1). A run completes only when
    `_run_integrity_checkpoints_once` returns True: it ran under the lock, the checkpoints committed and the
    reconciliation had no verifier or hold-reaction error. Anything else - the lock held (`None`: a live run of
    another process, or the orphan a killed process left until its TTL; a skip proves no check happened), an error
    or an incomplete reconciliation (`False`) - is retried, start-up and periodic alike: every `RETRY_FAST_SECONDS`
    while the time waited since the last completed run is under the TTL + `RETRY_FAST_MARGIN_SECONDS` (the fast
    phase: `RETRY_FAST_SECONDS x ceil((TTL + margin) / RETRY_FAST_SECONDS)` of waiting, plus the time the attempts
    take), then every lock TTL, with no limit and no giving up. Past the fast phase the job reads `failed` -
    `pending_not_checked` after skips, the run's own error event after an error - so `/health` is degraded until a
    run completes; money is not held (only a published FAILED holds). Every wait honours the stop event.

    COST OF THE RULE: a lasting verifier error makes the loop run the whole reconciliation every TTL (300 s by
    default), the cadence and memory peak before 047, until the error is gone."""

    interval = int(settings.INTEGRITY_CHECKPOINT_INTERVAL_SECONDS or 300)
    ttl = _integrity_lock_ttl_seconds()
    fast_phase = ttl + RETRY_FAST_MARGIN_SECONDS
    stop = app.state._bg_stop_event
    reason = "startup"
    waited_since_completed = 0
    while True:
        ran = await _run_integrity_checkpoints_once(app, reason=reason)
        if ran is True:
            reason, waited_since_completed, delay = "periodic", 0, interval
        else:
            if waited_since_completed >= fast_phase:
                state = _background_job_states(app).get("integrity", {})
                if state.get("status") != "failed":
                    logger.error(
                        "integrity.%s_pending_not_checked waited_seconds=%d",
                        reason,
                        waited_since_completed,
                    )
                    _record_background_job_event(
                        app,
                        name="integrity",
                        status="failed",
                        event=f"{reason}_pending_not_checked",
                    )
            delay = RETRY_FAST_SECONDS if waited_since_completed < fast_phase else ttl
            waited_since_completed += delay
        if await _stopped_within(stop, delay):
            return


async def _run_periodic_clearing_once(app: FastAPI) -> None:
    """Programme 023 (decisions 7, 9): one periodic clearing pass. A refusal or an error is recorded, never silent."""

    from app.core.clearing.runner import (
        ClearingPeriodicRefused,
        run_periodic_clearing_pass,
    )
    from app.db.session import AsyncSessionLocal

    try:
        results = await run_periodic_clearing_pass(
            AsyncSessionLocal, getattr(app.state, "redis", None)
        )
    except ClearingPeriodicRefused as refusal:
        logger.error("clearing.periodic_refused reason=%s", refusal.reason)
        _record_background_job_event(
            app,
            name="clearing",
            status="failed",
            event=f"refused_{refusal.reason}",
            error=refusal,
        )
        return
    except Exception as error:
        logger.exception("clearing.periodic_failed")
        _record_background_job_event(
            app, name="clearing", status="failed", event="error", error=error
        )
        return
    from app.core.clearing.runner import InterruptReason

    failed = sorted(
        code
        for code, result in results.items()
        if result.reason == InterruptReason.ERROR
    )
    if failed:
        # Review P2-4: a pass stopped by an error (planner, stop/hold, perimeter, unknown commit) degrades health;
        # a budget, lease, re-plan or retry-budget interruption is ordinary and does not.
        logger.error("clearing.periodic_equivalents_failed count=%s", len(failed))
        _record_background_job_event(
            app, name="clearing", status="failed", event="pass_error"
        )
        return
    interrupted = sorted(
        code for code, result in results.items() if result.status != "complete"
    )
    _record_background_job_event(
        app,
        name="clearing",
        status="running",
        event="pass_interrupted" if interrupted else "pass_complete",
    )


async def _clearing_loop(app: FastAPI) -> None:
    interval = max(1, int(settings.CLEARING_PERIODIC_INTERVAL_SECONDS or 300))
    while not app.state._bg_stop_event.is_set():
        await _run_periodic_clearing_once(app)
        try:
            await asyncio.wait_for(app.state._bg_stop_event.wait(), timeout=interval)
            break
        except asyncio.TimeoutError:
            continue


def debt_reconciliation_run_problem(app: FastAPI, equivalent_id) -> str | None:
    """030 F-030-8, `T3091`: why this process cannot vouch for the equivalent's stored verdict, or None.

    A failed run - any recorded failure except one of the checkpoints alone, narrowed to the equivalents it names
    when it names them. IMMEDIATE BUT PROCESS-LOCAL: a restart or another worker does not see it; the stored rows do,
    after the run allowance (`app/api/v1/integrity.py`, `_reconciliation_view`)."""

    state = _background_job_states(app).get("integrity", {})
    if state.get("status") != "failed" or str(state.get("event", "")).endswith(
        "_checkpoints_error"
    ):
        return None
    if str(state.get("event", "")).endswith(
        "_pending_not_checked"
    ):  # 047: skipped on a held lock past the fast phase
        return "no scheduled run has completed since the lock was found held; the check is pending"
    errored = state.get("errored_equivalents")
    if errored is not None and str(equivalent_id) not in errored.split(","):
        return None
    return "the last scheduled run ended in an error"


async def _auth_cleanup_loop(app: FastAPI) -> None:
    """Keep expired challenges off the login path. Expiry is enforced even if this job fails."""
    from sqlalchemy import delete, func

    from app.db.models.auth_challenge import AuthChallenge
    from app.db.session import AsyncSessionLocal

    stop = app.state._bg_stop_event
    while not stop.is_set():
        try:
            async with AsyncSessionLocal() as session, session.begin():
                await session.execute(
                    delete(AuthChallenge).where(
                        AuthChallenge.expires_at <= func.statement_timestamp()
                    )
                )
        except Exception as error:
            # The transaction is rolled back before publishing the failure. The next pass retries.
            logger.exception("auth.challenge_cleanup_failed")
            _record_background_job_event(
                app, name="auth_cleanup", status="failed", event="error", error=error
            )
        else:
            _record_background_job_event(
                app, name="auth_cleanup", status="running", event="success"
            )
        try:
            await asyncio.wait_for(stop.wait(), timeout=3600)
        except TimeoutError:
            continue


def _start_configured_background_tasks(app: FastAPI) -> None:
    _start_supervised_background_task(
        app, name="auth_cleanup", coroutine_factory=lambda: _auth_cleanup_loop(app)
    )
    # No payment recovery loop since programme 019, stage 4: the hub executes a payment as one
    # transaction and persists no intermediate state for it to finish (migration 030). The inert
    # `RECOVERY_*` settings were removed with the incidents screen (032 S5).
    if settings.INTEGRITY_CHECKPOINT_ENABLED:
        _start_supervised_background_task(
            app,
            name="integrity",
            coroutine_factory=lambda: _integrity_loop(app),
        )
    # Programme 023 (decision R1): the periodic clearing runner, started only where the deployment sets
    # `CLEARING_PERIODIC_ENABLED` - a separate hub; off by default and on simulator stands.
    if settings.CLEARING_PERIODIC_ENABLED:
        _start_supervised_background_task(
            app,
            name="clearing",
            coroutine_factory=lambda: _clearing_loop(app),
        )
