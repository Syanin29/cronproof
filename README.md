# CronProof

**Discipline: Precision** — Code Olympics Winter Championship 2026
(build window 18 Dec 18:00 UTC – 21 Dec 18:00 UTC).

A cron-expression engine where being right is the product. Python 3,
standard library only (`zoneinfo`, `unittest`) — zero dependencies, so a
judge can run everything from a clean checkout with one command:

```bash
python3 -m unittest discover -s tests -v
```

35 tests, including brute-force minute-scanning oracles that
differentially check `next_after` and `prev_before` on seeded random
expressions and across DST transitions in five time zones, hostile-input
fuzzing (9,000 random/unicode/mutated strings must raise `CronError` or
parse and search cleanly — never any other exception, never hang), and
named DST/leap/month-end cases. Every example below is pinned by
`test_readme_examples_verified`.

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

# Explain + per-field proof trace (13 Jan 2026 is a Tuesday: the day
# matches via day-of-month, not day-of-week, under the OR rule)
python3 -m cronproof explain "0 0 13 * FRI" --from 2026-01-13T00:00:00
# minute: 0; hour: 0; day-of-month: 13; month: every month; day-of-week: Friday; day rule: OR (both day fields restricted, Vixie semantics)
# at 2026-01-13T00:00:00+00:00: {'minute': True, 'hour': True, 'month': True, 'day-of-month': True, 'day-of-week': False, 'dom_restricted': True, 'dow_restricted': True, 'day': True, 'matches': True, 'occurrence': True}
```

Commands: `next`, `prev`, `check`, `explain`, `intersect`.
Flags: `--tz`, `--from`, `--count 1-1000` (next/prev/intersect), `--json`,
`--gap shift-forward|skip`, `--fold first|second|both`.
Exit codes: 0 ok, 2 parse/usage error, 3 no occurrence within search bound.
Usage errors (extra expression, `--count 0`, unknown zone, bad `--from`)
exit 2 — nothing is silently ignored or clamped.

Library API: `parse`, `next_after`, `prev_before`, `next_n`,
`intersect_next`, `intersect_n`, `explain`, `proof_trace`, `CronError`.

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
  oversized input (>512 chars) is rejected. Search never overflows the
  representable calendar (year 1 / 9999 edges return `None`).
- `explain` reads an expression back in words, including `L`/`W`/`#`
  specials. `proof_trace` gives a per-field verdict for an instant:
  `matches` is the wall-time verdict, `occurrence` also counts a DST gap
  shift-forward landing (02:30 firing at 03:00), and an unrestricted day
  field reports `True` rather than a misleading `False`.
- Intersection (`intersect_next`/`intersect_n`) finds instants where both
  schedules fire under the same DST policies, including a shared
  gap-shifted landing. The search is bounded (40-year horizon, covering
  the 28-year leap-day/weekday cycle); `None` means "none found within
  the bound", not a proof the schedules can never coincide.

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
  not 03:30. All instant arithmetic that must be exact (proof/intersect
  probes) is done in UTC, because aware-datetime arithmetic is wall-based:
  03:00 EDT minus one minute is 02:59 EST, not 06:59Z.

## Claim -> test map

| Claim | Test |
|---|---|
| Parser, aliases, names, steps | `test_basic_and_aliases` |
| Errors carry field + span | `test_errors_have_field_and_span` |
| Hostile fuzz never crashes/hangs | `test_hostile_fuzz_never_crashes`, `test_hostile_fuzz_unicode_mutations_never_crashes` |
| Strict next/prev, seconds | `test_next_prev_strict_and_seconds` |
| DOM/DOW OR semantics | `test_dom_dow_or_semantics` |
| Leap century, impossible = None | `test_leap_and_century`, `test_impossible_returns_none` |
| L/W/# extensions | `test_L_W_hash`, `test_prev_named_edges` |
| DST gap/fold, 5 zones, oracles | `test_new_york_gap_shift_and_skip`, `test_new_york_fold_policies`, `test_dst_oracle_all_zones`, `test_prev_gap_and_fold_policies_named` |
| Explain + proof trace | `test_explain_human_readable_specials_and_alias`, `test_proof_trace_unrestricted_and_gap_occurrence` |
| Intersect incl. gap/fold/disjoint | `test_intersect`, `test_intersect_gap_shifted_and_fold_both`, `test_intersect_n_and_disjoint_returns_none_not_crash` |
| CLI commands/tz/count/json/exit codes | `test_cli_exit_codes_and_json`, `test_cli_all_commands_tz_count_json`, `test_cli_usage_errors_exit2_never_silent` |
| README examples are real | `test_readme_examples_verified` |

## AI tools

AI assistance (Muse, via the Muse agent) was used for planning,
implementation, test design, and debugging during the build window, as
allowed by the rules — including the day-3 audit that found and fixed the
proof-trace, gap-intersection, and calendar-overflow bugs pinned by the
Day-3 tests. The semantics above were specified before implementation
(see `DESIGN.md`, committed pre-kickoff as planning only), and every claim
in this README maps to a named test in `tests/test_cronproof.py`.
