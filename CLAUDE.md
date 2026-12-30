# FPL DOF

Fantasy Premier League decision-support platform for the 2026/27 season. Scheduled Python pipeline
ingests data, forecasts expected points, solves a multi-gameweek MILP, and publishes static
artefacts; a React SPA reads them. No server, no database, no runtime backend.

**`docs/README.md` maps where every fact lives** — read it when you need context beyond this file.
Work ships in releases `Rx.y.z`: R1.0 was epics E0–E14; R1.1.0 was the data pipeline uplift;
R1.1.1 verified it on `main` (DL-85); R1.2.0 and R1.2.2, the first two slices of the modular platform (DL-86, DL-88), are tagged; R1.3.0, R1.3.1 and R1.3.2, gameweek orchestration, are tagged; R1.4.0 and R1.4.1, the UI redesign (DL-95, DL-97), are tagged; R1.4.2, their close-out, is tagged; R1.4.3, the live gameweek (DL-99), is tagged; R1.4.4, its fixes and CI test speed (DL-102), is tagged; R1.4.5, two blends in shadow (DL-106), is tagged; R1.4.6 is a hotfix; R1.4.7, their close-out, is open on `dev/R1.4.7`.
The plan of record is the release register, `docs/planning/epics/README.md`. A decision cited as
`DL-nn` is the file `docs/decisions/DL-nn.md`: open it directly rather than searching.
`docs/planning/archive/` holds closed epics and superseded plans as records; plain searches skip it
(`docs/.rgignore`), so name the path to search it. Rules for writing documents:
`docs/agents/documentation.md`.

## Design principles — binding

**`docs/DESIGN-PRINCIPLES.md` holds ten binding design principles** (DP-01…06, 11, 13, 14, 15;
DP-07, 08, 09, 10 and 12 are editable guidance in `docs/guiding-principles.md`). Read them
before designing a module, adding a data source, adding or changing a model, changing the optimiser
formulation, altering a contract, or deciding how something is tested. The invariants below are the
short always-loaded subset; that document is the full reasoned set and is authoritative.

- Violating code is a **defect**. Fix it, or record a waiver: an inline
  `DP-WAIVER(DP-nn): <reason> — see DL-nn` marker at the code site **plus** a decision-log entry.
  Both, never one alone. Find live waivers with `rg "DP-WAIVER"`.
- **When a principle conflicts with a deadline, the principle holds and scope gets cut** (DL-10).
  "No time" is a scope decision, not a waiver reason.
- **That file is amendment-controlled and must never be edited by an agent** — a `PreToolUse` hook
  blocks it. If a principle is wrong or obstructive, say so and stop; propose the wording to the
  owner. Never work around or disable the hook (DL-16).

## Commands

Python lives in `.venv` at the repo root, created with `uv`. `uv` is installed as a module, so it is
`python -m uv`, not `uv`.

| Task | Command |
| --- | --- |
| First-time setup | `python -m uv venv .venv --python 3.14` then `python -m uv pip install --python .venv\Scripts\python.exe -c pipeline\requirements.lock -e "pipeline[dev]"` (the lock pins every dependency, DP-11; regenerate it deliberately — header of `pipeline/requirements.lock`) |
| Full local pipeline run | `.venv\Scripts\fpl-dof run` |
| Single pipeline stage | `.venv\Scripts\fpl-dof ingest\|transform\|quality\|forecast\|optimise\|week\|publish` |
| This week's decision only | `.venv\Scripts\fpl-dof week` |
| Walk-forward backtest — **not** part of `run` | `.venv\Scripts\fpl-dof backtest`. The archive and its `sources.backfill_seasons` are on by default (DL-87); CI adds the training seasons from the committed `config/ci-backtest.yaml` via `FPL_DOF_CONFIG_FILE` (DL-68) |
| Rebuild the models history from a clean checkout (ORC-06) | `$env:FPL_DOF_CONFIG_FILE="config/ci-backtest.yaml"; .venv\Scripts\fpl-dof run --only ingest transform backtest` — writes `data/ledger/models_history/<run_id>.json`; the next `publish` serves it as `models_history.json` |
| Today's models replayed in-sample on the season so far (ORC-13, DL-97) — **not** part of `run` | `.venv\Scripts\fpl-dof as-if-played` — writes `data/ledger/as_if_played/<run_id>.json`; the next `publish` serves it as `as_if_played.json`. In-sample, never evidence of skill; CI runs it as its own job in `backtest.yml` |
| Re-run ignoring caches | `.venv\Scripts\fpl-dof run --force-refresh` |
| Check bronze for corrupt or torn snapshots | `.venv\Scripts\fpl-dof bronze verify`; `--quarantine` moves bad files to `data/quarantine/` (CI runs it before transform); `--contract` also checks each snapshot against its source's contract, the one-off sweep of history (ORC-10) |
| Rebuild silver after a schema change (transform names it when needed) | `.venv\Scripts\fpl-dof silver rebuild` — the old silver is moved to `data/quarantine/`, not deleted |
| Rebuild price history from retained bronze | `.venv\Scripts\fpl-dof silver replay-prices`; `--clean` starts from nothing rather than merging (PIPE-06) |
| Python tests | `cd pipeline && ..\.venv\Scripts\python -m pytest -q` |
| Live-API drift tests | `cd pipeline && ..\.venv\Scripts\python -m pytest -q --network` |
| Slow tests — the historical chip replay (D-18/DL-28), ~16 min | `cd pipeline && ..\.venv\Scripts\python -m pytest -q --slow tests/test_chip_replay.py`. Needs the archive backfill in silver; writes its finding to `data/gold/chip-replay.json` |
| Rules coverage gate (must be 100%) | `cd pipeline && ..\.venv\Scripts\python -m pytest --cov=fpl_dof.rules --cov-fail-under=100 tests/test_rules_build.py tests/test_rules_scoring.py tests/test_rules_legality.py tests/test_rules_realised.py` |
| Rebalance CI's three test shards (DL-103) — when the shard check names a tipped split, not every run | `cd pipeline && ..\.venv\Scripts\python -m pytest -q -n auto --junitxml=..\junit.xml` then `..\.venv\Scripts\python scripts\shard_weights.py ..\junit.xml` — rewrites `tests/shard_weights.json`, which `--shard i/3` balances on |
| Lint + format + type check | `cd pipeline && ..\.venv\Scripts\python -m ruff check . && ..\.venv\Scripts\python -m ruff format --check . && ..\.venv\Scripts\python -m mypy && ..\.venv\Scripts\lint-imports` |
| Web dev server (LAN-accessible for mobile testing) | `cd web && npm run dev` — `vite.config.ts` sets `host: true` |
| Web tests | `cd web && npm run test -- --run` |
| Web type check + build | `cd web && npm run typecheck && npm run build` |
| Browser verification (layout, accessibility, PWA/offline, performance) | Serve a build, then `cd web && npm run verify:browser -- http://127.0.0.1:4173` — see `web/verify/README.md`. Needs a **built** site: the service worker is not generated in dev |
| Deployed smoke test (E7-S7) — app shell, key routes, contract files | `cd web && npm run verify:smoke -- <deployed-url>` — see `web/verify/README.md` §"Phase 5". Pass the deployed **path**, not the bare origin; exits non-zero on failure so a workflow can gate on it |
| Regenerate the PWA icons after a palette change | `cd web && node scripts/make-icons.mjs` — reads the colours from `src/tokens.css` |
| Regenerate or check the web contract types (WEB-03) | `.venv\Scripts\fpl-dof contract types`; `--check` exits non-zero when `web/src/contract/types.ts` differs from `contracts/` (CI's lint job runs it). The publish stage does not write it |
| Docs check — decision index, links, `DL-nn` citations (CI runs it) | `python scripts/docs.py check`; after adding a decision, `python scripts/docs.py index` first |

Reading the current squad without the web app: `data/gold/season=2026-27/squad.json` (preseason
only — in-season the from-scratch solve is skipped, DL-67), this week's decision at `week.json`, the
gate report at `quality.json`, and the model card next to them at `model-card.md`. What was advised
for each past gameweek is in `data/ledger/advice/gwNN.json` (the `ledger` branch in CI) and the
season log of played-versus-advised is published as `log.json` (DL-69). **The model card carries the backtest verdict** — read it before acting on a
ranking (DL-21).

## Layout

- `pipeline/` — Python. Everything before the web data contract.
  - `sources/` — the only package allowed to know a data source exists (Invariant 1).
  - `silver/` — the conformed canonical model and its Pandera schemas.
  - `rules/` — the game's rules as data, seeded from the API (Invariant 2), plus scoring and the
    squad legality validator.
  - `forecast/` — expected points, the feature store, the component models, the backtest harness
    and the model card. Prediction only.
  - `optimise/` — the squad MILP and the weekly transfer MILP. Decision only (DP-02).
  - `squad/` — the owner's squad: what it is now, and how to set it up this week. Pure core.
  - `week/` — deadlines in both zones, alerts, and advised-versus-played reconciliation.
  - `quality/` — the data quality gates. A blocking failure stops the run before anything is built
    on the data, which is how Invariant 7 is enforced by ordering rather than by remembering.
  - `publish/` — the web contract writer and the TypeScript generator.
  - `stages/` — the five pipeline stages; the effectful edge (DP-03).
- `web/` — TypeScript/React. Everything after it. `src/contract/types.ts` is **generated** — never
  edit it by hand; `fpl-dof contract types` rewrites it from the JSON Schemas (CI runs it with `--check`).
- `contracts/` — the single definition of the boundary between the two. `v1/` is the published
  artefacts' JSON Schema; `conformance/` holds the fixture corpora for behaviour implemented in both
  languages, written once and read by both pytest and vitest — never copied (DL-39).
- `docs/` — the map is `docs/README.md`. `decisions/` one file per decision; `planning/` charter,
  plan, architecture, conceptual design, debt register and the live epics; `planning/archive/`
  closed releases (`R1.0/`) and superseded plans.
- `data/` — local working data. Gitignored. Never commit it.

## Invariants

These are not style preferences. Breaking one causes silent, expensive wrongness.

1. **Only `pipeline/src/fpl_dof/sources/` may know a data source exists.** No module outside it may
   import, name or branch on a specific source. Everything downstream consumes the conformed silver
   model. Enforced by `pipeline/tests/test_source_isolation.py` in CI.
2. **Never hardcode FPL scoring, price or squad values.** They live in config, seeded from the API's
   game settings where exposed. A literal `4` for a forward goal is a bug even when the number is
   right. See the `fpl-rules` skill for authoritative values.
3. **Never introduce a paid service, tier or dependency.** Zero running cost is a hard requirement
   (NFR-01), not a preference. If a task seems to need one, stop and say so.
4. **Never collect, store or transmit FPL credentials.** Public endpoints only. There is no auth in
   this project and there never will be (NFR-11).
5. **No look-ahead in features or backtests.** Every feature carries the gameweek at which it becomes
   knowable, and the backtester enforces it. This is the single easiest way to produce a model that
   looks excellent and is worthless.
6. **Expected-points outputs always carry variance, not just a mean.** The optimiser contract depends
   on it even where the current solver only approximates its use.
7. **A failing quality gate blocks publication.** Never work around a gate to get a run to complete.
   Stale and honest beats fresh and wrong. Thresholds are configuration; loosening one so a run
   passes is working around the gate.
8. **The browser never calls an external API.** The web app reads published static artefacts and
   nothing else. There is no request path from the client to any code this project operates (DL-03).
9. **Invariant 2 does not stop at the language boundary.** The TypeScript legality validator is
   generated from `rules.json` in the web contract, which comes from the same config the Python rules
   module reads (DL-14). A hardcoded `3` for the club limit in a `.tsx` file is the same bug as a
   hardcoded `4` for a forward goal in a `.py` file.
10. **This repository is public.** No secret reaches it, ever — not in a commit, not in a test
    fixture, not in a client bundle. API keys live only in GitHub Actions secrets (NFR-13, DL-12).

## Conventions

- Name the requirement IDs a change implements in the commit message — `FR-12`, `NFR-08`. The
  numbered requirements are in `docs/planning/01-project-charter.md` §6.
- Record any significant decision as a new `docs/decisions/DL-nn.md` **before** implementing it
  (format in `docs/decisions/README.md`). Never edit an accepted entry — supersede it.
- Update the fact's home (see `docs/README.md`) in the same change as the code, not afterwards:
  rewrite it to the new truth, do not append history. Then run `python scripts/docs.py check`.
- Branch from the open `dev/Rx.y.z` onto `feature/<description>` and, once the local checks pass,
  merge it into the dev branch directly and push (no pull request, DL-82); never commit to `main` or
  `pre-release`. Promotion, tagging and hotfixes follow the `release` skill (DL-80).
- British English in documentation, UI copy and comments. Currency is £.
- The definition of done is charter §13. It applies to every increment.

## Working style

- The season is the clock. Gameweek deadlines are immovable; check
  `docs/planning/02-project-plan-and-blueprint.md` §5 before assuming there is time.
- Prefer boring and testable. This codebase is maintained by one person at intermittent hours.
- When a model or optimiser change is proposed, ask what would falsify it before writing it.
