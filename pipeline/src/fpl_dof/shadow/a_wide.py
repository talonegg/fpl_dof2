"""The A blend's fuller inputs (DL-105): what ``a_blend_wide`` reads beyond ``a_blend``.

Five groups, added to the blend's feature rows by :func:`add_features`: form carried across
seasons, by ``player_code``; price movement and rank; the player's attacking, defensive and minutes
patterns, bookings and rest; what the opponent has conceded to his position; and his club's and the
opponent's strength read from their squads' prices. Every one is shifted a gameweek unless FPL shows
it at the deadline (prices, the calendar), and says which in :func:`specs`.

:class:`ClubGoals` replaces A's estimate of the goals a club concedes, the mean of its own rate and
its opponent's, with a Poisson regression that also reads home advantage and both squads' values.

A gameweek's *moment* is its first kickoff, or the deadline for the one being forecast, so rest
means the same in training, in the harness and live. The next match after it is not read: the
harness shows no calendar beyond the gameweek being forecast.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from fpl_dof.config.models import ABlendConfig, AWideConfig
from fpl_dof.forecast.features import FeatureSpec, Knowability
from fpl_dof.rules.models import GameRules
from fpl_dof.shadow.c1 import UPCOMING

#: FPL's own indices of a match, silver columns the blend reads only when wide.
INDICES = ("threat", "creativity", "influence")
#: Defensive work, recorded from 2025/26; null before, and never read as zero.
DEFENSIVE = (
    "clearances_blocks_interceptions",
    "tackles",
    "recoveries",
    "defensive_contribution",
)
CARDS = ("yellow_cards", "red_cards")
#: Statistics whose form is carried across seasons, and those also read per minute played.
CAREER = (
    "total_points",
    "minutes",
    "expected_goals",
    "expected_assists",
    "bps",
    "starts",
    "threat",
    "creativity",
)
PER_MINUTE = ("expected_goals", "expected_assists", "bps", "threat", "creativity")


SECONDS_PER_DAY = 86_400


def _form(name: str) -> str:
    return f"{name}_form"


def _career(name: str, halflife: float) -> str:
    return f"career_{name}_{halflife:g}"


def specs(config: AWideConfig) -> tuple[FeatureSpec, ...]:
    """The added features, each with the moment it becomes knowable."""
    before, at = Knowability.BEFORE_DEADLINE, Knowability.AT_DEADLINE

    def spec(name: str, when: Knowability, summary: str, *sources: str) -> FeatureSpec:
        return FeatureSpec(name, when, summary, sources)

    lag, window = config.price_lag, config.pattern_window
    return (
        *(
            spec(_career(c, h), before, f"Career form, EWM over every season, half-life {h:g}", c)
            for c in CAREER
            for h in config.career_halflives
        ),
        spec("career_games", before, "Gameweeks on record before this one, any season", "gameweek"),
        *(
            spec(f"career_{c}_per_minute", before, "Career form per minute played", c, "minutes")
            for c in PER_MINUTE
        ),
        spec("price_change_1", at, "Price change since his last gameweek", "price"),
        spec("price_change_recent", at, f"Price change over his last {lag} gameweeks", "price"),
        spec("price_change_season", at, "Price change since his first gameweek", "price"),
        spec("price_rank_position", at, "Price percentile within his position", "price"),
        spec("price_rank_club", at, "Price rank within his position at his club", "price"),
        spec("club_value", at, "Mean price of his club's most expensive players", "price"),
        spec("opponent_value", at, "The same for the opponent", "price", "opponent_team_id"),
        *(
            spec(_form(c), before, "EWM over his earlier gameweeks this season", c)
            for c in (*INDICES, *DEFENSIVE)
        ),
        spec("full_share", before, f"Share of his last {window} played in full", "minutes"),
        spec("absent_share", before, f"Share of his last {window} he missed", "minutes"),
        spec("minutes_2_ago", before, "Minutes two gameweeks ago", "minutes"),
        spec("minutes_3_ago", before, "Minutes three gameweeks ago", "minutes"),
        spec("yellows", before, "Yellow cards this season", "yellow_cards"),
        spec("red_last", before, "Red cards in his last gameweek", "red_cards"),
        spec("suspended", before, "His last yellow card earned him a ban", "yellow_cards"),
        spec("rest_player", at, "Days since he last played", "minutes", "kickoff_time"),
        spec("rest_club", at, "Days since his club last played", "kickoff_time"),
        spec("season_week", at, "The gameweek, from the calendar", "gameweek"),
        spec(
            "conceded_to_position",
            before,
            "Points per player the opponent has allowed his position, EWM this season",
            "total_points",
            "opponent_team_id",
        ),
    )


def _days(later: pd.Series, earlier: pd.Series) -> pd.Series:
    days: pd.Series = (later - earlier).dt.total_seconds() / SECONDS_PER_DAY
    return days


def _ewm(values: pd.Series, by: pd.Series | list[pd.Series], halflife: float) -> pd.Series:
    """The grouped EWM of already shifted ``values``, a gap neither counted nor decayed over."""
    levels = list(range(len(by))) if isinstance(by, list) else 0
    rolled = values.groupby(by).ewm(halflife=halflife, ignore_na=True).mean()
    flat: pd.Series = rolled.reset_index(levels, drop=True)
    return flat


def _raw_sums(past: pd.DataFrame, upcoming: pd.DataFrame) -> pd.DataFrame:
    """Per player-gameweek, the columns A's rows do not carry: null where none was recorded."""
    columns = [*INDICES, *DEFENSIVE, *CARDS]
    rows = pd.concat([past, upcoming], ignore_index=True)
    rows = rows.assign(**{c: rows[c].astype(float) if c in rows else np.nan for c in columns})
    keys = ["season", "player_code", "gameweek"]
    return rows.groupby(keys, as_index=False)[columns].sum(min_count=1)


def add_features(
    g: pd.DataFrame,
    past: pd.DataFrame,
    upcoming: pd.DataFrame,
    *,
    as_of: pd.Timestamp,
    config: AWideConfig,
    rules: GameRules,
) -> pd.DataFrame:
    """``g``, A's feature rows, with the wide features beside them, in ``g``'s own order.

    ``g`` holds one row per player-gameweek with its ``key`` (season and player), its order ``t``,
    its own totals, and ``as_of``: a played row's last kickoff, an upcoming row's deadline.
    """
    d = g.merge(_raw_sums(past, upcoming), on=["season", "player_code", "gameweek"], how="left")
    d = d.sort_values(["player_code", "t"], ignore_index=True).copy()  # one block, not many
    season, career = d.groupby("key"), d.groupby("player_code")

    for name in CAREER:
        shifted = career[name].shift(1)
        for halflife in config.career_halflives:
            d[_career(name, halflife)] = _ewm(shifted, d["player_code"], halflife)
    d["career_games"] = career.cumcount()
    slowest = max(config.career_halflives)
    minutes = d[_career("minutes", slowest)] + config.career_prior_minutes
    for name in PER_MINUTE:
        d[f"career_{name}_per_minute"] = d[_career(name, slowest)] / minutes

    price = d["price"]
    d["price_change_1"] = price - season["price"].shift(1)
    d["price_change_recent"] = price - season["price"].shift(config.price_lag)
    d["price_change_season"] = price - season["price"].transform("first")
    d["price_rank_position"] = d.groupby(["t", "position"])["price"].rank(pct=True)
    at_club = d.groupby(["t", "team_id", "position"])["price"]
    d["price_rank_club"] = at_club.rank(ascending=False, method="min")
    club = ["t", "team_id"]
    dearest = d.groupby(club)["price"].rank(ascending=False, method="first")
    top = price.where(dearest <= config.club_value_players)
    d["club_value"] = top.groupby([d[c] for c in club]).transform("mean")
    value = d.groupby(club)["club_value"].first().rename("opponent_value").reset_index()
    value = value.rename(columns={"team_id": "opponent_team_id"})
    d = d.merge(value, on=["t", "opponent_team_id"], how="left").copy()  # one block again

    season = d.groupby("key")
    for name in (*INDICES, *DEFENSIVE):
        d[_form(name)] = _ewm(season[name].shift(1), d["key"], config.role_halflife)
    in_full = d["minutes"] >= rules.scoring.long_play_minutes * d["nfix"]
    for name, flag in (("full_share", in_full), ("absent_share", d["minutes"] == 0)):
        shifted = flag.astype(float).groupby(d["key"]).shift(1)
        share = shifted.groupby(d["key"]).rolling(config.pattern_window, min_periods=1).mean()
        d[name] = share.reset_index(0, drop=True)
    d["minutes_2_ago"], d["minutes_3_ago"] = season["minutes"].shift(2), season["minutes"].shift(3)
    d["yellows"] = season["yellow_cards"].cumsum().groupby(d["key"]).shift(1)
    d["red_last"] = season["red_cards"].shift(1)
    d["suspended"] = (
        (d["yellows"] == config.suspension_yellows)
        & (season["yellow_cards"].shift(1) > 0)
        & (d["gameweek"] <= config.suspension_last_gameweek)
    ).astype(float)

    first = past.assign(kickoff_time=pd.to_datetime(past["kickoff_time"], utc=True))
    first_kickoff = first.groupby(["season", "gameweek"])["kickoff_time"].min().rename("moment")
    d = d.merge(first_kickoff.reset_index(), on=["season", "gameweek"], how="left")
    d["moment"] = d["moment"].where(~d[UPCOMING], pd.Timestamp(as_of))
    last_played = d["as_of"].where(d["minutes"] > 0).groupby(d["key"]).shift(1)
    d["rest_player"] = _days(d["moment"], last_played.groupby(d["key"]).ffill())
    clubs = d.groupby(["season", "team_id", "t"], as_index=False).agg(
        moment=("moment", "first"), last=("as_of", "max")
    )
    clubs["rest_club"] = _days(
        clubs["moment"], clubs.groupby(["season", "team_id"])["last"].shift(1)
    )
    d = d.merge(clubs[["t", "team_id", "rest_club"]], on=["t", "team_id"], how="left")
    d["season_week"] = d["gameweek"].astype(float)

    against = ["season", "opponent_team_id", "position"]
    points = d["total_points"].where((d["minutes"] > 0) & ~d[UPCOMING])
    allowed = (
        points.groupby([d[c] for c in (*against, "t")]).mean().rename("allowed").reset_index()
    ).sort_values([*against, "t"], ignore_index=True)
    shifted = allowed.groupby(against)["allowed"].shift(1)
    allowed["conceded_to_position"] = _ewm(
        shifted, [allowed[c] for c in against], config.opponent_halflife
    )
    d = d.merge(allowed.drop(columns="allowed"), on=[*against, "t"], how="left")

    names = [s.name for s in specs(config)]
    return g.merge(d[["key", "t", *names]], on=["key", "t"], how="left").copy()


@dataclass(frozen=True, slots=True)
class ClubGoals:
    """Expected goals conceded per match by each club: a Poisson regression on home advantage, the
    opponent's rolling xG for, the club's rolling xG against and both clubs' values, which count
    for more in a season's first gameweeks, before the rates say much."""

    config: ABlendConfig
    model: Any

    @staticmethod
    def _inputs(clubs: pd.DataFrame, config: ABlendConfig) -> pd.DataFrame:
        def rate(name: str) -> pd.Series:
            known = clubs[name].fillna(config.team_goals_prior)
            known = known.clip(config.wide.club_rate_minimum, config.fixture_goals_maximum)
            return pd.Series(np.log(known))

        value = np.log(clubs["club_value"])
        opponent = np.log(clubs["opponent_value"].fillna(clubs["club_value"]))
        early = clubs["gp"] < config.wide.club_form_gameweeks
        return pd.DataFrame(
            {
                "home": clubs["was_home"],
                "attack": rate("opp_xgf_r"),
                "defence": rate("xga_r"),
                "value": value,
                "opponent_value": opponent,
                "early": (opponent - value).where(early, 0.0),
            }
        )

    @staticmethod
    def _clubs(g: pd.DataFrame) -> pd.DataFrame:
        names = ["opponent_team_id", "nfix", "opp_xgf_r", "xga_r", "club_value", "opponent_value"]
        return g.groupby(["t", "team_id"], as_index=False).agg(
            {**dict.fromkeys(names, "first"), "was_home": "mean", "gp": "max"}
            | {"expected_goals": "sum"}
        )

    @classmethod
    def fit(cls, train: pd.DataFrame, config: ABlendConfig) -> ClubGoals | None:
        """Fitted on every club-gameweek of one match with xG recorded; ``None`` with none, and the
        blend keeps A's own estimate."""
        from sklearn.linear_model import PoissonRegressor
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler

        clubs = cls._clubs(train)
        created = clubs[["t", "team_id", "expected_goals"]].rename(
            columns={"team_id": "opponent_team_id", "expected_goals": "conceded"}
        )
        rows = clubs.merge(created, on=["t", "opponent_team_id"], how="inner")
        rows = rows[(rows["nfix"] == 1) & (rows["conceded"] > 0) & rows["opponent_value"].notna()]
        if rows.empty:
            return None
        model = make_pipeline(StandardScaler(), PoissonRegressor(alpha=config.wide.club_penalty))
        return cls(config, model.fit(cls._inputs(rows, config), rows["conceded"]))

    def replace_rates(self, rows: pd.DataFrame) -> pd.DataFrame:
        """``rows`` with the model's goals conceded in place of both rates A's club layer averages,
        for all of the gameweek's fixtures."""
        clubs = self._clubs(rows)
        goals = self.model.predict(self._inputs(clubs, self.config)) * clubs["nfix"].clip(lower=1)
        by_club = clubs[["t", "team_id"]].assign(goals=goals)
        found = rows[["t", "team_id"]].merge(by_club, on=["t", "team_id"], how="left")["goals"]
        per_row = pd.Series(found.to_numpy(), index=rows.index)
        return rows.assign(xga_r=per_row, opp_xgf_r=per_row)


__all__ = ["INDICES", "ClubGoals", "add_features", "specs"]
