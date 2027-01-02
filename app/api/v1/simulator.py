from __future__ import annotations

import asyncio
import json
import secrets
import logging
from typing import Annotated, Any, AsyncIterator, Optional
from pydantic import BaseModel

from fastapi import APIRouter, Body, Depends, Header, Query, Request
from starlette.responses import FileResponse, Response, StreamingResponse


from app.api import deps, simulator_deps
from app.api.v1.simulator_actions import (
    _check_run_access,
    _norm_equivalent,
    _utc_now,
    router as actions_router,
)
from app.config import settings
from app.core.simulator.runtime import runtime
from app.core.simulator.models import _Subscription
from app.core.simulator.runtime_utils import published_state, run_to_status
from app.core.simulator.sse_broadcast import (
    SSE_SUBSCRIPTION_CLOSED_TYPE,
    SseReplayUnavailable,
)
from app.schemas.simulator import (
    ActiveRunResponse,
    ArtifactIndex,
    BottlenecksResponse,
    MetricsResponse,
    RunMode,
    RunCreateRequest,
    RunCreateResponse,
    RunStatus,
    ScenarioDetail,
    ScenarioSummary,
    ScenarioUploadRequest,
    ScenariosListResponse,
    SetIntensityRequest,
    SimulatorGraphSnapshot,
    SimulatorRunStatusEvent,
)
from app.schemas.common import ErrorEnvelope
from app.utils.exceptions import (
    BadRequestException,
    ForbiddenException,
    GoneException,
    NotFoundException,
)
from app.core.simulator.helpers import artifact_content_type

router = APIRouter(prefix="/simulator")

# The application's logger (034 S3, F-034-7), like every other module: level from `LOG_LEVEL`, the one format of
# `app/main.py`. Until then this was `uvicorn.error`, whose lines the server prints through its own handler - without
# time and logger name, and at the server's level.
logger = logging.getLogger(__name__)


@router.post("/session/ensure", summary="Ensure anonymous session")
async def ensure_session(request: Request, response: Response):
    """If valid cookie exists — return actor info. Otherwise create new session cookie."""
    # No auth required by design (§4.4) — creates cookie for any visitor.
    # Rate-limit exempt in the development app.
    from app.core.simulator.session import COOKIE_NAME, create_session, validate_session

    cookie_value = request.cookies.get(COOKIE_NAME)

    if cookie_value:
        session = validate_session(
            cookie_value,
            settings.SIMULATOR_SESSION_SECRET,
            settings.SIMULATOR_SESSION_TTL_SEC,
            settings.SIMULATOR_SESSION_CLOCK_SKEW_SEC,
        )
        if session:
            return {"actor_kind": "anon", "owner_id": session.owner_id}

    # Create new session
    cookie_val, session_info = create_session(settings.SIMULATOR_SESSION_SECRET)
    _scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    response.set_cookie(
        key=COOKIE_NAME,
        value=cookie_val,
        max_age=settings.SIMULATOR_SESSION_TTL_SEC,
        httponly=True,
        samesite="lax",
        secure=_scheme == "https",
        path="/",
    )
    return {"actor_kind": "anon", "owner_id": session_info.owner_id}


#: 028 `T2864`: `resume` and `restart` re-enter `running` under the limits of create (`F-028-5`).
_ENTRY_LIMIT_CONFLICT = {
    "model": ErrorEnvelope,
    "description": "The owner already has an active run, or the global "
    "limit of active runs is reached (E008, `details.conflict_kind`)",
}
#: 054-A-7c: `resume` also refuses a run that failed terminally (`details.reason = run_failed_terminal`).
_RESUME_CONFLICT = {
    "model": ErrorEnvelope,
    "description": "The owner already has an active run, or the global "
    "limit of active runs is reached (E008, `details.conflict_kind`); or the run failed terminally "
    "(E008, `details.reason = run_failed_terminal`, `details.code` = its `last_error.code`) - restart it",
}


class AdminStopAllRequest(BaseModel):
    reason: Optional[str] = None


# The Interact actions and their lists (`simulator_actions.py`), registered at this place in the route order.
router.include_router(actions_router)


def _sse_format(*, payload: dict[str, Any], event_id: str) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event_id}\nevent: simulator.event\ndata: {data}\n\n"


async def _run_events_stream(
    *,
    run_id: str,
    equivalent: str,
    last_event_id: Optional[str] = None,
    subscription: Optional[_Subscription] = None,
    initial_status_event_id: Optional[str] = None,
) -> AsyncIterator[str]:
    # Replay and the initial status are atomically queued before subscription exposure.
    if subscription is None:
        sub, status_event_id = await runtime.subscribe_with_status(
            run_id, equivalent=equivalent, after_event_id=last_event_id
        )
    else:
        sub = subscription
        status_event_id = initial_status_event_id or runtime.publish_run_status(run_id)
    try:
        # Always start with a status snapshot.
        # We emit it through the runtime so it has a normal sequential event_id
        # and lands in the replay buffer.
        prefetched: list[dict[str, Any]] = []
        status_evt: Optional[dict[str, Any]] = None
        try:
            # Drain until we see the status emitted above. Older replay statuses are
            # part of the replay prefix and must not be mistaken for this snapshot.
            deadline_sec = 1.0
            while True:
                evt = await asyncio.wait_for(sub.queue.get(), timeout=deadline_sec)
                if str(evt.get("type") or "") == SSE_SUBSCRIPTION_CLOSED_TYPE:
                    return
                if str(evt.get("event_id") or "") == status_event_id:
                    status_evt = evt
                    break
                prefetched.append(evt)
                # After first event, don't keep extending wait too much.
                deadline_sec = 0.25
        except asyncio.TimeoutError:
            status_evt = None

        if status_evt is None:
            # Fallback: build a snapshot locally (should be rare).
            run = runtime.get_run(run_id)
            init_event = SimulatorRunStatusEvent(
                event_id=f"evt_init_{secrets.token_hex(6)}",
                ts=_utc_now(),
                type="run_status",
                run_id=run.run_id,
                scenario_id=run.scenario_id,
                state=published_state(
                    run
                ),  # 054-A review FD2: `stopping` while a stop drains
                sim_time_ms=run.sim_time_ms,
                intensity_percent=run.intensity_percent,
                ops_sec=run.ops_sec,
                queue_depth=run.queue_depth,
                last_event_type=run.last_event_type,
                current_phase=run.current_phase,
                last_error=run.last_error,
                pause_reason=run.pause_reason,
            ).model_dump(mode="json", by_alias=True)
            yield _sse_format(payload=init_event, event_id=str(init_event["event_id"]))
            bootstrap_tail = (
                runtime.finish_replay_bootstrap(run_id, sub)
                if sub.replay_bootstrap_pending
                else []
            )
            if bootstrap_tail is None:
                return
            if str(init_event.get("state") or "") in ("stopped", "error"):
                return
        else:
            status_id = str(status_evt.get("event_id") or "")
            if not status_id:
                status_id = f"evt_{secrets.token_hex(6)}"
                status_evt = dict(status_evt)
                status_evt["event_id"] = status_id
            # Replay and any already queued live tail must precede the new
            # authoritative status snapshot.
            for evt in prefetched:
                event_id = str(evt.get("event_id") or evt.get("event") or "")
                if not event_id:
                    event_id = f"evt_{secrets.token_hex(6)}"
                    evt = dict(evt)
                    evt["event_id"] = event_id
                yield _sse_format(payload=evt, event_id=event_id)

            yield _sse_format(payload=status_evt, event_id=status_id)
            bootstrap_tail = (
                runtime.finish_replay_bootstrap(run_id, sub)
                if sub.replay_bootstrap_pending
                else []
            )
            if bootstrap_tail is None:
                return

            if str(status_evt.get("state") or "") in ("stopped", "error"):
                return

        # This list is the exact pre-finalization live tail. Future broadcasts
        # now enter the normal queue and cannot be consumed in this flush.
        for evt in bootstrap_tail:
            event_id = str(evt.get("event_id") or evt.get("event") or "")
            if not event_id:
                event_id = f"evt_{secrets.token_hex(6)}"
                evt = dict(evt)
                evt["event_id"] = event_id
            yield _sse_format(payload=evt, event_id=event_id)
            if str(evt.get("type") or "") == "run_status" and str(
                evt.get("state") or ""
            ) in ("stopped", "error"):
                return

        keepalive_sec = 15
        while True:
            try:
                evt = await asyncio.wait_for(sub.queue.get(), timeout=keepalive_sec)
            except asyncio.TimeoutError:
                # Keep-alive comment
                yield ": keep-alive\n\n"
                continue

            if str(evt.get("type") or "") == SSE_SUBSCRIPTION_CLOSED_TYPE:
                return

            event_id = str(evt.get("event_id") or evt.get("event") or "")
            if not event_id:
                event_id = f"evt_{secrets.token_hex(6)}"
                evt = dict(evt)
                evt["event_id"] = event_id

            yield _sse_format(payload=evt, event_id=event_id)

            # Once the run is terminal, close the stream after emitting status.
            if str(evt.get("type") or "") == "run_status" and str(
                evt.get("state") or ""
            ) in ("stopped", "error"):
                return
    finally:
        await runtime.unsubscribe(run_id, sub)


class _RunEventsResponse(StreamingResponse):
    """The SSE stream of a subscription the route opened BEFORE streaming (a replay cursor `subscribe_with_status`
    cannot serve is answered 410 before any byte, so the subscription cannot move into the generator).

    BACKLOG 044-5: the response releases the subscription however it ends. A client gone one loop step after the
    request reached the app makes Starlette's disconnect listener cancel the send of the first chunk; the generator
    stays suspended at that `yield`, its `finally` does not run, and Starlette never closes the body iterator - the
    subscription lived until a cyclic GC finalized the generator, and the run did not count as idle. A second
    `unsubscribe` (the generator's own `finally`) is a no-op.
    """

    def __init__(
        self,
        content: AsyncIterator[str],
        *,
        run_id: str,
        subscription: _Subscription,
        **kwargs: Any,
    ) -> None:
        super().__init__(content, **kwargs)
        self._run_id = run_id
        self._subscription = subscription

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Reached under a cancelled scope too: `unsubscribe` has no checkpoint, so it completes.
            await runtime.unsubscribe(self._run_id, self._subscription)


# -----------------------------
# Legacy (active run) endpoints
# -----------------------------


@router.get("/graph/snapshot", response_model=SimulatorGraphSnapshot)
async def graph_snapshot_active_run(
    equivalent: str = Query(...),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
    db=Depends(deps.get_db),
):
    equivalent = _norm_equivalent(equivalent)
    run_id = runtime.get_active_run_id(owner_id=actor.owner_id)
    if run_id is None:
        # Active run is optional in MVP; return an empty snapshot.
        return SimulatorGraphSnapshot(
            equivalent=equivalent, generated_at=_utc_now(), nodes=[], links=[]
        )
    try:
        run = runtime.get_run(run_id)
    except NotFoundException:
        return SimulatorGraphSnapshot(
            equivalent=equivalent, generated_at=_utc_now(), nodes=[], links=[]
        )

    _check_run_access(run, actor, run_id)
    return await runtime.build_graph_snapshot(
        run_id=run_id, equivalent=equivalent, session=db
    )


@router.get("/graph/ego", response_model=SimulatorGraphSnapshot)
async def ego_snapshot_active_run(
    equivalent: str = Query(...),
    pid: str = Query(...),
    depth: int = Query(1, ge=1, le=2),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
    db=Depends(deps.get_db),
):
    equivalent = _norm_equivalent(equivalent)
    run_id = runtime.get_active_run_id(owner_id=actor.owner_id)
    if run_id is None:
        return SimulatorGraphSnapshot(
            equivalent=equivalent, generated_at=_utc_now(), nodes=[], links=[]
        )
    try:
        run = runtime.get_run(run_id)
    except NotFoundException:
        return SimulatorGraphSnapshot(
            equivalent=equivalent, generated_at=_utc_now(), nodes=[], links=[]
        )

    _check_run_access(run, actor, run_id)
    return await runtime.build_ego_snapshot(
        run_id=run_id, equivalent=equivalent, pid=pid, depth=depth, session=db
    )


@router.get(
    "/events",
    responses={
        410: {
            "model": ErrorEnvelope,
            "description": "Replay cursor is invalid, unavailable, or cannot fit the subscriber queue",
        }
    },
)
async def events_stream_active_run(
    equivalent: str = Query(...),
    last_event_id: Optional[str] = Header(None, alias="Last-Event-ID"),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    equivalent = _norm_equivalent(equivalent)
    run_id = runtime.get_active_run_id(owner_id=actor.owner_id)

    # If there is no actual run (or mapping is stale), answer a FINITE stream: when to reconnect, then the end.
    if run_id is not None:
        try:
            run = runtime.get_run(run_id)
            _check_run_access(run, actor, run_id)
        except NotFoundException:
            run_id = None

    if run_id is None:
        if last_event_id is not None:
            raise GoneException(
                "Last-Event-ID replay is unavailable; please refresh state"
            )

        async def idle_stream() -> AsyncIterator[str]:
            # 054-C-3: this answer registers no subscription, so `SIMULATOR_SSE_MAX_CONNECTIONS` cannot count it; an
            # endless keep-alive here let any number of streams be held open past the limit. One record, then EOF:
            # an EventSource reconnects after `retry` and finds the run once there is one.
            yield ": no active run\nretry: 15000\n\n"

        return StreamingResponse(
            idle_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
        )

    try:
        sub, status_event_id = await runtime.subscribe_with_status(
            run_id, equivalent=equivalent, after_event_id=last_event_id
        )
    except SseReplayUnavailable as exc:
        raise GoneException(
            "Last-Event-ID replay is unavailable; please refresh state"
        ) from exc

    return _RunEventsResponse(
        _run_events_stream(
            run_id=run_id,
            equivalent=equivalent,
            last_event_id=last_event_id,
            subscription=sub,
            initial_status_event_id=status_event_id,
        ),
        run_id=run_id,
        subscription=sub,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


# 011/`F-011-7`: the polling fallback has never had a replay buffer, so the handler below returns
# an empty array unconditionally and reads neither query parameter. The canon used to promise an
# array of SimulatorEvent - six event variants a client would write parsing code for and never
# receive. The owner's decision (delegated to external review, verdict A) is that the contract
# states what exists: an array that is always empty. `maxItems: 0` says exactly that, and it says
# it in a way a future replay buffer cannot inherit by accident - lifting the cap will be a
# deliberate contract change rather than the belated delivery of an old promise.
#
# Declared as a raw schema rather than a `model`, because "empty array" is not a pydantic type; and
# through `responses=`, never `response_model=`, which would make FastAPI filter the reply.
_EVENTS_POLL_EMPTY_RESPONSE: dict[str, Any] = {
    "description": (
        "Always an empty array: the MVP has no replay buffer, so no event is ever returned and "
        "the `equivalent` and `after` parameters are not read"
    ),
    "content": {
        "application/json": {
            "schema": {"type": "array", "maxItems": 0, "items": {}},
            "example": [],
        }
    },
}


@router.get("/events/poll", responses={200: _EVENTS_POLL_EMPTY_RESPONSE})
async def events_poll_active_run(
    equivalent: str = Query(
        ...,
        description=(
            "Ignored in the MVP: the handler returns an empty array without reading it "
            "(`F-011-7`). Required so the eventual replay buffer keeps the same call shape."
        ),
    ),
    after: Optional[str] = Query(
        None,
        description=(
            "Ignored in the MVP. Reserved for the cursor semantics a replay buffer would need "
            "(`F-011-7`)."
        ),
    ),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    # MVP: no replay buffer.
    return []


# -----------------------------
# Real Mode control plane
# -----------------------------


@router.get("/scenarios", response_model=ScenariosListResponse)
async def list_scenarios(
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    return ScenariosListResponse(items=runtime.list_scenarios())


@router.post("/scenarios", response_model=ScenarioSummary)
async def upload_scenario(
    body: ScenarioUploadRequest,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    # 044 `T4405` (admission (v)): only the administrator uploads. An uploaded scenario is a template every run of it
    # instantiates; the registry stores no uploader, so an anonymous upload would be a template nobody owns. Refused
    # before the registry or the filesystem is touched.
    if not actor.is_admin:
        raise ForbiddenException("Uploading a scenario requires the administrator")
    # Storage reads no row of the database (036 slice A, review N2): the step of a scripted payment against its equivalent's
    # precision is checked where the payment is executed (slice B), not here.
    rec = runtime.save_uploaded_scenario(body.scenario)
    return rec.summary()


@router.get(
    "/scenarios/{scenario_id}",
    response_model=ScenarioDetail,
    responses={
        409: {
            "model": ErrorEnvelope,
            "description": "The stored scenario's story cannot be served as written - SCENARIO_INVALID, with the path of "
            "every bad field in details.errors",
        }
    },
)
async def get_scenario_summary(
    scenario_id: str,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    return runtime.get_admitted_scenario(scenario_id, is_admin=actor.is_admin).detail()


@router.get(
    "/scenarios/{scenario_id}/graph/preview", response_model=SimulatorGraphSnapshot
)
async def scenario_graph_preview(
    scenario_id: str,
    equivalent: str = Query(...),
    # The Query sits INSIDE `Annotated`: as a default value FastAPI 0.109 strips `RunMode`'s own JSON schema and emits
    # pydantic's `const`, which OpenAPI 3.0.3 does not have.
    mode: Annotated[
        RunMode,
        Query(
            description="Only `real` (042): the preview enriched from the database. Before 042 the default was "
            "`fixtures`, a topology-only picture; an explicit `fixtures` is now refused (422).",
        ),
    ] = "real",
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
    db=Depends(deps.get_db),
):
    """Preview the scenario graph topology without starting a run (the template's picture; 044: no database read)."""
    runtime.get_admitted_scenario(scenario_id, is_admin=actor.is_admin)
    return await runtime.build_scenario_preview(
        scenario_id=scenario_id,
        equivalent=_norm_equivalent(equivalent),
        mode=mode,
        session=db,
    )


@router.post(
    "/runs",
    response_model=RunCreateResponse,
    # 054-E-8: declared here as in api/openapi.yaml.
    responses={
        404: {
            "model": ErrorEnvelope,
            "description": "No scenario has this id, or a non-administrator may not start it (E009)",
        }
    },
)
async def start_run(
    body: RunCreateRequest,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    runtime.get_admitted_scenario(
        body.scenario_id, is_admin=actor.is_admin
    )  # 044 admission, before any effect
    run_id = await runtime.create_run(
        scenario_id=body.scenario_id,
        mode=body.mode,
        intensity_percent=body.intensity_percent,
        owner_id=actor.owner_id,
        owner_kind=actor.kind,
        created_by={"actor_kind": actor.kind, "owner_id": actor.owner_id},
    )
    return RunCreateResponse(run_id=run_id)


@router.get("/runs/active", response_model=ActiveRunResponse)
async def get_active_run(
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    """Return the current active run id (if any).

    Used by the Simulator UI to recover when `SIMULATOR_MAX_ACTIVE_RUNS` prevents
    creating a new run (e.g. another tab already has one running).
    """
    run_id = runtime.get_active_run_id(owner_id=actor.owner_id)
    if run_id is None:
        return ActiveRunResponse(run_id=None)

    # `runtime.get_active_run_id()` may point to the most recent run even if it is
    # already terminal. For UI recovery we only want a currently active (non-terminal)
    # run that could be attached to.
    try:
        st = runtime.get_run_status(run_id)
    except NotFoundException:
        return ActiveRunResponse(run_id=None)

    if st.state in ("stopped", "error"):
        return ActiveRunResponse(run_id=None)

    return ActiveRunResponse(run_id=run_id)


@router.get("/runs/{run_id}", response_model=RunStatus)
async def get_run_status(
    run_id: str,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    return runtime.get_run_status(run_id)


@router.post("/runs/{run_id}/pause", response_model=RunStatus)
async def pause_run(
    run_id: str,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    return await runtime.pause(run_id)


@router.post(
    "/runs/{run_id}/resume", response_model=RunStatus, responses={409: _RESUME_CONFLICT}
)
async def resume_run(
    run_id: str,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    return await runtime.resume(run_id)


@router.post("/runs/{run_id}/stop", response_model=RunStatus)
async def stop_run(
    run_id: str,
    request: Request,
    source: Optional[str] = Query(
        default=None, description="Client source (e.g. ui, cli, script)"
    ),
    reason: Optional[str] = Query(
        default=None, description="Human-readable stop reason"
    ),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    client = getattr(request, "client", None)
    client_host = getattr(client, "host", None)
    source_s = str(source) if source else "<unspecified>"
    reason_s = str(reason) if reason else "<unspecified>"
    client_s = str(client_host) if client_host else "<unknown>"

    # Avoid logging any sensitive auth material; admin token is a header.
    logger.info(
        "simulator.run_stop_requested run_id=%s source=%s reason=%s client=%s",
        str(run_id),
        source_s,
        reason_s,
        client_s,
    )
    return await runtime.stop(
        run_id,
        source=(source if source is not None else None),
        reason=(reason if reason is not None else None),
        client=(client_host if client_host is not None else None),
    )


@router.post(
    "/runs/{run_id}/restart",
    response_model=RunStatus,
    responses={409: _ENTRY_LIMIT_CONFLICT},
)
async def restart_run(
    run_id: str,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    return await runtime.restart(run_id)


@router.post("/runs/{run_id}/intensity", response_model=RunStatus)
async def set_run_intensity(
    run_id: str,
    body: SetIntensityRequest,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    return await runtime.set_intensity(run_id, intensity_percent=body.intensity_percent)


@router.get(
    "/runs/{run_id}/events",
    responses={
        410: {
            "model": ErrorEnvelope,
            "description": "Replay cursor is invalid, unavailable, or cannot fit the subscriber queue",
        }
    },
)
async def run_events_stream(
    run_id: str,
    equivalent: str = Query(...),
    last_event_id: Optional[str] = Header(None, alias="Last-Event-ID"),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    equivalent = _norm_equivalent(equivalent)
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    try:
        sub, status_event_id = await runtime.subscribe_with_status(
            run_id, equivalent=equivalent, after_event_id=last_event_id
        )
    except SseReplayUnavailable as exc:
        raise GoneException(
            "Last-Event-ID replay is unavailable; please refresh state"
        ) from exc

    return _RunEventsResponse(
        _run_events_stream(
            run_id=run_id,
            equivalent=equivalent,
            last_event_id=last_event_id,
            subscription=sub,
            initial_status_event_id=status_event_id,
        ),
        run_id=run_id,
        subscription=sub,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.get("/runs/{run_id}/graph/snapshot", response_model=SimulatorGraphSnapshot)
async def graph_snapshot_for_run(
    run_id: str,
    equivalent: str = Query(...),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
    db=Depends(deps.get_db),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    return await runtime.build_graph_snapshot(
        run_id=run_id, equivalent=_norm_equivalent(equivalent), session=db
    )


@router.get(
    "/runs/{run_id}/metrics",
    response_model=MetricsResponse,
    responses={
        503: {"model": ErrorEnvelope, "description": "Measured data is unavailable"}
    },
)
async def metrics_for_run(
    run_id: str,
    equivalent: str = Query(...),
    from_ms: int = Query(..., ge=0),
    to_ms: int = Query(..., ge=0),
    step_ms: int = Query(..., ge=1),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    return await runtime.build_metrics(
        run_id=run_id,
        equivalent=_norm_equivalent(equivalent),
        from_ms=from_ms,
        to_ms=to_ms,
        step_ms=step_ms,
    )


@router.get(
    "/runs/{run_id}/bottlenecks",
    response_model=BottlenecksResponse,
    responses={
        503: {"model": ErrorEnvelope, "description": "Measured data is unavailable"}
    },
)
async def bottlenecks_for_run(
    run_id: str,
    equivalent: str = Query(...),
    limit: int = Query(20, ge=1, le=200),
    min_score: Optional[float] = Query(None, ge=0.0, le=1.0),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    return await runtime.build_bottlenecks(
        run_id=run_id,
        equivalent=_norm_equivalent(equivalent),
        limit=limit,
        min_score=min_score,
    )


@router.get("/runs/{run_id}/artifacts", response_model=ArtifactIndex)
async def artifacts_index(
    run_id: str,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    return await runtime.list_artifacts(run_id=run_id)


@router.get("/runs/{run_id}/artifacts/{name}")
async def artifacts_download(
    run_id: str,
    name: str,
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    _check_run_access(runtime.get_run(run_id), actor, run_id)
    path = runtime.get_artifact_path(run_id=run_id, name=name)
    # 029 F-029-7: the type the index names for this artifact; None leaves the file response's own guess.
    return FileResponse(path, media_type=artifact_content_type(name))


# ---------------------------------------------------------------------------
# Admin control plane endpoints (spec §8, §9)
# ---------------------------------------------------------------------------


@router.get("/admin/runs", summary="List all runs (admin)")
async def admin_list_runs(
    state: Optional[str] = None,
    owner_id: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    """List all runs with optional filters. Admin only.

    Query params:
    - state: filter by run state (e.g. "running", "stopped", "error", "paused")
    - owner_id: filter by owner_id exact match
    - limit: page size (1..200, default 50)
    - offset: pagination offset (default 0)

    Returns paginated list with owner info for each run.
    """
    if not actor.is_admin:
        raise ForbiddenException("Admin access required")

    all_runs = runtime.list_runs(state=state, owner_id=owner_id)
    total = len(all_runs)
    page = all_runs[offset : offset + limit]

    items = []
    for run in page:
        status = run_to_status(run)
        items.append(
            {
                "run_id": run.run_id,
                "scenario_id": run.scenario_id,
                "mode": run.mode,
                "state": run.state,
                "owner_id": run.owner_id,
                "owner_kind": run.owner_kind,
                "intensity_percent": run.intensity_percent,
                "started_at": run.started_at.isoformat() if run.started_at else None,
                "stopped_at": run.stopped_at.isoformat() if run.stopped_at else None,
                "sim_time_ms": run.sim_time_ms,
                "ops_sec": run.ops_sec,
                "errors_total": run.errors_total,
                "committed_total": run.committed_total,
                "rejected_total": run.rejected_total,
                "attempts_total": run.attempts_total,
                # 054-A-7d: why a run stopped or paused itself, as `GET /runs/{id}` says it (same serialisation).
                "last_error": (
                    status.last_error.model_dump(mode="json")
                    if status.last_error is not None
                    else None
                ),
                "pause_reason": status.pause_reason,
            }
        )

    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.post("/admin/runs/stop-all", summary="Stop all active runs (admin)")
async def admin_stop_all_runs(
    body: AdminStopAllRequest = Body(default=AdminStopAllRequest()),
    state: str = Query(
        default="*", description="State filter: running|paused|stopping|*"
    ),
    actor: simulator_deps.SimulatorActor = Depends(
        simulator_deps.require_simulator_actor
    ),
):
    """Stop all currently active runs. Admin only.

    Iterates over all active owner→run mappings and calls stop() for each.
    Returns count of successfully stopped runs and any per-run errors.
    """
    if not actor.is_admin:
        raise ForbiddenException("Admin access required")

    state_s = str(state or "*").strip().lower()
    allowed = {"running", "paused", "stopping", "*"}
    if state_s not in allowed:
        raise BadRequestException(
            "Invalid state filter",
            details={
                "reason": "invalid_state_filter",
                "state": state,
                "allowed": sorted(allowed),
            },
        )

    # get_all_active_runs() returns a copy; safe to iterate while stop()
    # modifies the original mapping. Concurrent stop-all calls are safe
    # because stop() is idempotent.
    active_runs = runtime.get_all_active_runs()  # dict owner_id → run_id
    stopped = 0

    for _owner_id, run_id in active_runs.items():
        try:
            st = runtime.get_run_status(run_id)
            if (
                state_s != "*"
                and str(getattr(st, "state", "") or "").lower() != state_s
            ):
                continue

            await runtime.stop(
                run_id,
                source="admin",
                reason=(str(body.reason).strip() if body.reason else "admin_stop_all"),
            )
            stopped += 1
        except Exception:
            # Best-effort: stop-all should not fail entirely due to one run.
            logger.exception("simulator.admin.stop_all_failed run_id=%s", str(run_id))

    return {"stopped": stopped}
