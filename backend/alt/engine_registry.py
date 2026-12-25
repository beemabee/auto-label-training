"""Which engine does which job. Phase 2 swaps the mock engines for real ones here, and nowhere else.

Everything returned is one of the interfaces in engines.py. `SIMULATED` adds a warning wherever results of a mock
engine reach the user, because in real mode they sit next to real data. Remove it when the last mock is gone.
"""

from __future__ import annotations

from typing import Literal

from .engines import Advisor, AutoLabeler, Trainer
from .mock_engines import MockAdvisor, MockAutoLabeler, MockTrainer

ADVISOR: Literal["claude", "local", "mock"] = "mock"
SIMULATED = "Simulated"


def advisor(name: str) -> Advisor:
    """`name` was stored when the user asked for suggestions. A different engine now means the user never agreed
    to it, so refuse: in particular, never fall back to one that sends frames off this computer."""
    if name != ADVISOR or name != "mock":
        raise ValueError(f"The suggestion engine {name} is not available. Ask for suggestions again.")
    return MockAdvisor()


def auto_labeler() -> AutoLabeler:
    return MockAutoLabeler()


def trainer(family: str) -> Trainer:
    return MockTrainer(family)
