"""What a forecast model is given. One shape, whichever model runs.

Both expected-points models read from the same silver tables; they disagree only about which of
them they need. Keeping the container common means the forecast stage assembles its inputs once and
the choice of model is a choice of function, not a second assembly of the same data — which is the
sort of duplication that ends with two models being fed subtly different worlds.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import pandas as pd


class MissingInputError(ValueError):
    """A forecast cannot run because silver tables it needs hold nothing for the gameweek decided.

    ``tables`` names them, so the week stage can say which source is awaited without naming one
    (ORC-07): only ``sources/`` maps a table to its source (Invariant 1).
    """

    # The default lets pickle rebuild it from ``args`` (the message), then restore ``tables`` from
    # its state, so it survives the replay's worker processes (run_isolated).
    def __init__(self, message: str, tables: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.tables = tables


@dataclass(frozen=True, slots=True)
class ForecastInputs:
    """Silver tables, as the forecast sees them.

    ``player_gameweek`` and ``metrics`` are optional because both are legitimately absent: there are
    no per-gameweek rows for a season nobody has played yet, and no advanced metrics unless a source
    that supplies them is enabled. ``xp_v1`` needs the first and the cold-start ``xp_v0`` does not,
    which is exactly the condition that decides which model publishes (DL-46).
    """

    players: pd.DataFrame
    teams: pd.DataFrame
    fixtures: pd.DataFrame
    gameweeks: pd.DataFrame
    history: pd.DataFrame
    """Per-*season* career totals. The cold-start model's whole evidence base."""

    as_of: dt.datetime
    """The run's one clock instant (PIPE-12): which gameweek is decided, and what was knowable."""

    player_gameweek: pd.DataFrame | None = None
    """Per-gameweek rows for the current season. What M1-M8 are fitted on."""

    metrics: pd.DataFrame | None = None
    """The conformed advanced table, when a source supplies one. Feeds the prior-season prior."""

    match_odds: pd.DataFrame | None = None
    """Silver ``team_match_expectation``: every capture of every fixture's market expectations,
    for this season and the seasons before it. What A_odds reads; absent unless an odds source
    is enabled."""

    price_history: pd.DataFrame | None = None
    """Silver ``price_history``: each capture of every player's ownership and of the transfers made
    since the last deadline. What the A blend reads for the gameweek being decided (DL-104)."""


__all__ = ["ForecastInputs"]
