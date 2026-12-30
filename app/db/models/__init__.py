"""Register the full development metadata for create_all and Alembic."""

from . import core_models
from .core_models import *  # noqa: F403
from .simulator_storage import (
    SimulatorRun,
    SimulatorRunMetric,
    SimulatorRunBottleneck,
    SimulatorRunArtifact,
)

__all__ = [
    *core_models.__all__,
    "SimulatorRun",
    "SimulatorRunMetric",
    "SimulatorRunBottleneck",
    "SimulatorRunArtifact",
]
