# CronProof

**Discipline: Precision** — Code Olympics Winter Championship 2026 (18–21 Dec 2026).

> Status: planning only. No implementation code exists in this repository yet.
> Per rule R1, all submission code will be written between 18 Dec 18:00 UTC and
> 21 Dec 18:00 UTC, and the commit history will show the build.

## The idea

A cron-expression engine where being right is the product:

- Parse 5-field cron expressions (lists, ranges, steps, month/weekday names,
  `@daily`-style aliases, and the `L` / `W` / `#` extensions) with precise,
  span-located error messages for hostile input — never a crash, never a
  silent guess.
- Compute next / previous occurrences in any IANA time zone with explicit,
  documented policies for DST gaps (spring forward) and folds (fall back).
- Explain an expression in plain language and show *why* a given occurrence
  matches (a per-field proof trace).
- Intersect two schedules: find the next time both expressions fire.
- Ship a test suite that runs with one command, including a brute-force
  minute-scanning oracle that differentially checks the fast engine on
  seeded random expressions, plus named edge cases (leap day, month ends,
  DST transitions, the skipped day in Pacific/Apia, hostile/malformed input).

## Planned stack

Python 3, standard library only (`zoneinfo`, `unittest`). Zero dependencies,
so a judge can run everything from a clean checkout with one command.

## AI tools

AI assistance (Muse) is used for planning, implementation and test design
during the build window. Every part of the final code will be reviewed and
must be explainable by the entrant; this section will be expanded in the
final README with exactly how the tools were used.

## Build plan (18–21 Dec 2026, UTC)

- 18 Dec 18:00–24:00 — parser + error spans + parser tests.
- 19 Dec — occurrence engine (next/prev), time zones, DST policies, oracle tests.
- 20 Dec — explain/proof trace, schedule intersection, CLI, hostile-input fuzz tests.
- 21 Dec — hardening, README with worked examples, demo video, submit before 18:00 UTC.
