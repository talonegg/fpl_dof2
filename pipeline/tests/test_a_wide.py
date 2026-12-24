"""DL-105 — the A blend on fuller inputs: the same model as ``a_blend``, reading more.

Its features must be what they say, read nothing after the deadline they are stamped with, and come
out the same for a gameweek being forecast as for that gameweek once it is history; the lean blend
must be untouched by them.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import numpy as np
import pandas as pd
import pytest

from fpl_dof.config.models import ABlendConfig, AWideConfig
from fpl_dof.factory.registry import ForecastInputs, MissingInputError, load_strategy
from fpl_dof.forecast.backtest import OUTCOME_COLUMNS, fold_rows
from fpl_dof.optimise.frame import validate_forecast_frame
from fpl_dof.rules.models import GameRules
from fpl_dof.shadow import a, a_blend, a_wide, c1
from fpl_dof.silver.tables import Table
from test_c1 import _with_prior
from test_decide import _forecast_config, _snapshot

WIDE = AWideConfig(enabled=True)
CONFIG = ABlendConfig(wide=WIDE)
NAMES = [s.name for s in a_wide.specs(WIDE)]


def _history(inputs: ForecastInputs) -> pd.DataFrame:
    assert inputs.player_gameweek is not None
    return inputs.player_gameweek


def _as_upcoming(rows: pd.DataFrame) -> pd.DataFrame:
    """Played rows as the rows to forecast: no outcome, no kickoff."""
    unknown = [*c1.ROLL_SRC, *a.OUTCOMES, *a_wide.INDICES, *a_wide.DEFENSIVE, *a_wide.CARDS]
    return rows.drop(columns=["kickoff_time"]).assign(**dict.fromkeys(unknown, np.nan))


def _build(past: pd.DataFrame, upcoming: pd.DataFrame, moment: Any, rules: GameRules) -> Any:
    g = a_blend.build_features(
        past, upcoming, as_of=pd.Timestamp(moment), config=CONFIG, rules=rules
    )
    return g.set_index(["season", "player_code", "gameweek"]).sort_index()


@pytest.fixture
def seasons(game_rules: GameRules) -> pd.DataFrame:
    """Two seasons of the decision fixture, with a booking or two."""
    history = _history(_with_prior(_snapshot(game_rules)[0]))
    booked = (history["player_id"] % 3 == 0).astype(int)
    return history.assign(yellow_cards=booked, red_cards=0).reset_index(drop=True)


# --- the strategy ---------------------------------------------------------------------------------


def test_it_is_the_lean_blend_with_one_switch_on() -> None:
    lean, wide = load_strategy("a_blend"), load_strategy("a_blend_wide")
    assert wide.published and wide.role == "experiment"
    assert wide.forecaster.config == {"a_blend": {"wide": {"enabled": True}}}
    same = wide.forecaster.model_copy(update={"config": lean.forecaster.config})
    assert same == lean.forecaster
    assert (wide.policy, wide.requires) == (lean.policy, lean.requires)
    assert not ABlendConfig().wide.enabled
    assert set(a_blend.input_features(CONFIG)) - set(a_blend.input_features(ABlendConfig())) == set(
        NAMES
    )


def test_it_forecasts_a_valid_frame_unlike_the_lean_blends_twice_the_same(
    game_rules: GameRules,
) -> None:
    inputs = _with_prior(_snapshot(game_rules)[0])
    frames = [
        load_strategy(s).forecast(inputs, game_rules, _forecast_config()).frame
        for s in ("a_blend_wide", "a_blend_wide", "a_blend")
    ]
    frame = validate_forecast_frame(frames[0])
    assert set(frame["strategy"]) == {"a_blend_wide"}
    assert (frame["xp_next"] > 0).any() and (frame["xp_next_sd"] > 0).any()
    pd.testing.assert_frame_equal(frames[0], frames[1])
    assert not frames[0]["xp_next"].equals(frames[2]["xp_next"])


def test_silver_without_the_indices_stops_only_the_wide_blend(game_rules: GameRules) -> None:
    inputs, _ = _snapshot(game_rules)
    old = dataclasses.replace(inputs, player_gameweek=_history(inputs).drop(columns="threat"))
    with pytest.raises(MissingInputError, match="threat; rebuild silver") as failed:
        load_strategy("a_blend_wide").forecast(old, game_rules, _forecast_config())
    assert failed.value.tables == (Table.PLAYER_GAMEWEEK.value,)
    assert not load_strategy("a_blend").forecast(old, game_rules, _forecast_config()).frame.empty


def test_the_predictor_scores_a_fold(game_rules: GameRules) -> None:
    inputs, _ = _snapshot(game_rules)
    history = _history(inputs)
    deadline = pd.Timestamp(history.loc[history["gameweek"] == 4, "kickoff_time"].min())
    fold = fold_rows(history, game_rules.season, 4, deadline, _forecast_config().forecast)
    visible = fold.drop(columns=list(OUTCOME_COLUMNS), errors="ignore")
    predictor = load_strategy("a_blend_wide").predictor(game_rules, _forecast_config())
    predictor.fit_as_of(history, deadline, season=game_rules.season)
    got = predictor.predict(visible, gameweek=4)
    assert got.index.equals(visible.index) and got.notna().all() and (got != 0).any()


# --- the features ---------------------------------------------------------------------------------


def test_a_gameweek_reads_the_same_before_it_is_played_as_after(
    seasons: pd.DataFrame, game_rules: GameRules
) -> None:
    """Invariant 5, and no gap between fitting and forecasting: every wide feature of gameweek 4,
    built with its outcome unknown, equals the one built once it is history."""
    mask = (seasons["season"] == game_rules.season) & (seasons["gameweek"] == 4)
    now, before = seasons[mask], seasons[~mask]
    moment = pd.to_datetime(now["kickoff_time"], utc=True).min()
    forecast = _build(before, _as_upcoming(now), moment, game_rules)
    later = moment + pd.Timedelta(days=10)
    played = _build(seasons, seasons.iloc[:0], later, game_rules)
    week = (game_rules.season, slice(None), 4)
    pd.testing.assert_frame_equal(forecast.loc[week, NAMES], played.loc[week, NAMES])


def test_a_players_features_read_no_later_gameweek(
    seasons: pd.DataFrame, game_rules: GameRules
) -> None:
    last = (seasons["season"] == game_rules.season) & (seasons["gameweek"] == 4)
    outcomes = [c for c in (*c1.ROLL_SRC, *a_wide.INDICES, *a_wide.CARDS) if c != "minutes"]
    after = seasons.copy()
    after.loc[last, outcomes] = after.loc[last, outcomes] + 50
    moment, nothing = "2027-06-01T00:00Z", seasons.iloc[:0]
    got = _build(after, nothing, moment, game_rules)
    pd.testing.assert_frame_equal(got[NAMES], _build(seasons, nothing, moment, game_rules)[NAMES])


def test_career_form_crosses_seasons_and_season_form_does_not(
    seasons: pd.DataFrame, game_rules: GameRules
) -> None:
    g = _build(seasons, seasons.iloc[:0], "2027-06-01T00:00Z", game_rules)
    first = g.loc[(game_rules.season, slice(None), 1)]
    assert first["career_total_points_8"].notna().all() and (first["career_games"] > 0).all()
    assert first[["threat_form", "full_share", "yellows", "price_change_1"]].isna().all(axis=None)


def test_bookings_rest_and_price_are_read_as_declared(
    seasons: pd.DataFrame, game_rules: GameRules
) -> None:
    config = CONFIG.model_copy(
        update={"wide": WIDE.model_copy(update={"suspension_yellows": 2, "club_value_players": 2})}
    )
    rows = seasons[seasons["season"] == game_rules.season].reset_index(drop=True)
    g = a_blend.build_features(
        rows,
        rows.iloc[:0],
        as_of=pd.Timestamp("2027-06-01T00:00Z"),
        config=config,
        rules=game_rules,
    ).merge(rows[["player_code", "gameweek", "player_id", "kickoff_time"]])
    booked = g["player_id"] % 3 == 0
    third = g["gameweek"] == 3  # booked in gameweeks 1 and 2: the ban for two is served in 3
    assert (g.loc[booked & third, "yellows"] == 2).all()
    assert (g.loc[booked & third, "suspended"] == 1).all()
    assert (g.loc[~(booked & third), "suspended"] == 0).all()

    moments = g.groupby("gameweek")["kickoff_time"].min()
    club = g[third].groupby("team_id")["rest_club"].first()
    played = g[g["gameweek"] == 2].groupby("team_id")["kickoff_time"].max()
    days = (moments[3] - played).dt.total_seconds() / 86_400
    np.testing.assert_allclose(club.sort_index(), days.sort_index())

    top = g[third].groupby("team_id")["price"].apply(lambda p: p.nlargest(2).mean())
    np.testing.assert_allclose(
        g[third].groupby("team_id")["club_value"].first().sort_index(), top.sort_index()
    )


# --- club goals -----------------------------------------------------------------------------------


def _clubs(weeks: int = 12) -> pd.DataFrame:
    """Four clubs, one player each; club 1 creates most and concedes least, and is dearest."""
    rng = np.random.default_rng(0)
    strength = {1: 2.4, 2: 1.6, 3: 1.2, 4: 0.8}
    rows = []
    for week in range(1, weeks + 1):
        for home, away in ((1, 2 + week % 3), *_others(2 + week % 3)):
            for club, other, at_home in ((home, away, 1.0), (away, home, 0.0)):
                rows.append(
                    {
                        "t": week,
                        "team_id": club,
                        "opponent_team_id": other,
                        "nfix": 1.0,
                        "gp": week,
                        "was_home": at_home,
                        "xga_r": strength[5 - club],
                        "opp_xgf_r": strength[other],
                        "club_value": 4 + strength[club],
                        "opponent_value": 4 + strength[other],
                        "expected_goals": strength[club] * rng.uniform(0.8, 1.2),
                    }
                )
    return pd.DataFrame(rows)


def _others(taken: int) -> list[tuple[int, int]]:
    left = [c for c in (2, 3, 4) if c != taken]
    return [(left[0], left[1])]


def test_club_goals_rank_opponents_and_scale_with_fixtures() -> None:
    train = _clubs()
    model = a_wide.ClubGoals.fit(train, CONFIG)
    assert model is not None
    rows = train[train["t"] == 12]
    got = model.replace_rates(rows)
    assert got["xga_r"].equals(got["opp_xgf_r"]) and got.index.equals(rows.index)
    conceded = got.set_index("opponent_team_id")["xga_r"]
    assert conceded.idxmax() == 1  # whoever meets the best attack is expected to concede most
    double = model.replace_rates(rows.assign(nfix=2.0))
    np.testing.assert_allclose(double["xga_r"], 2 * got["xga_r"])


def test_with_no_club_history_the_blend_keeps_as_own_club_layer() -> None:
    assert a_wide.ClubGoals.fit(_clubs().assign(expected_goals=0.0), CONFIG) is None
