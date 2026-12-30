"""Development entry point. Production serves the standalone app.hub_app instead."""

import logging

from fastapi import Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import deps
from app.api.simulator_deps import require_simulator_actor
from app.api.v1 import simulator
from app.core.simulator import metrics as _metrics  # noqa: F401  (register counters)
from app.application import create_app, request_validation_exception_handler
from app.openapi_postprocess import (
    _register_openapi_model_schema,
    _is_default_fastapi_validation_response,
    install_openapi,
    validation_response,
)
from app.schemas.simulator import SimulatorActionError

logger = logging.getLogger(__name__)


async def _recover_runs() -> None:
    # §12 Recovery reconciliation: mark simulator runs that were still active
    # before the previous server process died as 'error'.  Best-effort — any
    # exception here must NOT prevent the server from starting.
    try:
        from app.core.simulator.storage import reconcile_stale_runs

        _reconciled = await reconcile_stale_runs()
        if _reconciled:
            logger.warning(
                "lifespan.simulator_reconcile reconciled=%d stale run(s) on startup",
                _reconciled,
            )
    except Exception:
        logger.exception("lifespan.simulator_reconcile_failed (non-fatal)")


async def _shutdown_runtime() -> None:
    # Simulator runtime graceful shutdown (best-effort).
    try:
        from app.core.simulator.runtime import runtime

        await runtime.shutdown()
    except Exception:
        logger.exception("simulator.runtime.shutdown_failed")


def _is_action(path: str) -> bool:
    return path.startswith("/api/v1/simulator/runs/") and "/actions/" in path


async def _validation_error(request: Request, exc: RequestValidationError):
    path = str(getattr(request.url, "path", "") or "")

    # Simulator Interact Mode action endpoints use a different error envelope.
    # Keep schema validation errors stable and aligned with simulator-ui expectations.
    if _is_action(path):
        payload = SimulatorActionError(
            code="INVALID_REQUEST",
            message="Invalid request",
            details={"errors": exc.errors()},
        ).model_dump(mode="json")
        return JSONResponse(status_code=400, content=payload)

    return await request_validation_exception_handler(request, exc)


def _simulator_openapi(document: dict) -> None:
    _register_openapi_model_schema(document, SimulatorActionError)
    for path, path_item in document["paths"].items():
        if not _is_action(path):
            continue
        for operation in path_item.values():
            responses = operation.get("responses", {})
            if not _is_default_fastapi_validation_response(responses.get("422")):
                continue
            responses["422"] = validation_response(
                "Invalid simulator identity transport"
            )
            responses.setdefault(
                "400",
                {
                    "description": "Simulator action validation error",
                    "content": {
                        "application/json": {
                            "schema": {
                                "$ref": "#/components/schemas/SimulatorActionError"
                            }
                        }
                    },
                },
            )


def create_development_app():
    app = create_app()
    app.router.add_event_handler("startup", _recover_runs)
    app.router.add_event_handler("shutdown", _shutdown_runtime)
    app.state.rate_limit_exempt_paths = frozenset({"/api/v1/simulator/session/ensure"})
    app.include_router(
        simulator.router,
        prefix="/api/v1",
        tags=["Simulator"],
        dependencies=[Depends(deps.rate_limit)],
    )
    app.add_exception_handler(RequestValidationError, _validation_error)
    install_openapi(
        app,
        extra_guards=(
            (
                require_simulator_actor,
                "a cookie-auth simulator request whose Origin is not in the CSRF allowlist",
            ),
        ),
        extend=_simulator_openapi,
    )
    return app


app = create_development_app()
