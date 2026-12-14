# CronProof — design sketch (pre-kickoff planning, no code)

Rule R1 allows planning, sketching and stack choice before 18 Dec 18:00 UTC.
This file is that sketch. All code is written inside the window.

## Semantics to pin down first (documented in final README, each with tests)

1. Day-of-month / day-of-week interaction: Vixie-cron OR semantics when both
   are restricted; AND when one is `*`. Named tests for both branches.
2. `L` in day-of-month = last day of month; `xL` in day-of-week = last x-day;
   `L` alone in day-of-week = Saturday (7). `W` = nearest weekday, never
   crossing a month boundary. `x#n` = n-th x-day; a 5th that does not exist
   simply does not fire that month.
3. DST gap (local time does not exist): policy flag, default `shift-forward`
   to the first valid instant; alternative `skip`.
4. DST fold (local time occurs twice): policy flag, default `first`;
   alternatives `second`, `both` (for next_n enumeration).
5. Occurrences are minute-aligned; `next_after(t)` is strict (> t),
   `prev_before(t)` is strict (< t). Seconds/microseconds in `t` are handled
   by rounding direction, tested explicitly.
6. Impossible expressions (e.g. `0 0 31 2 *`) are valid syntax; next search
   is bounded (5 years incl. a leap cycle + margin) and returns "no
   occurrence" instead of looping forever.

## Architecture (planned modules)

- `cronproof/errors.py` — `CronError` with field index, span, expected text.
- `cronproof/parser.py` — tokenizer + field parsers → immutable `Expression`.
- `cronproof/engine.py` — field-jumping next/prev search (no minute stepping
  in production code), time-zone aware via `zoneinfo`.
- `cronproof/explain.py` — plain-language description + proof trace.
- `cronproof/intersect.py` — next common occurrence of two expressions.
- `cronproof/cli.py` — `next`, `prev`, `check`, `explain`, `intersect`,
  `--tz`, `--count`, `--json`, DST policy flags. Exit codes: 0 ok,
  2 parse error, 3 no occurrence in bound.

## Test strategy (the Precision score)

- One command: `python -m unittest discover -s tests -v` (stdlib only).
- Brute-force oracle in tests: independent minute scanner + predicate;
  seeded random expressions differentially compared against the engine
  (next, prev, membership, monotonicity of next_n, prev∘next inverse).
- Named edge cases: 29 Feb (incl. century rule 2100), month ends, `L/W/#`,
  DST spring/fall in America/New_York and Europe/London, 30-minute DST in
  Australia/Lord_Howe, Pacific/Apia 2011-12-30 skipped day, Asia/Makassar
  (no DST), year boundary, DOM/DOW OR semantics.
- Hostile input: fuzzed mutations must raise `CronError` or parse — never
  any other exception, never hang. Oversized input rejected with a limit.
- README claims each map to a named test (no untested claims).
