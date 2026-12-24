"""A_blend — the average of three forecasters on A's inputs plus ownership and transfers (DL-104).

Per position, given he plays, a player's points are the plain average of three members' estimates:

- **components**: A's own model (:mod:`fpl_dof.shadow.a`), each event priced by the rules, fitted
  more cautiously (``forecast.a_blend``: more, smaller steps on shallower, penalised trees);
- **direct**: one boosted model of the points themselves;
- **linear**: a ridge regression on the same features, each spread to a normal shape first.

The three err differently, so their average errs less than any one. They share one P(play), the
component model's, scaled by availability news as every challenger's is. The direct and linear
members learn points per fixture without the defensive-contribution award, which A's classifier adds
back, because the award is recorded only from 2025/26.

**Ownership and transfers.** Eight features beside A's (:func:`specs`): the share of managers who
own him and its change since his last gameweek, his net transfers and his sales against last
gameweek's owners, his purchases per manager, and last gameweek's values of the first three. FPL
counts them at the deadline, so they are knowable for the gameweek they label. For the gameweek
being decided they come from the latest ``price_history`` capture since the previous deadline and
no later than the run (:func:`crowd_now`); with none there is no advice, never a forecast without
them (DP-15).

**Wide.** With ``forecast.a_blend.wide`` on, the strategy ``a_blend_wide`` also reads the fuller
inputs of :mod:`fpl_dof.shadow.a_wide`, and its component member takes each club's goals from the
model there (DL-105). Nothing else differs.

**Variance (Invariant 6).** A's component variance plus the variance of the three members' means:
the spread of a mixture that trusts each member equally, so never less than A's.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

import numpy as np
import pandas as pd

from fpl_dof.config.models import ABlendConfig, ForecastConfig
from fpl_dof.forecast import baselines, live
from fpl_dof.forecast.baselines import FittedBaseline
from fpl_dof.forecast.entry import Forecast
from fpl_dof.forecast.features import (
    CROWD_COLUMNS,
    TARGET,
    FeatureSpec,
    Knowability,
    assert_no_look_ahead,
)
from fpl_dof.forecast.fit import ColdStartError
from fpl_dof.forecast.inputs import ForecastInputs, MissingInputError
from fpl_dof.rules.models import GameRules, Position
from fpl_dof.shadow import a, a_wide, c1
from fpl_dof.shadow.fitting import fit_all
from fpl_dof.silver.tables import Table

MODEL_NAME = "a_blend_crowd"

#: The share of managers who own him: given for the gameweek being decided, else worked out from
#: ``selected_by``.
OWNERSHIP = "ownership"
#: The features made from them (:func:`crowd_features`).
CROWD_FEATURES = (
    "own_last",
    "sold_last",
    "net_last",
    "own_now",
    "own_change",
    "net_now",
    "sold_now",
    "bought_now",
)


def specs(config: ABlendConfig) -> tuple[FeatureSpec, ...]:
    """A's features and the crowd's, each with the moment it becomes knowable."""
    at, before = Knowability.AT_DEADLINE, Knowability.BEFORE_DEADLINE
    bought, sold = ("transfers_in", "selected_by"), ("transfers_out", "selected_by")
    net = ("transfers_in", "transfers_out", "selected_by")
    return (
        *a.specs(config),
        FeatureSpec("own_last", before, "Log ownership, his last gameweek", ("selected_by",)),
        FeatureSpec("sold_last", before, "Sales per owner, his last gameweek", sold),
        FeatureSpec("net_last", before, "Net transfers per owner, his last gameweek", net),
        FeatureSpec("own_now", at, "Log of the share of managers who own him", ("selected_by",)),
        FeatureSpec("own_change", at, "Change in log ownership", ("selected_by",)),
        FeatureSpec("net_now", at, "Net transfers per owner last gameweek", net),
        FeatureSpec("sold_now", at, "Sales per owner last gameweek", sold),
        FeatureSpec("bought_now", at, "Log of purchases per manager", bought),
        *(a_wide.specs(config.wide) if config.wide.enabled else ()),
    )


def input_features(config: ABlendConfig) -> tuple[str, ...]:
    return tuple(s.name for s in specs(config) if s.is_input)


def managers(history: pd.DataFrame, squad_size: int) -> pd.Series:
    """Managers in the game at each ``(season, gameweek)``: all ownership over ``squad_size``, since
    every squad is full. The most seen so far, because a club without a fixture has no rows and the
    game only grows."""
    weekly = history.drop_duplicates(["season", "gameweek", "player_code"])
    counted = weekly["selected_by"].astype(float).groupby([weekly["season"], weekly["gameweek"]])
    total = counted.sum(min_count=1) / squad_size
    return total.groupby(level="season").cummax()


def crowd_features(
    past: pd.DataFrame, upcoming: pd.DataFrame, *, config: ABlendConfig, squad_size: int
) -> pd.DataFrame:
    """The eight crowd features by ``key`` (C1's season and player) and ``gameweek``.

    ``*_last`` read only the player's previous gameweek of the season. A gameweek being forecast
    counts managers as at the last one played.
    """
    given = [*CROWD_COLUMNS, OWNERSHIP]
    rows = pd.concat([past, upcoming], ignore_index=True)
    rows = rows.assign(**{c: rows[c].astype(float) if c in rows else np.nan for c in given})
    keys = ["season", "player_code", "gameweek"]
    d = rows.groupby(keys, as_index=False)[given].first().sort_values(keys, ignore_index=True)

    weeks = pd.MultiIndex.from_frame(d[["season", "gameweek"]])
    played = managers(past, squad_size).reindex(weeks.unique().sort_values())
    size = played.groupby(level="season").ffill().reindex(weeks).to_numpy(dtype=float)

    share = d[OWNERSHIP].fillna(d["selected_by"] / size)
    d["own_now"] = np.log(share.clip(lower=config.ownership_floor))
    owners = d.groupby(["season", "player_code"])["selected_by"].shift(1)
    owners = owners.clip(lower=config.owners_floor)
    d["net_now"] = ((d["transfers_in"] - d["transfers_out"]) / owners).clip(
        config.net_transfers_minimum, config.net_transfers_maximum
    )
    d["sold_now"] = (d["transfers_out"] / owners).clip(0.0, 1.0)
    d["bought_now"] = np.log1p(d["transfers_in"] / size * config.purchases_per_managers)
    previous = d.groupby(["season", "player_code"])[["own_now", "sold_now", "net_now"]].shift(1)
    d[["own_last", "sold_last", "net_last"]] = previous.to_numpy()
    d["own_change"] = d["own_now"] - d["own_last"]
    d["key"] = d["season"] + "|" + d["player_code"].astype(str)
    return d[["key", "gameweek", *CROWD_FEATURES]]


def build_features(
    past: pd.DataFrame,
    upcoming: pd.DataFrame,
    *,
    as_of: pd.Timestamp,
    config: ABlendConfig,
    rules: GameRules,
) -> pd.DataFrame:
    """A's feature rows with the crowd's features beside them, and the wide ones when enabled."""
    g = a.build_features(past, upcoming, as_of=as_of, config=config, rules=rules)
    crowd = crowd_features(past, upcoming, config=config, squad_size=rules.squad.size)
    g = g.merge(crowd, on=["key", "gameweek"], how="left")
    if not config.wide.enabled:
        return g
    return a_wide.add_features(g, past, upcoming, as_of=as_of, config=config.wide, rules=rules)


@dataclass(frozen=True, slots=True)
class Members:
    """One position's fitted members, and the features they read."""

    features: tuple[str, ...]
    components: dict[str, Any]
    direct: Any
    linear: Any


#: The two members that are one model each, beside the component model's own.
DIRECT, LINEAR = "direct", "linear"


def _direct(kw: dict[str, Any], x: pd.DataFrame, points: pd.Series) -> Any:
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(**kw).fit(x, points)


def _linear(config: ABlendConfig, x: pd.DataFrame, points: pd.Series) -> Any:
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import RidgeCV
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import QuantileTransformer

    return make_pipeline(
        SimpleImputer(strategy="median"),
        QuantileTransformer(
            n_quantiles=min(config.linear_quantiles, len(x)),
            output_distribution="normal",
            random_state=config.seed,
        ),
        RidgeCV(alphas=config.linear_penalties),
    ).fit(x, points)


@dataclass(frozen=True, slots=True)
class FittedABlend:
    """The three members fitted per position on everything played before ``as_of``, B0 on the same
    rows, and the crowd as captured for the gameweek being decided (``None`` in the harness, whose
    rows carry their own)."""

    config: ABlendConfig
    rules: GameRules
    as_of: pd.Timestamp
    past: pd.DataFrame
    members: dict[str, Members]
    b0: FittedBaseline
    club_goals: a_wide.ClubGoals | None = None
    crowd: pd.DataFrame | None = None

    def rebased(self, past: pd.DataFrame, as_of: pd.Timestamp) -> FittedABlend:
        """These weights, predicting at an earlier deadline from ``past`` (ORC-13, DL-97)."""
        return dataclasses.replace(self, past=past, as_of=c1.utc_deadline(as_of))

    def predict(self, upcoming: pd.DataFrame) -> pd.DataFrame:
        """``player_code``, ``p_play``, ``mean_if_play`` and ``sd_if_play`` for each player."""
        if self.crowd is not None:
            upcoming = upcoming.merge(self.crowd, on="player_code", how="left")
        missing = {c: np.nan for c in a.OUTCOMES if c not in upcoming.columns}
        g = build_features(
            self.past,
            upcoming.assign(**missing),
            as_of=self.as_of,
            config=self.config,
            rules=self.rules,
        )
        assert_no_look_ahead(g, self.past, as_of=self.as_of)
        rows = g[g[c1.UPCOMING]].reset_index(drop=True)
        table = a.component_table(
            rows,
            {position: m.components for position, m in self.members.items()},
            {position: m.features for position, m in self.members.items()},
            self.config,
            self.rules,
            club_rows=None if self.club_goals is None else self.club_goals.replace_rates(rows),
        )
        component, variance = a.points_given_play(table, rows["position"], self.rules)
        means = pd.DataFrame({"components": component, "direct": 0.0, "linear": 0.0})
        for position, m in self.members.items():
            mask = rows["position"] == position
            if not mask.any():
                continue
            x = rows.loc[mask, list(m.features)]
            points = self.rules.scoring.defensive_contribution[Position(position)]
            award = points * table.loc[mask, a.AWARD]
            for name, model in (("direct", m.direct), ("linear", m.linear)):
                means.loc[mask, name] = model.predict(x) * table.loc[mask, "nfix"] + award
        spread = means.var(axis=1, ddof=0)
        return pd.DataFrame(
            {
                "player_code": rows["player_code"],
                "p_play": table["p_play"],
                "mean_if_play": means.mean(axis=1),
                "sd_if_play": np.sqrt(variance + spread),
            }
        )


def _informative(rows: pd.DataFrame, features: Sequence[str]) -> tuple[str, ...]:
    """The features with more than one value in ``rows``: a constant teaches nothing, and the
    boosted fit refuses a column with no value at all."""
    return tuple(f for f in features if rows[f].nunique() > 1)


def fit_as_of(
    past: pd.DataFrame,
    as_of: pd.Timestamp,
    config: ABlendConfig,
    rules: GameRules,
    crowd: pd.DataFrame | None = None,
) -> FittedABlend:
    """Fit the members on ``past``, every row of which must have kicked off before ``as_of``."""
    read = (*CROWD_COLUMNS, *(a_wide.INDICES if config.wide.enabled else ()))
    unrecorded = [c for c in read if c not in past or past[c].isna().all()]
    if unrecorded:
        raise MissingInputError(
            f"the history records no {', '.join(unrecorded)}; rebuild silver (DL-104, DL-105)",
            (Table.PLAYER_GAMEWEEK.value,),
        )
    moment = c1.utc_deadline(as_of)
    g = build_features(past, past.iloc[:0], as_of=moment, config=config, rules=rules)
    assert_no_look_ahead(g, past, as_of=moment)
    train = g[g.gp > 0]
    if train.empty:
        raise ColdStartError("A_blend has no player with an earlier gameweek to learn from")
    kw: dict[str, Any] = {
        "max_iter": config.max_iter,
        "learning_rate": config.learning_rate,
        "min_samples_leaf": config.min_samples_leaf,
        "max_leaf_nodes": config.max_leaf_nodes,
        "l2_regularization": config.l2_regularization,
        "max_features": config.max_features,
        "early_stopping": config.early_stopping,
        "random_state": config.seed,
    }
    fits: dict[tuple[str, str], partial[Any]] = {}
    read_by: dict[str, tuple[str, ...]] = {}
    for position in Position:
        rows = train[train.position == position.value]
        played = rows[rows.minutes > 0]
        if played.empty:
            continue
        features = _informative(played, input_features(config))
        components = a.component_fits(rows, position, features, kw, config, rules)
        # The award is learnt apart, where it is recorded; taken out only where it is added back.
        points = played[TARGET].astype(float)
        if a.AWARD in components:
            award = rules.scoring.defensive_contribution[position]
            points = points - award * played[a.AWARD].fillna(0.0)
        points = points / played.nfix.clip(lower=1)
        x = played[list(features)]
        fits |= {(position.value, name): fit for name, fit in components.items()}
        fits[position.value, DIRECT] = partial(_direct, kw, x, points)
        fits[position.value, LINEAR] = partial(_linear, config, x, points)
        read_by[position.value] = features
    fitted = fit_all(fits, rows=len(train), config=config)
    members = {
        position: Members(
            features=features,
            components={
                name: model
                for (where, name), model in fitted.items()
                if where == position and name not in (DIRECT, LINEAR)
            },
            direct=fitted[position, DIRECT],
            linear=fitted[position, LINEAR],
        )
        for position, features in read_by.items()
    }
    return FittedABlend(
        config=config,
        rules=rules,
        as_of=moment,
        past=past,
        members=members,
        b0=baselines.fit_b0(train, TARGET),
        club_goals=a_wide.ClubGoals.fit(train, config) if config.wide.enabled else None,
        crowd=crowd,
    )


def crowd_now(inputs: ForecastInputs, gameweek: int) -> pd.DataFrame:
    """Each player's ownership share and transfers so far for ``gameweek``, from the latest
    ``price_history`` capture knowable at the run.

    FPL restarts its transfer counts at each deadline, so a capture from before the last one
    describes another gameweek and is never used.
    """
    prices = inputs.price_history
    if prices is not None and not prices.empty:
        gameweeks = inputs.gameweeks
        earlier = gameweeks.loc[gameweeks["gameweek"] < gameweek, "deadline_time"]
        seen = prices[prices["observed_at"] <= pd.Timestamp(inputs.as_of)]
        if not earlier.empty:
            seen = seen[seen["observed_at"] > earlier.max()]
        latest = seen[seen["observed_at"] == seen["observed_at"].max()]
        if not latest.empty:
            return pd.DataFrame(
                {
                    "player_code": latest["player_code"].to_numpy(),
                    OWNERSHIP: latest["selected_by_percent"].to_numpy(dtype=float) / 100,
                    "transfers_in": latest["transfers_in_event"].to_numpy(dtype=float),
                    "transfers_out": latest["transfers_out_event"].to_numpy(dtype=float),
                }
            )
    raise MissingInputError(
        f"no ownership or transfers captured for gameweek {gameweek} since the last deadline",
        (Table.PRICE_HISTORY.value,),
    )


def forecast(
    inputs: ForecastInputs,
    rules: GameRules,
    config: ForecastConfig,
    *,
    fitted: FittedABlend | None = None,
) -> Forecast:
    """The blend's forecast frame for the gameweek being decided, or
    :class:`~fpl_dof.forecast.inputs.MissingInputError` when its crowd was not captured. Given
    ``fitted``, those weights read these inputs' crowd."""
    gameweek, _, _ = live.next_deadline(inputs.gameweeks, config, as_of=inputs.as_of)
    crowd = crowd_now(inputs, gameweek)
    return c1.forecast_with(
        inputs,
        rules,
        config,
        MODEL_NAME,
        lambda past, cutoff: fit_as_of(past, cutoff, config.a_blend, rules, crowd),
        fitted=None if fitted is None else dataclasses.replace(fitted, crowd=crowd),
    )


class ABlendPredictor(c1.C1Predictor):
    """The blend behind the walk-forward harness's interface; the fold's rows carry the crowd as
    recorded at that deadline."""

    name = MODEL_NAME
    deadline_columns = CROWD_COLUMNS

    def _fit(self, past: pd.DataFrame, moment: pd.Timestamp) -> c1.Fitted:
        return fit_as_of(past, moment, self.config.a_blend, self.rules)


__all__ = [
    "MODEL_NAME",
    "OWNERSHIP",
    "ABlendPredictor",
    "FittedABlend",
    "Members",
    "build_features",
    "crowd_features",
    "crowd_now",
    "fit_as_of",
    "forecast",
    "input_features",
    "managers",
    "specs",
]
