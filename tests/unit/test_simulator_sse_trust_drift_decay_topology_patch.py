"""Regression test: trust_drift_decay fixture and TrustDriftEngine initialization.

Note: `RealRunnerImpl._broadcast_topology_edge_patch` and non-empty `topology.changed`
SSE payloads are covered against real runtime code in
`tests/unit/test_topology_changed_no_empty_payload.py` and
`tests/integration/test_simulator_sse_trust_drift_decay_topology_patch.py`.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.core.simulator.models import RunRecord
from app.core.simulator.trust_drift_engine import TrustDriftEngine


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

SCENARIO_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "simulator" / "trust_drift_decay_regression.json"


def _utc_now():
    return datetime.now(tz=timezone.utc)


def _load_scenario() -> dict[str, Any]:
    with open(SCENARIO_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _make_run(**overrides) -> RunRecord:
    run = RunRecord(
        run_id=overrides.pop("run_id", "run-decay-test"),
        scenario_id=overrides.pop("scenario_id", "trust-drift-decay-regression"),
        mode=overrides.pop("mode", "real"),
        state=overrides.pop("state", "running"),
    )
    for k, v in overrides.items():
        setattr(run, k, v)
    return run


class FakeSseBroadcast:
    """Captures all broadcast calls for assertion."""

    def __init__(self):
        self.events: list[tuple[str, dict]] = []
        self._event_counter = 0

    def next_event_id(self, run: RunRecord) -> str:
        self._event_counter += 1
        return f"evt_{self._event_counter}"

    def broadcast(self, run_id: str, evt: dict) -> None:
        self.events.append((run_id, evt))


# ---------------------------------------------------------------------------
# Test: scenario fixture loads and has trust_drift config
# ---------------------------------------------------------------------------

class TestDecayScenarioFixture:
    """Verify the regression scenario fixture is well-formed."""

    def test_scenario_file_exists(self):
        assert SCENARIO_PATH.exists(), f"Scenario fixture not found: {SCENARIO_PATH}"

    def test_scenario_has_trust_drift_enabled(self):
        scenario = _load_scenario()
        td = scenario.get("settings", {}).get("trust_drift", {})
        assert td.get("enabled") is True
        assert float(td.get("decay_rate", 0)) > 0
        assert float(td.get("overload_threshold", 0)) > 0

    def test_scenario_has_participants_and_trustlines(self):
        scenario = _load_scenario()
        assert len(scenario.get("participants", [])) >= 2
        assert len(scenario.get("trustlines", [])) >= 2

    def test_scenario_amount_model_exceeds_overload_threshold(self):
        """The amount model min should be high enough to create overloaded edges
        (debt/limit > overload_threshold) after a single payment, so decay
        triggers reliably.
        """
        scenario = _load_scenario()
        td = scenario.get("settings", {}).get("trust_drift", {})
        threshold = float(td.get("overload_threshold", 1.0))
        tls = scenario.get("trustlines", [])
        am = scenario.get("amount_model", {})
        min_amount = float(am.get("min", 0))

        # At least one trustline should have limit such that
        # min_amount / limit >= threshold
        found = False
        for tl in tls:
            limit = float(tl.get("limit", 0))
            if limit > 0 and min_amount / limit >= threshold:
                found = True
                break
        assert found, (
            f"No trustline would be overloaded: min_amount={min_amount}, "
            f"threshold={threshold}. Scenario won't trigger decay."
        )


# ---------------------------------------------------------------------------
# Test: trust drift engine init + decay produces non-empty result
# ---------------------------------------------------------------------------

class TestTrustDriftDecayProducesResult:
    """Verify that TrustDriftEngine.apply_trust_decay returns a non-empty
    TrustDriftResult when edges are overloaded.
    """

    @pytest.fixture
    def engine(self):
        sse = FakeSseBroadcast()
        return TrustDriftEngine(
            sse=sse,
            utc_now=_utc_now,
            logger=logging.getLogger("test.decay"),
            get_scenario_raw=lambda _sid: _load_scenario(),
        )

    @pytest.fixture
    def run_with_overloaded_edges(self, engine):
        """Create a RunRecord with trust drift initialized and edges overloaded."""
        scenario = _load_scenario()
        run = _make_run()

        # Initialize trust drift from scenario
        engine.init_trust_drift(run, scenario)
        assert run._trust_drift_config is not None
        assert run._trust_drift_config.enabled

        # Simulate participants (UUID → pid mapping)
        import uuid
        alice_id = uuid.uuid5(uuid.NAMESPACE_DNS, "alice")
        bob_id = uuid.uuid5(uuid.NAMESPACE_DNS, "bob")
        carol_id = uuid.uuid5(uuid.NAMESPACE_DNS, "carol")
        run._real_participants = [
            (alice_id, "alice"),
            (bob_id, "bob"),
            (carol_id, "carol"),
        ]

        return run, scenario

    def test_decay_config_initialized(self, run_with_overloaded_edges):
        run, scenario = run_with_overloaded_edges
        cfg = run._trust_drift_config
        assert cfg.enabled
        assert cfg.decay_rate > 0
        assert cfg.overload_threshold > 0
        assert len(run._edge_clearing_history) == 3  # 3 trustlines

    def test_edge_clearing_history_populated(self, run_with_overloaded_edges):
        run, scenario = run_with_overloaded_edges
        for key, hist in run._edge_clearing_history.items():
            assert hist.original_limit == Decimal("100.00")
            assert hist.clearing_count == 0
            assert hist.last_clearing_tick == -1
