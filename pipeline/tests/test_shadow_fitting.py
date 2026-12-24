"""DL-105 — fitting models side by side changes how long a run takes, and nothing else."""

from __future__ import annotations

import multiprocessing
import os
from concurrent.futures.process import BrokenProcessPool
from functools import partial
from typing import Any

import joblib
import numpy as np
import pandas as pd
import pytest

from fpl_dof.config.models import ABlendConfig, AConfig, AWideConfig
from fpl_dof.rules.models import GameRules
from fpl_dof.shadow import a, a_blend
from fpl_dof.shadow.fitting import fit_all
from test_c1 import _with_prior
from test_decide import HORIZON, _snapshot

SIDE_BY_SIDE = {"fit_workers": 2, "parallel_fit_minimum_rows": 0}


def _where(target: list[int]) -> int:
    return os.getpid()


def _fit(rows: int = 10, **over: int) -> dict[str, Any]:
    config = AConfig(**{**SIDE_BY_SIDE, **over})
    jobs = {"b": partial(_where, [0]), "a": partial(_where, [0, 0])}
    return fit_all(jobs, rows=rows, config=config)


def test_workers_are_used_only_where_they_pay(monkeypatch: pytest.MonkeyPatch) -> None:
    here = os.getpid()
    got = _fit()
    assert list(got) == ["b", "a"] and here not in got.values()
    assert set(_fit(fit_workers=1).values()) == {here}
    assert set(_fit(rows=9, parallel_fit_minimum_rows=10).values()) == {here}
    monkeypatch.setattr(multiprocessing, "parent_process", lambda: object())  # already a worker
    assert set(_fit().values()) == {here}


def test_a_lost_worker_costs_time_not_the_forecast(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def __init__(self, **_: Any) -> None: ...

        def __call__(self, jobs: Any) -> Any:
            raise BrokenProcessPool("killed")

    monkeypatch.setattr(joblib, "Parallel", Broken)
    assert set(_fit().values()) == {os.getpid()}


def test_a_model_is_the_same_wherever_it_was_fitted(game_rules: GameRules) -> None:
    inputs = _with_prior(_snapshot(game_rules)[0])
    past, moment = inputs.player_gameweek, pd.Timestamp(inputs.as_of)
    assert past is not None
    upcoming = past[(past["season"] == game_rules.season) & (past["gameweek"] == 4)].assign(
        gameweek=HORIZON[0]
    )
    wide = AWideConfig(enabled=True)
    for fit in (
        lambda over: a.fit_as_of(past, moment, AConfig(**over), game_rules),
        lambda over: a_blend.fit_as_of(past, moment, ABlendConfig(wide=wide, **over), game_rules),
    ):
        together, apart = fit(SIDE_BY_SIDE).predict(upcoming), fit({}).predict(upcoming)
        numbers = together.select_dtypes("number").columns
        np.testing.assert_allclose(together[numbers], apart[numbers], rtol=1e-9)
