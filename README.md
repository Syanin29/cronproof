# CronProof

**Discipline: Precision** — Code Olympics Winter Championship 2026
(build window 18 Dec 18:00 UTC – 21 Dec 18:00 UTC).

A cron-expression engine where being right is the product. Python 3,
standard library only (`zoneinfo`, `unittest`) — zero dependencies, so a
judge can run everything from a clean checkout with one command:

```bash
python3 -m unittest discover -s tests -v
```

26 tests, including brute-force minute-scanning oracles that
differentially check `next_after` and `prev_before` on seeded random
expressions and across DST transitions in five time zones, hostile-input
fuzzing (3,000 mutated strings must raise `CronError` or parse — never any
other exception, never hang), and named DST/leap/month-end cases.

## Usage

```bash
# Next occurrence (DST gap in New York: 02:30 does not exist on 8 Mar 2026,
# default policy shifts forward to the first valid instant, 03:00 EDT)
python3 -m cronproof next "30 2 * * *" --tz America/New_York --from 2026-03-07T12:00:00
# 2026-03-08T03:00:00-04:00

# Leap day across the non-leap century year 2100
python3 -m cronproof next "0 0 29 2 *" --from 2096-03-01T00:00:00
# 2104-02-29T00:00:00+00:00

# Schedule intersection: 09:00 on a weekday that is also the 1st
python3 -m cronproof intersect "0 9 * * MON-FRI" "0 9 1 * *" --from 2026-01-02T00:00:00
# 2026-04-01T09:00:00+00:00

# Explain + per-field proof trace
python3 -m cronproof explain "0 0 13 * FRI" --from 2026-01-13T00:00:00
```

Commands: `next`, `prev`, `check`, `explain`, `intersect`.
Flags: `--tz`, `--from`, `--count`, `--json`,
`--gap shift-forward|skip`, `--fold first|second|both`.
Exit codes: 0 ok, 2 parse/usage error, 3 no occurrence within search bound.

Library API: `parse`, `next_after`, `prev_before`, `next_n`,
`intersect_next`, `explain`, `proof_trace`, `CronError`.

## Semantics (each pinned by a named test)

- 5 fields; lists, ranges, steps (`*/15`, `9-17`, `2/20`), `JAN-DEC` /
  `SUN-SAT` names, `@daily`-style aliases, `?` = `*` in DOM/DOW.
  Day-of-week 0 and 7 are both Sunday.
- Extensions: `L` (last day), `L-n`, `LW` (last weekday), `nW` (nearest
  weekday, never crossing a month boundary), `xL` (last x-day),
  `x#n` (n-th x-day; a missing 5th does not fire that month),
  `L` alone in day-of-week = Saturday.
- DOM/DOW interaction: Vixie OR when both fields are restricted,
  otherwise the restricted field decides.
- Occurrences are minute-aligned; `next_after` is strict (`> t`),
  `prev_before` is strict (`< t`); seconds round in the search direction.
- DST gaps: `shift-forward` (default) to the first valid instant, or `skip`.
  DST folds: `first` (default), `second`, or `both`.
  Tested in America/New_York, Europe/London, Australia/Lord_Howe
  (30-minute DST), Pacific/Apia (the skipped 30 Dec 2011), Asia/Makassar.
- Impossible expressions (`0 0 31 2 *`) are valid syntax; search is bounded
  at 9 years (covers the 8-year leap gap across a non-leap century) and
  returns "no occurrence" (exit 3) instead of looping forever.
- Hostile input raises `CronError` with field index and character span;
  oversized input (>512 chars) is rejected.

## Design decisions

- Field-jumping search (month -> day -> hour -> minute) instead of minute
  or day stepping: impossible expressions terminate in ~2 ms and dense
  `next_n("* * * * *", 200)` takes ~11 ms (the earlier day-stepping engine
  needed ~4.8 s for `next_n(50)`), while the test oracles still brute-force
  minute by minute independently. Within 48 h of a UTC-offset transition
  the search starts 2 days back and buffers 2 days past the best hit,
  because a wall time before `t` can map to an instant after `t`
  (second fold occurrence, gap shift-forward, Apia's skipped day).
- All instant comparisons are done in UTC. Python compares aware datetimes
  with the same `tzinfo` by wall time, ignoring `fold` — the exact bug that
  makes naive DST-fold code return the wrong occurrence. A named test
  (`test_new_york_fold_policies`) pins this.
- Gap shift-forward binary-searches the UTC transition instant, so a
  02:30 job on spring-forward day fires at 03:00 (first valid instant),
  not 03:30.

## AI tools

AI assistance (Muse) was used for planning, implementation, and test design
during the build window, as allowed by the rules. The semantics above were
specified before implementation (see `DESIGN.md`, committed pre-kickoff as
planning only), and every claim in this README maps to a named test in
`tests/test_cronproof.py`.
