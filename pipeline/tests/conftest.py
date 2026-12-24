from __future__ import annotations

import datetime as dt
import functools
import json
import os
import socket
import statistics
import time
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import pytest
import respx
import yaml

from fpl_dof.config import Config, load_config
from fpl_dof.config.models import RulesConfig
from fpl_dof.paths import DataLayout
from fpl_dof.rules.build import build_game_rules
from fpl_dof.rules.models import ApiRules, GameRules
from fpl_dof.sources.fpl.adapter import FplApiAdapter


class VirtualClock:
    """A monotonic clock that only moves when something sleeps on it."""

    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += max(0.0, seconds)


@pytest.fixture(autouse=True)
def virtual_clock(monkeypatch: pytest.MonkeyPatch) -> VirtualClock:
    """Rate-limit pauses and retry backoff advance a virtual clock instead of sleeping.

    The transport reads its clock/sleep defaults at construction (fetch.DEFAULT_CLOCK/SLEEP), so
    every Fetcher and RateLimiter a test builds paces on virtual time. Tests that pass their own
    ``sleep``/``clock`` keep them. Production defaults are untouched.
    """
    from fpl_dof.sources import fetch

    clock = VirtualClock()
    monkeypatch.setattr(fetch, "DEFAULT_SLEEP", clock.sleep)
    monkeypatch.setattr(fetch, "DEFAULT_CLOCK", clock.monotonic)
    return clock


@pytest.fixture(autouse=True)
def no_accidental_network(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail loudly rather than quietly reaching the internet.

    Without this, a test that exercises the whole pipeline happily performs a real ~570-request
    sweep of the FPL API: slow, impolite, and non-deterministic. respx intercepts above this layer,
    so mocked requests are unaffected — only genuinely unmocked ones are stopped.

    Tests that mean to use the network carry ``@pytest.mark.network``.
    """
    if request.node.get_closest_marker("network"):
        yield
        return

    original = socket.socket.connect

    def blocked(self: socket.socket, address: Any) -> None:
        # A local Unix socket is not the network: the process pool's forkserver uses one (ORC-09).
        if getattr(socket, "AF_UNIX", None) == self.family:
            return original(self, address)
        raise RuntimeError(
            f"unmocked network connection to {address!r} — mock it with respx, or mark the test "
            "@pytest.mark.network if it is meant to hit the live API"
        )

    # The socket layer, deliberately. respx patches httpx *and* httpcore, so a guard installed at
    # either of those layers fights with it; a mocked request never reaches a socket, so this
    # catches exactly the calls that would have gone out for real and nothing else.
    socket.socket.connect = blocked  # type: ignore[assignment,method-assign]
    try:
        yield
    finally:
        socket.socket.connect = original  # type: ignore[method-assign]


FIXTURES = Path(__file__).parent / "fixtures"


#: A made-up entry. The entry endpoints return a real manager's name and region, and this
#: repository is public (Invariant 10) — recording a third party's details as a test fixture is not
#: something to do casually, and nothing about these tests needs a real one.
TEST_ENTRY_ID = 9_999_999


@pytest.fixture
def recorded_fpl_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[respx.MockRouter]:
    """Serve the recorded API responses for the whole of a test.

    Shared so that end-to-end tests exercise the real adapter and the real transform rather than a
    stub — a stub source proves the wiring compiles, not that the pipeline works.

    Endpoints that are empty in preseason are mocked as empty rather than left unrouted: an
    unrouted request reaches the socket guard and fails as "unmocked network call", which hides
    what is actually being tested.
    """
    monkeypatch.setenv("FPL_DOF_AS_OF", "2026-08-15T12:00:00+00:00")
    bootstrap = json.loads((FIXTURES / "bootstrap_static.json").read_text(encoding="utf-8"))
    fixtures = json.loads((FIXTURES / "fixtures.json").read_text(encoding="utf-8"))
    summaries = json.loads((FIXTURES / "element_summary.json").read_text(encoding="utf-8"))
    set_piece = json.loads((FIXTURES / "set_piece_notes.json").read_text(encoding="utf-8"))
    base = FplApiAdapter.base_url

    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{base}/bootstrap-static/").mock(return_value=httpx.Response(200, json=bootstrap))
        mock.get(f"{base}/fixtures/").mock(return_value=httpx.Response(200, json=fixtures))
        mock.get(f"{base}/team/set-piece-notes/").mock(
            return_value=httpx.Response(200, json=set_piece)
        )
        for element_id, summary in summaries.items():
            mock.get(f"{base}/element-summary/{element_id}/").mock(
                return_value=httpx.Response(200, json=summary)
            )
        mock.get(url__regex=rf"{base}/event/\d+/live/").mock(
            return_value=httpx.Response(200, json={"elements": []})
        )
        mock.get(url__regex=rf"{base}/entry/\d+/event/\d+/picks/").mock(
            return_value=httpx.Response(404, json={"detail": "Not found."})
        )
        mock.get(url__regex=rf"{base}/entry/\d+/transfers/").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock.get(url__regex=rf"{base}/entry/\d+/history/").mock(
            return_value=httpx.Response(200, json={"current": [], "past": [], "chips": []})
        )
        mock.get(url__regex=rf"{base}/entry/\d+/$").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": TEST_ENTRY_ID,
                    "name": "Test Entry",
                    "started_event": 1,
                    "current_event": None,
                    "last_deadline_bank": None,
                    "last_deadline_value": None,
                    "last_deadline_total_transfers": 0,
                    "summary_overall_points": None,
                    "summary_overall_rank": None,
                },
            )
        )
        yield mock


@pytest.fixture(scope="session")
def api_rules() -> ApiRules:
    """The real published 2026/27 rules, read from the recorded bootstrap fixture.

    Tests assert against what the game actually says, not against a hand-written imitation of it.
    """
    bootstrap = json.loads(
        (Path(__file__).parent / "fixtures" / "bootstrap_static.json").read_text(encoding="utf-8")
    )
    adapter = FplApiAdapter.__new__(FplApiAdapter)  # no fetcher needed for pure extraction
    return adapter.extract_rules(bootstrap)


@pytest.fixture(scope="session")
def game_rules(api_rules: ApiRules) -> GameRules:
    return build_game_rules(api_rules, RulesConfig())


#: The recorded fixtures are a deliberately trimmed league: 8 clubs, 92 players, 12 fixtures. That
#: keeps the test suite fast, and it means the production quality thresholds — which exist to catch
#: a partial outage of the *real* API — would reject it, correctly.
#:
#: Overriding them here rather than lowering the real ones is the point: a threshold loose enough
#: for a 92-player fixture is a threshold that would not notice the FPL API returning 92 players.
FIXTURE_QUALITY = {
    "quality": {
        "minimum_players": 50,
        "expected_teams": 8,
        "expected_fixtures": 12,
    }
}


def isolated_environ(root: Path) -> dict[str, str]:
    """Data root inside ``root``, plus gate thresholds sized for the recorded fixture."""
    override = root / "test-config.yaml"
    override.write_text(yaml.safe_dump(FIXTURE_QUALITY), encoding="utf-8")
    return {
        "FPL_DOF_DATA_DIR": str(root / "data"),
        "FPL_DOF_CONFIG_FILE": str(override),
    }


@pytest.fixture
def isolated_env(tmp_path: Path) -> dict[str, str]:
    """Data root inside tmp_path, plus gate thresholds sized for the recorded fixture."""
    return isolated_environ(tmp_path)


@pytest.fixture
def config(isolated_env: dict[str, str]) -> Config:
    loaded, _digest = load_config(environ=isolated_env, local_override=None)
    return loaded


@pytest.fixture
def layout(config: Config) -> Iterator[DataLayout]:
    built = DataLayout(root=config.runtime.data_dir)
    built.ensure()
    yield built


def built_once(
    tmp_path_factory: pytest.TempPathFactory, name: str, build: Callable[[Path], None]
) -> Path:
    """A directory ``build`` fills once a test run, however many xdist workers ask for it (ORC-09).

    For a state several tests start from and none may change: each copies it. The first worker to
    ask builds it while the others wait, so it is built once rather than once a worker; a failed
    build fails every test that waits on it, with the builder's own test carrying the traceback.
    """
    root = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        root = root.parent  # the base the workers share
    built, failed = root / f"{name}.built", root / f"{name}.failed"
    try:
        (root / f"{name}.lock").mkdir()
    except FileExistsError:
        deadline = time.monotonic() + 600
        while not built.exists():
            if failed.exists():
                raise RuntimeError(f"building {name} failed in another worker") from None
            if time.monotonic() > deadline:
                raise TimeoutError(f"{name} was not built within 600 s") from None
            time.sleep(0.1)
        return built
    staging = root / f"{name}.staging"
    try:
        build(staging)
    except BaseException:
        failed.touch()
        raise
    staging.rename(built)
    return built


def pytest_configure(config: pytest.Config) -> None:
    """One OpenMP thread per test process (ORC-09).

    The suite runs one process per core (``pytest -n``), and each boosted fit would otherwise start
    a thread per core on top: oversubscribed, the fits ran twice as slowly for the same numbers.
    Set before any test module imports the boosting library, and inherited by the xdist workers and
    any process pool a test starts. A shell that sets its own value keeps it.
    """
    os.environ.setdefault("OMP_NUM_THREADS", "1")


#: Expensive fixtures built once and then only read (ORC-09): walks, fits, plans and the advise-all
#: snapshot. Under ``--dist loadgroup`` (pyproject) every test of a module that uses one runs on the
#: same worker, so each is built once a run rather than once a worker.
SHARED_FIXTURES = frozenset(
    {
        "a_blend_frame",
        "a_odds_frame",
        "adaptive_walk_result",
        "advised",
        "component_walk",
        "default_plan",
        "default_walk_result",
        "dense_training",
        "dense_walk_result",
        "probe_walk",
        "rate_walk",
        "recorded_walk",
        "reused_forecasts",
        "transformed_silver",
    }
)


@pytest.hookimpl(tryfirst=True)  # the groups are marked before xdist reads them
def pytest_collection_modifyitems(config: pytest.Config, items: list[Any]) -> None:
    """Keep marked tests out of the default run without needing -m on every invocation.

    Two gates, the same mechanism. ``network`` is about politeness and determinism; ``slow`` is
    about minutes — a chip replay refits the models and solves the multi-gameweek MILP twice per
    historical deadline, which is measured in minutes and has no business in the fast suite.
    The tests sharing one of :data:`SHARED_FIXTURES` are grouped by module.
    """
    gates = (
        ("network", "--network", "hits the live FPL API; run with --network"),
        ("slow", "--slow", "takes minutes; run with --slow"),
    )
    for marker, option, reason in gates:
        if config.getoption(option):
            continue
        skip = pytest.mark.skip(reason=reason)
        for item in items:
            if item.get_closest_marker(marker):
                item.add_marker(skip)

    for item in items:
        if SHARED_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.xdist_group(item.path.stem))

    shard = config.getoption("--shard")
    if shard:
        index, count = (int(part) for part in shard.split("/"))
        kept = [item for item in items if in_shard(item.path.name, index, count)]
        config.hook.pytest_deselected(items=[item for item in items if item not in kept])
        items[:] = kept


#: Each test module's measured seconds, the weights CI's shards are balanced on (ORC-09, DL-103).
#: Rewritten from a full run's JUnit report by ``scripts/shard_weights.py``, deliberately, when the
#: shards drift apart; a module it does not name yet weighs the median.
SHARD_WEIGHTS = Path(__file__).parent / "shard_weights.json"


def in_shard(module: str, index: int, count: int) -> bool:
    """Whether a test module runs in shard ``index`` of ``count``: by module, so a module's shared
    fixtures are built in one shard only, and stable across runs and machines (ORC-09). A module
    outside this folder falls back to its name's hash, so the shards still partition what runs."""
    plan = shard_plan(count)
    if module in plan:
        return plan[module] == index
    return zlib.crc32(module.encode()) % count == index


@functools.cache
def shard_plan(count: int) -> dict[str, int]:
    """Each test module of this folder's shard of ``count``, balanced by :data:`SHARD_WEIGHTS`.

    Heaviest first, each onto the shard with the least so far (ties to the lower index): the same
    plan from the same files, whichever shard computes it and whatever was collected.
    """
    weights: dict[str, float] = json.loads(SHARD_WEIGHTS.read_text(encoding="utf-8"))
    modules = sorted(path.name for path in Path(__file__).parent.glob("test_*.py"))
    measured = [weights[m] for m in modules if m in weights]
    default = statistics.median(measured) if measured else 1.0
    weight = {m: weights.get(m, default) for m in modules}
    loads = [0.0] * count
    plan: dict[str, int] = {}
    for module in sorted(modules, key=lambda m: (-weight[m], m)):
        lightest = min(range(count), key=lambda shard: (loads[shard], shard))
        plan[module] = lightest
        loads[lightest] += weight[module]
    return plan


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--network",
        action="store_true",
        default=False,
        help="Run tests that hit the live FPL API.",
    )
    parser.addoption(
        "--slow",
        action="store_true",
        default=False,
        help="Run tests measured in minutes, such as the historical chip replay.",
    )
    parser.addoption(
        "--shard",
        default=None,
        help="Run one shard of the suite, as INDEX/COUNT (e.g. 0/2), as CI does side by side.",
    )


def before_next_deadline(gameweeks: pd.DataFrame) -> dt.datetime:
    """An hour before the first unfinished gameweek's deadline: a moment with no gameweek in play.

    ``ForecastInputs.as_of`` is required (REM-08), so a test states its moment; this is the one most
    forecast tests mean.
    """
    unfinished = gameweeks[~gameweeks["finished"].astype(bool)]
    deadline = pd.Timestamp(unfinished["deadline_time"].min()).tz_convert("UTC")
    return (deadline - pd.Timedelta(hours=1)).to_pydatetime()
