"""Fitting a challenger's many small models, side by side when that is worth it (DL-105).

A and the blends fit two dozen independent models a run. One boosted fit gains little from more
threads, so on a live run they go to worker processes, one thread each, and come back the same: a
model does not depend on where it was fitted.
"""

from __future__ import annotations

import multiprocessing
from collections.abc import Hashable, Mapping
from concurrent.futures.process import BrokenProcessPool
from functools import partial
from typing import Any

from fpl_dof.config.models import AConfig
from fpl_dof.obs.logging import get_logger

log = get_logger(__name__)


def fit_all[K: Hashable](
    jobs: Mapping[K, partial[Any]], *, rows: int, config: AConfig
) -> dict[K, Any]:
    """Each job's fitted model, by the job's own key, in the jobs' order. A job's last argument is
    its target, whose length says how long the fit takes: the longest go to the workers first, so
    none is left running alone at the end.

    One after another when there are too few training ``rows`` to repay starting the workers, inside
    a worker already (the backtest and the in-sample replay run a strategy per core), or when a
    worker dies: a crash costs time, not the forecast (DP-15).
    """
    nested = multiprocessing.parent_process() is not None
    if not nested and config.fit_workers > 1 and rows >= config.parallel_fit_minimum_rows:
        from joblib import Parallel, delayed

        pool = Parallel(n_jobs=config.fit_workers, batch_size=1, inner_max_num_threads=1)
        longest_first = sorted(jobs, key=lambda key: -len(jobs[key].args[-1]))
        try:
            models = pool(delayed(jobs[key])() for key in longest_first)
            fitted = dict(zip(longest_first, models, strict=True))
            return {key: fitted[key] for key in jobs}
        except BrokenProcessPool:
            log.warning("fit.workers_lost", extra={"jobs": len(jobs)})
    return {key: job() for key, job in jobs.items()}


__all__ = ["fit_all"]
