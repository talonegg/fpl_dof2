"""DL-104 — the A blend: three forecasters averaged, on A's features plus ownership and transfers.

It must produce a valid frame and a full decision, read a crowd that was knowable at the run and
belongs to the gameweek being decided, refuse to forecast without one, never read a later gameweek
than the one it forecasts, and give the same numbers behind the harness and the replay.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from decisions import fixture_table, pool, state
from fpl_dof.config.models import ABlendConfig
from fpl_dof.decision import decide
from fpl_dof.factory.as_if_played import inputs_at
from fpl_dof.factory.registry import (
    ForecastInputs,
    MissingInputError,
    load_strategy,
    published_strategies,
)
from fpl_dof.forecast.backtest import OUTCOME_COLUMNS, fold_rows
from fpl_dof.forecast.features import CROWD_COLUMNS, LeakageError
from fpl_dof.optimise.frame import validate_forecast_frame
from fpl_dof.rules.models import GameRules
from fpl_dof.shadow import a, a_blend
from fpl_dof.silver.tables import Table
from test_c1 import _with_prior
from test_decide import (
    HORIZON,
    _advise_all,
    _config,
    _forecast_config,
    _orchestration,
    _snapshot,
    crowd_capture,
)

CONFIG = ABlendConfig()
SQUAD = 15


def _forecast(inputs: ForecastInputs, rules: GameRules) -> pd.DataFrame:
    return load_strategy("a_blend").forecast(inputs, rules, _forecast_config()).frame


def _history(inputs: ForecastInputs) -> pd.DataFrame:
    assert inputs.player_gameweek is not None
    return inputs.player_gameweek


def _prices(inputs: ForecastInputs) -> pd.DataFrame:
    assert inputs.price_history is not None
    return inputs.price_history


@pytest.fixture(scope="session")
def a_blend_frame(game_rules: GameRules) -> pd.DataFrame:
    """The blend on the unchanged snapshot, fitted once; read through ``base``, which copies."""
    return _forecast(_snapshot(game_rules)[0], game_rules)


@pytest.fixture
def base(a_blend_frame: pd.DataFrame) -> pd.DataFrame:
    return a_blend_frame.copy()


def test_the_blend_is_a_published_experiment_that_never_plans() -> None:
    strategy = load_strategy("a_blend")
    assert strategy.published and strategy.role == "experiment" and not strategy.policy.plan
    assert strategy.forecaster.model == a_blend.MODEL_NAME
    assert strategy.forecaster.training_window == load_strategy("a").forecaster.training_window
    assert strategy.policy.captain_rule == load_strategy("a").policy.captain_rule
    assert Table.PRICE_HISTORY in strategy.requires


def test_the_blend_produces_a_valid_frame_and_a_full_decision(game_rules: GameRules) -> None:
    inputs, _ = _snapshot(game_rules)
    got = load_strategy("a_blend").forecast(inputs, game_rules, _forecast_config())
    frame = validate_forecast_frame(got.frame)
    assert set(frame["model"]) == {a_blend.MODEL_NAME} and set(frame["strategy"]) == {"a_blend"}
    assert (frame["xp_next_sd"] > 0).any() and (frame["xp_next"] > 0).any()
    decision = decide(
        frame,
        state(game_rules, pool(), gameweek=HORIZON[0]),
        game_rules,
        load_strategy("a_blend").decision_policy(_config(), got.captain_line),
        fixtures=fixture_table(pool(), HORIZON),
        last_gameweek=HORIZON[-1],
    )
    assert len(decision.selection.starting) == 11
    assert decision.selection.captain in decision.selection.starting


def test_two_fits_on_the_same_data_give_identical_frames(game_rules: GameRules) -> None:
    inputs = _with_prior(_snapshot(game_rules)[0])
    pd.testing.assert_frame_equal(_forecast(inputs, game_rules), _forecast(inputs, game_rules))


# --- the average and its spread -------------------------------------------------------------------


class _Fixed:
    def __init__(self, value: float) -> None:
        self.value = value

    def predict(self, x: pd.DataFrame) -> np.ndarray:
        return np.full(len(x), self.value)


def test_the_mean_is_the_members_average_and_disagreement_widens_the_spread(
    game_rules: GameRules,
) -> None:
    """Invariant 6: with the other two members fixed, the mean is the plain average of three and
    the variance A's own plus theirs, so the blend is never surer than its component model."""
    inputs, _ = _snapshot(game_rules)
    history = _history(inputs)
    fitted = a_blend.fit_as_of(history, pd.Timestamp(inputs.as_of), CONFIG, game_rules)
    upcoming = history[history["gameweek"] == 4].assign(gameweek=5, fixture_id=900)
    upcoming = upcoming.assign(kickoff_time=pd.Timestamp(inputs.as_of) + pd.Timedelta(days=1))

    def with_others(direct: float, linear: float) -> pd.DataFrame:
        members = {
            position: dataclasses.replace(
                m,
                components={k: v for k, v in m.components.items() if k != a.AWARD},
                direct=_Fixed(direct),
                linear=_Fixed(linear),
            )
            for position, m in fitted.members.items()
        }
        return dataclasses.replace(fitted, members=members).predict(upcoming)

    low, high = with_others(0.0, 0.0), with_others(6.0, 0.0)
    component = 3 * low["mean_if_play"]
    np.testing.assert_allclose(high["mean_if_play"], (component + 6.0) / 3)
    own = low["sd_if_play"] ** 2 - np.var([component, 0 * component, 0 * component], axis=0)
    assert (own > -1e-9).all()
    widened = own + np.var([component, 0 * component + 6.0, 0 * component], axis=0)
    np.testing.assert_allclose(high["sd_if_play"] ** 2, widened)


# --- the crowd ------------------------------------------------------------------------------------


def _weeks(season: str = "2026/27") -> pd.DataFrame:
    """Two players' three gameweeks: 1,500 managers, 15 to a squad, the second player blank in 3."""
    rows = [
        (1, 10, 600, 90, 30),
        (1, 20, 21_900, 0, 0),
        (2, 10, 660, 120, 60),
        (2, 20, 21_840, 0, 0),
        (3, 10, 750, 150, 60),
    ]
    frame = pd.DataFrame(rows, columns=["gameweek", "player_code", *CROWD_COLUMNS])
    return frame.assign(season=season)


def _crowd(past: pd.DataFrame, upcoming: pd.DataFrame, floor: float = 1.0) -> pd.DataFrame:
    config = CONFIG.model_copy(update={"owners_floor": floor})
    got = a_blend.crowd_features(past, upcoming, config=config, squad_size=SQUAD)
    return got[got["key"] == "2026/27|10"].set_index("gameweek")


def test_ownership_and_transfers_are_read_against_last_gameweeks_owners() -> None:
    got = _crowd(_weeks(), _weeks().iloc[:0])
    assert got.loc[2, "own_now"] == pytest.approx(np.log(660 / 1500))
    assert got.loc[2, "net_now"] == pytest.approx((120 - 60) / 600)
    assert got.loc[2, "sold_now"] == pytest.approx(60 / 600)
    assert got.loc[2, "bought_now"] == pytest.approx(np.log1p(120 / 1500 * 10_000))
    assert got.loc[3, "own_last"] == got.loc[2, "own_now"]
    assert got.loc[3, "net_last"] == got.loc[2, "net_now"]
    assert got.loc[1, ["own_last", "net_now", "sold_now"]].isna().all()


def test_a_club_without_a_fixture_does_not_shrink_the_game() -> None:
    """The second player has no row in gameweek 3; the managers who own him are still playing."""
    assert list(a_blend.managers(_weeks(), SQUAD)) == [1500, 1500, 1500]
    got = _crowd(_weeks(), _weeks().iloc[:0])
    assert got.loc[3, "own_now"] == pytest.approx(np.log(750 / 1500))


def test_a_players_features_read_no_later_gameweek() -> None:
    """Invariant 5: whatever gameweek 3 holds, gameweeks 1 and 2 read the same."""
    changed = _weeks()
    changed.loc[changed["gameweek"] == 3, list(CROWD_COLUMNS)] = [9_000, 8_000, 7_000]
    nothing = _weeks().iloc[:0]
    before, after = _crowd(_weeks(), nothing), _crowd(changed, nothing)
    pd.testing.assert_frame_equal(before.loc[[1, 2]], after.loc[[1, 2]])
    assert before.loc[3, "net_now"] != after.loc[3, "net_now"]


def test_last_season_is_not_last_gameweek() -> None:
    prior = _weeks(season="2025/26")
    got = _crowd(pd.concat([prior, _weeks()]), _weeks().iloc[:0])
    assert got["own_last"].isna().loc[1]


def test_the_gameweek_decided_reads_the_same_from_a_capture_as_from_its_record() -> None:
    """Live gives a share of managers, the harness FPL's count: the features must agree."""
    weeks = _weeks()
    past, recorded = weeks[weeks["gameweek"] < 3], weeks[weeks["gameweek"] == 3]
    captured = recorded.drop(columns="selected_by").assign(ownership=750 / 1500)
    pd.testing.assert_frame_equal(
        _crowd(past, recorded).loc[[3]], _crowd(past, captured).loc[[3]], check_exact=False
    )


def _at(inputs: ForecastInputs, shift: pd.Timedelta) -> pd.Timestamp:
    return pd.Timestamp(inputs.as_of) + shift


def test_the_latest_capture_no_later_than_the_run_is_read(game_rules: GameRules) -> None:
    inputs, _ = _snapshot(game_rules)
    prices = _prices(inputs)
    older = prices.assign(observed_at=_at(inputs, pd.Timedelta(days=-2)), transfers_in_event=1)
    later = prices.assign(observed_at=_at(inputs, pd.Timedelta(minutes=5)), transfers_in_event=2)
    mixed = dataclasses.replace(inputs, price_history=pd.concat([later, older, prices]))
    pd.testing.assert_frame_equal(
        a_blend.crowd_now(mixed, HORIZON[0]), a_blend.crowd_now(inputs, HORIZON[0])
    )


def test_a_capture_from_before_the_last_deadline_is_no_capture(game_rules: GameRules) -> None:
    """FPL restarts its transfer counts at each deadline: an older capture is another gameweek's."""
    inputs, _ = _snapshot(game_rules)
    deadlines = inputs.gameweeks.set_index("gameweek")["deadline_time"]
    last = pd.Timestamp(deadlines[HORIZON[0] - 1])
    stale = crowd_capture(inputs.players, last - pd.Timedelta(minutes=1))
    with pytest.raises(MissingInputError, match=f"gameweek {HORIZON[0]}") as failed:
        _forecast(dataclasses.replace(inputs, price_history=stale), game_rules)
    assert failed.value.tables == (Table.PRICE_HISTORY.value,)


def test_what_managers_do_moves_the_forecast(base: pd.DataFrame, game_rules: GameRules) -> None:
    inputs, _ = _snapshot(game_rules)
    prices = _prices(inputs)
    sold = prices.assign(transfers_in_event=0, transfers_out_event=60_000)
    moved = _forecast(dataclasses.replace(inputs, price_history=sold), game_rules)
    assert not moved["xp_next"].equals(base["xp_next"])


def test_a_history_row_kicked_off_after_the_deadline_raises(game_rules: GameRules) -> None:
    inputs, _ = _snapshot(game_rules)
    planted = _history(inputs).copy()
    planted.loc[planted.index[0], "kickoff_time"] = _at(inputs, pd.Timedelta(days=2))
    with pytest.raises(LeakageError, match="stamped after the deadline"):
        _forecast(dataclasses.replace(inputs, player_gameweek=planted), game_rules)


@pytest.mark.parametrize("absent", ["dropped", "null"])
def test_silver_without_transfers_is_named_not_forecast_on(
    game_rules: GameRules, absent: str
) -> None:
    """Silver written before DL-104 has no transfers: no advice, and the table to rebuild."""
    inputs, _ = _snapshot(game_rules)
    history = _history(inputs)
    old = (
        history.drop(columns="transfers_in")
        if absent == "dropped"
        else history.assign(transfers_in=np.nan)
    )
    with pytest.raises(MissingInputError, match="transfers_in; rebuild silver") as failed:
        _forecast(dataclasses.replace(inputs, player_gameweek=old), game_rules)
    assert failed.value.tables == (Table.PLAYER_GAMEWEEK.value,)


def test_no_capture_records_no_advice_and_every_other_strategy_runs(
    game_rules: GameRules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = _orchestration(game_rules)
    bare = dataclasses.replace(
        snapshot, inputs=dataclasses.replace(snapshot.inputs, price_history=None)
    )
    monkeypatch.setattr("test_decide._orchestration", lambda rules: bare)
    advice = _advise_all(game_rules, tmp_path)
    readers = {s.id for s in published_strategies() if Table.PRICE_HISTORY in s.requires}
    assert readers == {"a_blend", "a_blend_wide"}
    for strategy in readers:
        assert Table.PRICE_HISTORY.value in advice[strategy][0]["skipped_reason"]
    others = {s.id for s in published_strategies()} - readers
    assert others and all(not advice[s][0]["skipped"] for s in others)


# --- the harness and the replay -------------------------------------------------------------------


def test_the_predictor_scores_a_fold_on_the_crowd_its_rows_carry(game_rules: GameRules) -> None:
    inputs, _ = _snapshot(game_rules)
    history = _history(inputs)
    deadline = pd.Timestamp(history.loc[history["gameweek"] == 4, "kickoff_time"].min())
    fold = fold_rows(history, game_rules.season, 4, deadline, _forecast_config().forecast)
    visible = fold.drop(columns=list(OUTCOME_COLUMNS), errors="ignore")
    assert set(CROWD_COLUMNS) <= set(visible.columns)
    predictor = load_strategy("a_blend").predictor(game_rules, _forecast_config())
    assert isinstance(predictor, a_blend.ABlendPredictor)
    predictor.fit_as_of(history, deadline, season=game_rules.season)
    got = predictor.predict(visible, gameweek=4)
    assert got.index.equals(visible.index) and got.notna().all() and (got != 0).any()
    sold = visible.assign(transfers_in=0, transfers_out=60_000)
    assert not predictor.predict(sold, gameweek=4).equals(got)


def test_the_replay_gives_each_gameweek_the_crowd_fpl_counted_at_its_deadline(
    game_rules: GameRules,
) -> None:
    inputs, _ = _snapshot(game_rules)
    history = _history(inputs)
    at = inputs_at(inputs, game_rules.season, 3, None, squad_size=game_rules.squad.size)
    crowd = a_blend.crowd_now(at, 3).set_index("player_code").sort_index()
    week = history[history["gameweek"] == 3].set_index("player_code").sort_index()
    game = a_blend.managers(history, game_rules.squad.size)[(game_rules.season, 3)]
    np.testing.assert_allclose(crowd["ownership"], week["selected_by"] / game)
    np.testing.assert_array_equal(crowd["transfers_in"], week["transfers_in"])
    assert _history(at)["gameweek"].max() == 2  # and still no outcome of gameweek 3
    old = dataclasses.replace(inputs, player_gameweek=history.drop(columns="transfers_out"))
    assert inputs_at(old, game_rules.season, 3, None, squad_size=SQUAD).price_history is None
