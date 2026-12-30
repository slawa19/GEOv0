"""Full development profile, including the simulator."""

from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import ValidationInfo, field_validator

from app.settings import CoreSettings, canonicalize_http_origin


#: Integer simulator knobs parsed by the lenient rule of the raw reads they replace (024 `T2414.1`).
_LENIENT_SIMULATOR_INTS = (
    "SIMULATOR_TICK_MS_BASE",
    "SIMULATOR_ACTIONS_PER_TICK_MAX",
    "SIMULATOR_CLEARING_EVERY_N_TICKS",
    "SIMULATOR_MAX_ACTIVE_RUNS",
    "SIMULATOR_MAX_RUN_RECORDS",
    "SIMULATOR_RUN_PERSIST_EVERY_MS",
    "SIMULATOR_RUN_PERSIST_DIRTY_EVERY_MS",
    "SIMULATOR_ARTIFACTS_TTL_HOURS",
    "SIMULATOR_ARTIFACT_SHA_MAX_BYTES",
    "SIMULATOR_EVENT_BUFFER_SIZE",
    "SIMULATOR_EVENT_BUFFER_TTL_SEC",
    "SIMULATOR_SSE_SUB_QUEUE_MAX",
    "SIMULATOR_SSE_MAX_CONNECTIONS",
    "SIMULATOR_SSE_MAX_CONNECTIONS_PER_RUN",
    "SIMULATOR_REAL_MAX_IN_FLIGHT",
    "SIMULATOR_REAL_MAX_CONSEC_TICK_FAILURES",
    "SIMULATOR_REAL_MAX_TIMEOUTS_PER_TICK",
    "SIMULATOR_REAL_MAX_ERRORS_TOTAL",
    "SIMULATOR_CLEARING_MAX_EDGES_FOR_FX",
    "SIMULATOR_REAL_ENABLE_INJECT",
    "SIMULATOR_REAL_MONEY_REPLAY_ATTEMPTS",
    "SIMULATOR_REAL_MAX_CONSEC_MONEY_NO_PROGRESS",
    "SIMULATOR_REAL_DB_METRICS_EVERY_N_TICKS",
    "SIMULATOR_REAL_DB_BOTTLENECKS_EVERY_N_TICKS",
    "SIMULATOR_REAL_LAST_TICK_WRITE_EVERY_MS",
    "SIMULATOR_REAL_ARTIFACTS_SYNC_EVERY_MS",
    "SIMULATOR_REAL_CLEARING_TIME_BUDGET_MS",
    "SIMULATOR_REAL_CLEARING_HARD_TIMEOUT_SEC",
)


class Settings(CoreSettings):
    # Real-mode SSE viz patches: refresh cached quantiles every N ticks.
    # Higher value = fewer DB scans, less accurate viz_size/viz_width_key.
    SIMULATOR_VIZ_QUANTILE_REFRESH_TICKS: int = 10

    # --- Simulator session (anonymous visitors) ---
    SIMULATOR_SESSION_SECRET: str = "change-me-in-production"
    SIMULATOR_SESSION_TTL_SEC: int = 604800  # 7 days
    SIMULATOR_SESSION_CLOCK_SKEW_SEC: int = 300  # 5 min tolerance
    SIMULATOR_MAX_ACTIVE_RUNS_PER_OWNER: int = 1
    SIMULATOR_CSRF_ORIGIN_ALLOWLIST: str = (
        ""  # comma-separated origins, empty = allow all in dev
    )

    # --- Simulator runtime knobs (024 `T2414.1`: until then raw `os.getenv` reads beside Settings) ---
    # Names and defaults are the ones the raw reads had. So is the parsing: an empty or unparseable value
    # falls back to the default instead of refusing to start (`_lenient_simulator_value`). What changed: they
    # are read with every other setting - from the environment and from `.env` - once, at process start.
    SIMULATOR_ACTIONS_ENABLE: bool = (
        False  # Interact mode; true only for "1", "true", "TRUE", "yes"
    )
    SIMULATOR_SCENARIO_ALLOWLIST: str = (
        ""  # empty: the canonical demo presets; "*"/"all": every scenario
    )
    SIMULATOR_TICK_MS_BASE: int = 1000
    SIMULATOR_ACTIONS_PER_TICK_MAX: int = 20
    SIMULATOR_CLEARING_EVERY_N_TICKS: int = 25
    SIMULATOR_MAX_ACTIVE_RUNS: int = 1
    SIMULATOR_MAX_RUN_RECORDS: int = 200
    SIMULATOR_RUN_PERSIST_EVERY_MS: int = 5000
    SIMULATOR_RUN_PERSIST_DIRTY_EVERY_MS: int = 1000
    SIMULATOR_ARTIFACTS_TTL_HOURS: int = 0
    # 034 S1c: where the simulator keeps its runtime state - `runs/<run_id>/artifacts` and uploaded `scenarios/`.
    # Empty (the default): the checkout's `.local-run/simulator`, as before. A relative path is taken from the
    # repository root, never from the working directory. The directory MUST BE THE SIMULATOR'S OWN: whatever
    # cleans it - the runtime at start when `SIMULATOR_ARTIFACTS_TTL_HOURS` > 0, `scripts/cleanup_simulator_runs.py`
    # - treats every directory under its `runs/` as a run and removes it. Sessions that share a checkout but must
    # not share this state set it; the test tier does (`tests/conftest.py`). One rule turns the value into a
    # path: `simulator_state_dir()` at the end of this module.
    SIMULATOR_STATE_DIR: str = ""
    SIMULATOR_ARTIFACT_SHA_MAX_BYTES: int = 524288
    SIMULATOR_EVENT_BUFFER_SIZE: int = 2000
    SIMULATOR_EVENT_BUFFER_TTL_SEC: int = 600
    SIMULATOR_SSE_SUB_QUEUE_MAX: int = 500
    SIMULATOR_SSE_MAX_CONNECTIONS: int = 50
    SIMULATOR_SSE_MAX_CONNECTIONS_PER_RUN: int = 10
    # 044 stage 2 (decision 2): a run with no SSE subscriber for this long is stopped by its own heartbeat, reason
    # `idle_no_subscribers` (paused runs too; data and artifacts stay). Counted from the last subscriber leaving or the
    # run (re)entering `running`, whichever is later. 0 disables.
    SIMULATOR_RUN_IDLE_STOP_SEC: int = 600
    # None: the runtime's own default (`app/core/simulator/runtime_utils.py`, `REAL_MAX_*_DEFAULT`).
    SIMULATOR_REAL_MAX_IN_FLIGHT: int | None = None
    SIMULATOR_REAL_MAX_CONSEC_TICK_FAILURES: int | None = None
    SIMULATOR_REAL_MAX_TIMEOUTS_PER_TICK: int | None = None
    SIMULATOR_REAL_MAX_ERRORS_TOTAL: int | None = None
    SIMULATOR_CLEARING_MAX_EDGES_FOR_FX: int = 30
    SIMULATOR_REAL_AMOUNT_CAP: Decimal | None = (
        None  # opt-in; positive; applied in each equivalent's step (028)
    )
    SIMULATOR_REAL_ENABLE_INJECT: int = 0  # enabled at >= 1
    SIMULATOR_REAL_MONEY_REPLAY_ATTEMPTS: int = 3
    SIMULATOR_REAL_MAX_CONSEC_MONEY_NO_PROGRESS: int = 10
    SIMULATOR_REAL_DB_METRICS_EVERY_N_TICKS: int = 5
    SIMULATOR_REAL_DB_BOTTLENECKS_EVERY_N_TICKS: int = 10
    SIMULATOR_REAL_LAST_TICK_WRITE_EVERY_MS: int = 500
    SIMULATOR_REAL_ARTIFACTS_SYNC_EVERY_MS: int = 5000
    SIMULATOR_REAL_CLEARING_TIME_BUDGET_MS: int = 0
    SIMULATOR_REAL_CLEARING_HARD_TIMEOUT_SEC: int = 60

    @field_validator(*_LENIENT_SIMULATOR_INTS, mode="before")
    @classmethod
    def _lenient_simulator_value(cls, value: object, info: ValidationInfo) -> object:
        """The rule of the raw reads these replace: empty or not an integer -> the default."""
        text = "" if value is None else str(value).strip()
        try:
            return int(text)
        except ValueError:
            return cls.model_fields[info.field_name].default

    @field_validator("SIMULATOR_ACTIONS_ENABLE", mode="before")
    @classmethod
    def _actions_enable(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        return str(value or "").strip() in {"1", "true", "TRUE", "yes"}

    @field_validator("SIMULATOR_REAL_AMOUNT_CAP", mode="before")
    @classmethod
    def _amount_cap(cls, value: object) -> Decimal | None:
        """Empty, not a number, not finite or not positive -> None (no cap). Not quantized (028 `F-028-32`): the
        planner floors each amount to its equivalent's step, so the cap is applied in that step.
        """
        # One boundary around the whole parse, as the raw read had: quantize() refuses Infinity and 1e100 too.
        try:
            cap = Decimal(str(value if value is not None else "").strip())
            if not cap.is_finite() or cap <= 0:
                return None
            return cap
        except InvalidOperation:
            return None

    def _guardrail_credentials(self) -> None:
        super()._guardrail_credentials()
        self._guardrail_simulator_session_secret()
        self._guardrail_csrf_allowlist()

    def _guardrail_simulator_session_secret(self) -> None:
        """Fail-fast when SIMULATOR_SESSION_SECRET is empty or insecure in non-dev (§4).

        FIX-CR5: also check for empty string (not just "change-me" substring).
        """
        env = (self.ENV or "").strip().lower()
        if env in self._SAFE_ENVS:
            return
        sim_secret = self.SIMULATOR_SESSION_SECRET
        if self._is_unsafe_secret(sim_secret):
            raise RuntimeError(
                "SIMULATOR_SESSION_SECRET must be set to a strong secret in non-dev environment. "
                f"Got ENV={self.ENV!r}. "
                "Set a secure secret via SIMULATOR_SESSION_SECRET env var."
            )

    def _guardrail_csrf_allowlist(self) -> None:
        """Fail-fast if SIMULATOR_CSRF_ORIGIN_ALLOWLIST is empty in non-dev environment.

        Empty allowlist = allow all origins for anon cookie endpoints.
        This is intentional in dev/test but unsafe in production.
        """
        env = (self.ENV or "").strip().lower()
        allowlist_raw = (self.SIMULATOR_CSRF_ORIGIN_ALLOWLIST or "").strip()
        if not allowlist_raw:
            if env in self._SAFE_ENVS:
                return
            raise RuntimeError(
                "SIMULATOR_CSRF_ORIGIN_ALLOWLIST must be set in non-dev environment. "
                f"Got ENV={self.ENV!r}. "
                "Set explicit origins via SIMULATOR_CSRF_ORIGIN_ALLOWLIST env var."
            )
        normalized_origins: list[str] = []
        for entry_index, raw_origin in enumerate(allowlist_raw.split(","), start=1):
            normalized_origin = canonicalize_http_origin(raw_origin)
            if normalized_origin is None:
                raise RuntimeError(
                    "SIMULATOR_CSRF_ORIGIN_ALLOWLIST "
                    f"entry {entry_index} is invalid. "
                    "Each entry must be an exact HTTP(S) origin with scheme, host, "
                    "and optional port, without credentials, embedded whitespace, path "
                    "(including a trailing slash), query, or fragment."
                )
            if normalized_origin not in normalized_origins:
                normalized_origins.append(normalized_origin)
        self.SIMULATOR_CSRF_ORIGIN_ALLOWLIST = ",".join(normalized_origins)


settings = Settings()


def simulator_state_dir() -> Path:
    """The simulator's runtime state directory: THE ONE RULE that turns `SIMULATOR_STATE_DIR` into a path.

    Empty: `.local-run/simulator` of the repository this file belongs to, as before the setting existed. Relative:
    taken from that repository root, never from the working directory. Absolute: as given.

    WHY IT LIVES HERE (034 S1c, review of `a08f85a4`). The runtime asks through
    `app.core.simulator.runtime_utils.local_state_dir()`, which delegates to this. The scripts that only need the
    path - `scripts/cleanup_simulator_runs.py`, `scripts/check_latest_simulator_artifacts.py` - must NOT import
    anything from `app.core.simulator`: that package's `__init__` builds the runtime singleton, whose constructor
    applies the start-up cleanup of run directories. A script that imported the rule from there deleted old runs
    before it had read its own arguments. This module never imports the simulator runtime.
    """

    configured = str(settings.SIMULATOR_STATE_DIR or "").strip()
    repository_root = (
        Path(__file__).resolve().parents[1]
    )  # app/config.py -> the repository root
    if not configured:
        return repository_root / ".local-run" / "simulator"
    path = Path(configured)
    return path if path.is_absolute() else repository_root / path
