# Planning archive

Closed releases, their epics, and planning documents that are no longer live, kept with their text unchanged; only
links were re-pointed when they moved (DL-74). They are records: cite them, never update them. The
live register is [`../epics/README.md`](../epics/README.md).

`docs/.rgignore` leaves this folder out of a plain search. Search it on purpose:
`rg "D-25" docs/planning/archive`.

## R1.0 — the first build

Epics E0–E14, built 2026-08-09 to 2026-10. E8 stays live as the ongoing in-season monitoring epic, in `../epics/`.

| Epic | Main decisions |
| --- | --- |
| [E0](R1.0/E0-steel-thread-gw1.md) — Steel thread to the GW1 squad | DL-17 to DL-20 |
| [E1](R1.0/E1-weekly-operating-loop.md) — Weekly operating loop | |
| [E2](R1.0/E2-data-platform.md) — Data platform hardening | |
| [E3](R1.0/E3-expected-points-engine.md) — Expected points engine | DL-21, DL-22 |
| [E4](R1.0/E4-decision-engine.md) — Decision engine | DL-24 to DL-26, DL-28 |
| [E5](R1.0/E5-external-sources.md) — External data sources | DL-27, DL-29, DL-31 to DL-34 |
| [E6](R1.0/E6-web-application.md) — Web application | DL-35 to DL-41 |
| [E7](R1.0/E7-automation-and-hosting.md) — Automation and hosting | DL-42 |
| [E9](R1.0/E9-forecast-delivery-and-backtest-fidelity.md) — Forecast delivery and backtest fidelity | DL-46 |
| [E10](R1.0/E10-discrimination-at-the-head.md) — Discrimination at the head | DL-47 to DL-54 |
| [E11](R1.0/E11-fixture-difficulty-and-market-signal.md) — Fixture difficulty and market signal | DL-55 to DL-61 |
| [E12](R1.0/E12-data-widening-for-priors.md) — Data widening for priors | DL-50, DL-62, DL-63 |
| [E13](R1.0/E13-runtime-personalisation-ids.md) — Runtime personalisation (team/league IDs) | DL-64 |
| [E14](R1.0/E14-recommendation-ranking-and-hindsight-oracle.md) — Recommendation ranking and hindsight oracle | DL-72, DL-73 |

Each epic's own Status line records its outcome; [the decision index](../../decisions/README.md#index)
lists every entry.

## R1.1.0 — the data pipeline uplift

PIPE-01 … PIPE-14, built 2026-10-17 to 2026-10-19, remediated by REM-01 … REM-11 and tagged
2026-10-21; its last box was verified on `main` in R1.1.1, tagged 2026-10-22 ([DL-85](../../decisions/DL-85.md)).

| Plan | Main decisions |
| --- | --- |
| [Data pipeline backlog](R1.1.0/R1.1.0-data-pipeline-backlog.md) — PIPE-01 … PIPE-14 and the remediation plan | DL-79, DL-81 to DL-85 |

## R1.2.0 to R1.3.2 — the modular platform's first three releases

The registry and five models live (R1.2.0, R1.2.2, hotfixes R1.2.1, R1.2.3 and R1.2.4), then gameweek
orchestration (R1.3.0, R1.3.1, R1.3.2), built 2026-10-22 to 2026-10-24.

| Plan | Main decisions |
| --- | --- |
| [Modular platform backlog](R1.2.0/R1.2.0-modular-platform-backlog.md) — MOD-01 … MOD-09 | DL-86 to DL-93 |
| [R1.3.0 gameweek orchestration](R1.3.0/R1.3.0-gameweek-orchestration.md) — ORC-01 … ORC-10 and WEB-02, Drop A and Drop B | DL-94 |

## R1.4.0 and R1.4.1 — the UI redesign

The app in eight sections (R1.4.0, Drop A), then each model's options, underlying xP, the live
season as if played, rivals' moves and odds (R1.4.1, Drop B), built and verified 2026-10-24.

| Plan | Main decisions |
| --- | --- |
| [R1.4.0 UI redesign](R1.4.0/R1.4.0-ui-redesign.md) — WEB-03 … WEB-14, EXP-01, EXP-02, D-29, ORC-11 … ORC-15 | DL-95 to DL-97 |

## R1.4.5 — two blends in shadow

Two challengers built from Model A's parts, published as experiments, tagged 2026-12-24 and verified
on `main` by 2026-12-30.

| Plan | Main decisions |
| --- | --- |
| [R1.4.5 blends in shadow](R1.4.5/R1.4.5-blends-in-shadow.md) — BLEND-01 … BLEND-04 | DL-104 to DL-106 |

## Other planning documents

| Document | What it was | Why archived |
| --- | --- | --- |
| [R1.0/README.md](R1.0/README.md) | R1.0's epic register: sequencing rationale, estimates, guardrails, the E9–E13 programme | Every epic in it but E8 is closed; the live register is [`../epics/README.md`](../epics/README.md) |
| [R1.0/INPUTS-REQUIRED.md](R1.0/INPUTS-REQUIRED.md) | What the build needed from the owner, by epic | Answered, but for §7, the timezone finding, which is [DL-11](../../decisions/DL-11.md), still Proposed. Environment variables moved to [`docs/environment.md`](../../environment.md) |
| [05-model-improvement-plan.md](05-model-improvement-plan.md) | Post-backtest research plan: gated experiments X1–X6, F1–F5, D1–D5 | Executed as E9–E13 (DL-43, DL-45) |
| [02-superseded-sections.md](02-superseded-sections.md) | The project plan's phase plan, milestones, GW1 decision and estimates | Superseded by the epics (DL-10) |
| [ai/](ai/README.md) | The AI tooling plan: CLAUDE.md, skills, agents, hooks | Implemented 2026-08-09. The hooks cite it for their design rationale (H3, H4) |
| [R1.3.0/models-history-frozen-era/](R1.3.0/models-history-frozen-era/README.md) | The frozen-era models history: the 2025/26 table the Models page showed, how it was built outside the repository, the score tables behind the checked-in replay and xP accuracy, and the 2026/27 GW1–6 replay (`models_history_2627_replay.json`) and its xP accuracy season (`xp_accuracy_2026-27_replay.json`), which the app showed until the evaluations published the live season | Replaced by the history the weekly backtest rebuilds from the registered strategies (ORC-06, [DL-94](../../decisions/DL-94.md) item 7) |
