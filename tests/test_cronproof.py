import json
import random
import time
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, ".")
from cronproof import (CronError, parse, next_after, prev_before, next_n,
                       intersect_next, intersect_n, explain, proof_trace)

UTC = timezone.utc
NY = ZoneInfo("America/New_York")
LONDON = ZoneInfo("Europe/London")
LORD_HOWE = ZoneInfo("Australia/Lord_Howe")
APIA = ZoneInfo("Pacific/Apia")
MAKASSAR = ZoneInfo("Asia/Makassar")


def dt(y, mo, d, h=0, mi=0, tz=UTC, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=tz)


class ParserTests(unittest.TestCase):
    def test_basic_and_aliases(self):
        self.assertEqual(parse("@daily").field_texts, ("0", "0", "*", "*", "*"))
        self.assertEqual(parse("*/15 9-17 * * MON-FRI").minutes, frozenset({0, 15, 30, 45}))
        self.assertEqual(parse("0 0 * JAN,MAR *").months, frozenset({1, 3}))
        self.assertEqual(parse("0 0 ? * 7").dow, frozenset({0}))  # 7=Sunday
        self.assertEqual(parse("2/20 * * * *").minutes, frozenset({2, 22, 42}))

    def test_errors_have_field_and_span(self):
        for bad in ["61 * * * *", "* 24 * * *", "* * 0 * *", "* * * 13 *",
                    "* * * * 8", "*/0 * * * *", "5-2 * * * *", "a b c d e",
                    "* * * *", "* * * * * *", "", "@reboot", "0 0 32 1 *",
                    "0 0 * * 5#6", "0 0 * * FOO", "1,,2 * * * *", "0 0 L/2 * *"]:
            with self.assertRaises(CronError, msg=bad):
                parse(bad)
        try:
            parse("61 * * * *")
        except CronError as e:
            self.assertEqual(e.field_index, 0)
            self.assertEqual(e.span, (0, 2))

    def test_oversized_and_nonstring(self):
        with self.assertRaises(CronError):
            parse("* " * 400)
        with self.assertRaises(CronError):
            parse(None)

    def test_hostile_fuzz_never_crashes(self):
        rng = random.Random(20261219)
        alphabet = "0123456789*/,-LW#?@ ABCDEFGHIJKLMNOPQRSTUVWXYZ\x00\t"
        for _ in range(3000):
            s = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 40)))
            try:
                e = parse(s)
                nxt = next_after(e, dt(2026, 1, 1))
                if nxt is not None:
                    self.assertGreater(nxt, dt(2026, 1, 1))
            except CronError:
                pass


class EngineTests(unittest.TestCase):
    def test_next_prev_strict_and_seconds(self):
        e = "0 12 * * *"
        self.assertEqual(next_after(e, dt(2026, 1, 1, 12, 0)), dt(2026, 1, 2, 12, 0))
        self.assertEqual(next_after(e, dt(2026, 1, 1, 11, 59, s=59)), dt(2026, 1, 1, 12, 0))
        self.assertEqual(prev_before(e, dt(2026, 1, 1, 12, 0)), dt(2025, 12, 31, 12, 0))
        self.assertEqual(prev_before(e, dt(2026, 1, 1, 12, 0, s=1)), dt(2026, 1, 1, 12, 0))

    def test_dom_dow_or_semantics(self):
        # 13th OR Friday: Jan 2026 Fridays 2,9,16,23,30; 13th is Tuesday.
        hits = next_n("0 0 13 * FRI", dt(2026, 1, 1), 4)
        self.assertEqual([h.day for h in hits], [2, 9, 13, 16])
        # DOM restricted only
        self.assertEqual(next_after("0 0 13 * *", dt(2026, 1, 13)).day, 13)
        self.assertEqual(next_after("0 0 13 * *", dt(2026, 1, 13, 0, 1)).month, 2)
        # DOW restricted only
        self.assertEqual(next_after("0 0 * * MON", dt(2026, 1, 1)).day, 5)

    def test_leap_and_century(self):
        self.assertEqual(next_after("0 0 29 2 *", dt(2025, 1, 1)), dt(2028, 2, 29))
        self.assertEqual(next_after("0 0 29 2 *", dt(2096, 3, 1)), dt(2104, 2, 29))

    def test_impossible_returns_none(self):
        self.assertIsNone(next_after("0 0 31 2 *", dt(2026, 1, 1)))
        self.assertIsNone(prev_before("0 0 30 2 *", dt(2026, 1, 1)))

    def test_L_W_hash(self):
        self.assertEqual(next_after("0 0 L * *", dt(2026, 2, 1)), dt(2026, 2, 28))
        self.assertEqual(next_after("0 0 L-1 * *", dt(2026, 2, 1)), dt(2026, 2, 27))
        # 1 Aug 2026 is Saturday -> 1W fires Mon 3 Aug
        self.assertEqual(next_after("0 0 1W * *", dt(2026, 7, 15)), dt(2026, 8, 3))
        # 31 May 2026 is Sunday -> 31W fires Fri 29 May (no month crossing)
        self.assertEqual(next_after("0 0 31W * *", dt(2026, 5, 1)), dt(2026, 5, 29))
        self.assertEqual(next_after("0 0 LW * *", dt(2026, 5, 1)), dt(2026, 5, 29))
        # last Friday Jan 2026 = 30th; 2nd Monday = 12th; 5th Monday absent Feb 2026
        self.assertEqual(next_after("0 0 * * 5L", dt(2026, 1, 1)), dt(2026, 1, 30))
        self.assertEqual(next_after("0 0 * * MON#2", dt(2026, 1, 1)), dt(2026, 1, 12))
        self.assertEqual(next_after("0 0 * * MON#5", dt(2026, 2, 1)), dt(2026, 3, 30))
        self.assertEqual(next_after("0 0 * * L", dt(2026, 1, 1)).weekday(), 5)  # Saturday

    def test_year_boundary_and_makassar_no_dst(self):
        self.assertEqual(next_after("0 0 1 1 *", dt(2026, 12, 31, 23, 59)), dt(2027, 1, 1))
        hit = next_after("30 8 * * *", dt(2026, 6, 1, 0, 0, tz=MAKASSAR))
        self.assertEqual(hit.utcoffset(), timedelta(hours=8))
        self.assertEqual((hit.hour, hit.minute), (8, 30))


class DstTests(unittest.TestCase):
    def test_new_york_gap_shift_and_skip(self):
        # 8 Mar 2026 02:30 does not exist in NY.
        t = dt(2026, 3, 7, 12, 0, tz=NY)
        hit = next_after("30 2 * * *", t)
        self.assertEqual((hit.month, hit.day, hit.hour, hit.minute), (3, 8, 3, 0))
        hit_skip = next_after("30 2 * * *", t, gap="skip")
        self.assertEqual((hit_skip.day, hit_skip.hour, hit_skip.minute), (9, 2, 30))

    def test_new_york_fold_policies(self):
        # 1 Nov 2026 01:30 occurs twice in NY.
        t = dt(2026, 10, 31, 12, 0, tz=NY)
        first = next_after("30 1 * * *", t, fold="first")
        second = next_after("30 1 * * *", t, fold="second")
        self.assertEqual(second.astimezone(UTC) - first.astimezone(UTC), timedelta(hours=1))
        both = next_n("30 1 * * *", t, 2, fold="both")
        self.assertEqual(both[1].astimezone(UTC) - both[0].astimezone(UTC), timedelta(hours=1))

    def test_london_dst(self):
        # 29 Mar 2026 01:30 gap; 25 Oct 2026 01:30 fold.
        hit = next_after("30 1 * * *", dt(2026, 3, 28, 12, 0, tz=LONDON))
        self.assertEqual((hit.day, hit.hour, hit.minute), (29, 2, 0))
        both = next_n("30 1 * * *", dt(2026, 10, 24, 12, 0, tz=LONDON), 2, fold="both")
        self.assertEqual(both[1].astimezone(UTC) - both[0].astimezone(UTC), timedelta(hours=1))

    def test_lord_howe_half_hour_dst(self):
        # DST ends 5 Apr 2026 (02:00 -> 01:30): 01:45 occurs twice, 30m apart.
        both = next_n("45 1 * * *", dt(2026, 4, 4, 12, 0, tz=LORD_HOWE), 2, fold="both")
        self.assertEqual(both[1].astimezone(UTC) - both[0].astimezone(UTC), timedelta(minutes=30))

    def test_apia_skipped_day(self):
        # 30 Dec 2011 was skipped entirely in Pacific/Apia.
        hit = next_after("0 12 * * *", dt(2011, 12, 29, 13, 0, tz=APIA), gap="skip")
        self.assertEqual((hit.year, hit.month, hit.day), (2011, 12, 31))


class OracleTests(unittest.TestCase):
    """Differential test: brute-force minute scanner vs engine (UTC)."""

    def oracle_next(self, expr, t, limit_minutes=60 * 24 * 40):
        cur = t.replace(second=0, microsecond=0) + timedelta(minutes=1)
        for _ in range(limit_minutes):
            if expr.matches_wall(cur.replace(tzinfo=None)):
                return cur
            cur += timedelta(minutes=1)
        return None

    def test_seeded_random_differential(self):
        rng = random.Random(42)
        for _ in range(60):
            minute = rng.choice(["*", "*/7", str(rng.randrange(60)), "0,30"])
            hour = rng.choice(["*", "*/5", str(rng.randrange(24)), "9-17"])
            dom = rng.choice(["*", str(rng.randrange(1, 29)), "L", "1,15"])
            month = rng.choice(["*", str(rng.randrange(1, 13)), "JAN-JUN"])
            dow = rng.choice(["*", "MON-FRI", str(rng.randrange(7)), "5L"])
            src = f"{minute} {hour} {dom} {month} {dow}"
            expr = parse(src)
            t = dt(2026, rng.randrange(1, 13), rng.randrange(1, 28), rng.randrange(24))
            expected = self.oracle_next(expr, t)
            got = next_after(expr, t)
            if expected is not None:
                self.assertEqual(got, expected, src)
            if got is not None:
                self.assertTrue(expr.matches_wall(got.replace(tzinfo=None)), src)
                # prev(next(t)) round-trips back to <= t side: prev of got+1m == got
                self.assertEqual(prev_before(expr, got + timedelta(minutes=1)), got, src)

    def test_next_n_monotonic(self):
        hits = next_n("*/13 * * * *", dt(2026, 1, 1), 50)
        self.assertTrue(all(b > a for a, b in zip(hits, hits[1:])))


class ExplainIntersectCliTests(unittest.TestCase):
    def test_explain_and_proof(self):
        self.assertIn("OR", explain("0 0 13 * FRI"))
        trace = proof_trace("0 12 * * MON", dt(2026, 1, 5, 12, 0))  # Monday
        self.assertTrue(trace["matches"])
        self.assertFalse(proof_trace("0 12 * * MON", dt(2026, 1, 6, 12, 0))["matches"])

    def test_intersect(self):
        hit = intersect_next("0 9 * * MON-FRI", "0 9 1 * *", dt(2026, 1, 2))
        # 1 Jan 2026 Thu but strictly after Jan1 00:00 -> next 1st on weekday: 1 Apr Wed?
        # Feb 1 Sun, Mar 1 Sun, Apr 1 Wed.
        self.assertEqual(hit, dt(2026, 4, 1, 9, 0))

    def test_cli_exit_codes_and_json(self):
        ok = subprocess.run([sys.executable, "-m", "cronproof", "next", "0 12 * * *",
                             "--from", "2026-01-01T00:00:00", "--json"],
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("2026-01-01T12:00:00+00:00", ok.stdout)
        bad = subprocess.run([sys.executable, "-m", "cronproof", "next", "61 * * * *"],
                             capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        none = subprocess.run([sys.executable, "-m", "cronproof", "next", "0 0 31 2 *",
                               "--from", "2026-01-01T00:00:00"],
                              capture_output=True, text=True)
        self.assertEqual(none.returncode, 3)


class FieldJumpingTests(unittest.TestCase):
    """Day-2 engine: month->day->hour->minute jumping, not minute stepping."""

    def test_dense_and_impossible_are_fast(self):
        import time
        t0 = time.time()
        hits = next_n("* * * * *", dt(2026, 1, 1), 200)
        self.assertEqual(hits[-1], dt(2026, 1, 1, 3, 20))
        self.assertIsNone(next_after("0 0 31 2 *", dt(2026, 1, 1)))
        self.assertEqual(next_after("0 0 29 2 *", dt(2096, 3, 1)), dt(2104, 2, 29))
        # Old day-stepping engine needed ~4.8 s for next_n(50) dense alone.
        self.assertLess(time.time() - t0, 2.0)

    def test_prev_named_edges(self):
        self.assertEqual(prev_before("0 0 L * *", dt(2026, 3, 1)), dt(2026, 2, 28))
        self.assertEqual(prev_before("0 0 31 * *", dt(2026, 3, 1)), dt(2026, 1, 31))
        self.assertEqual(prev_before("0 0 1W * *", dt(2026, 8, 10)), dt(2026, 8, 3))
        self.assertEqual(prev_before("0 0 * * MON#5", dt(2026, 4, 1)), dt(2026, 3, 30))
        self.assertEqual(prev_before("0 0 * * 5L", dt(2026, 3, 1)), dt(2026, 2, 27))
        # DOM/DOW OR backwards: 13th OR Friday, Jan 2026.
        self.assertEqual(prev_before("0 0 13 * FRI", dt(2026, 1, 14)), dt(2026, 1, 13))
        self.assertEqual(prev_before("0 0 13 * FRI", dt(2026, 1, 13)), dt(2026, 1, 9))
        # Leap century backwards: 2100 is not a leap year.
        self.assertEqual(prev_before("0 0 29 2 *", dt(2100, 3, 1)), dt(2096, 2, 29))
        self.assertEqual(prev_before("0 0 29 2 *", dt(2028, 2, 29)), dt(2024, 2, 29))

    def test_unknown_policies_rejected_upfront(self):
        # Even with no DST anywhere near, a bogus policy is an error,
        # not silently ignored.
        with self.assertRaises(CronError):
            next_after("0 12 * * *", dt(2026, 1, 1), gap="bogus")
        with self.assertRaises(CronError):
            prev_before("0 12 * * *", dt(2026, 1, 1), fold="bogus")


class DstPrevAndOracleTests(unittest.TestCase):
    """Prev across DST + instant-scanning oracle (gap=skip, fold=both:
    the occurrence set is exactly the instants whose wall time matches)."""

    def oracle_instant(self, expr, t, direction, limit_minutes=60 * 24 * 10):
        cur = t.astimezone(UTC).replace(second=0, microsecond=0) \
            + timedelta(minutes=direction)
        for _ in range(limit_minutes):
            if expr.matches_wall(cur.astimezone(t.tzinfo).replace(tzinfo=None)):
                return cur
            cur += timedelta(minutes=direction)
        return None

    def check(self, src, t, direction):
        expr = parse(src)
        expected = self.oracle_instant(expr, t, direction)
        got = (next_after if direction > 0 else prev_before)(
            expr, t, gap="skip", fold="both")
        self.assertIsNotNone(expected, src)
        self.assertEqual(got.astimezone(UTC), expected, src)

    def test_dst_oracle_all_zones(self):
        # America/New_York spring gap + fall fold, both directions.
        self.check("30 1,2,3 * * *", dt(2026, 3, 7, 12, 0, tz=NY), +1)
        self.check("30 1,2,3 * * *", dt(2026, 3, 9, 12, 0, tz=NY), -1)
        self.check("30,46 1 * * *", dt(2026, 10, 31, 12, 0, tz=NY), +1)
        self.check("30,46 1 * * *", dt(2026, 11, 2, 12, 0, tz=NY), -1)
        # Inside the fold: t=01:45 first pass; next is 01:46 first pass,
        # not 01:30 second pass. Prev from 01:45 second pass is 01:30 second.
        inside0 = datetime(2026, 11, 1, 1, 45, tzinfo=NY, fold=0)
        inside1 = datetime(2026, 11, 1, 1, 45, tzinfo=NY, fold=1)
        self.check("30,46 1 * * *", inside0, +1)
        self.check("30,46 1 * * *", inside1, -1)
        # Europe/London gap (29 Mar) + fold (25 Oct).
        self.check("30 0,1,2 * * *", dt(2026, 3, 28, 12, 0, tz=LONDON), +1)
        self.check("30 0,1,2 * * *", dt(2026, 3, 30, 12, 0, tz=LONDON), -1)
        self.check("30,46 1 * * *", dt(2026, 10, 24, 12, 0, tz=LONDON), +1)
        self.check("30,46 1 * * *", dt(2026, 10, 26, 12, 0, tz=LONDON), -1)
        # Australia/Lord_Howe 30-minute fold (5 Apr) + gap (4 Oct).
        self.check("45 1 * * *", dt(2026, 4, 4, 12, 0, tz=LORD_HOWE), +1)
        self.check("45 1 * * *", dt(2026, 4, 6, 12, 0, tz=LORD_HOWE), -1)
        self.check("15 2 * * *", dt(2026, 10, 3, 12, 0, tz=LORD_HOWE), +1)
        self.check("15 2 * * *", dt(2026, 10, 5, 12, 0, tz=LORD_HOWE), -1)
        # Pacific/Apia skipped 30 Dec 2011 entirely.
        self.check("0 0,12 * * *", dt(2011, 12, 29, 13, 0, tz=APIA), +1)
        self.check("0 0,12 * * *", dt(2012, 1, 1, 0, 0, tz=APIA), -1)
        # Asia/Makassar: no DST, offset always +08.
        self.check("30 8 * * MON-FRI", dt(2026, 6, 5, 12, 0, tz=MAKASSAR), +1)
        self.check("30 8 * * MON-FRI", dt(2026, 6, 8, 12, 0, tz=MAKASSAR), -1)

    def test_prev_gap_and_fold_policies_named(self):
        # NY gap: shifted occurrence is 03:00 EDT on 8 Mar 2026.
        hit = prev_before("30 2 * * *", dt(2026, 3, 8, 4, 0, tz=NY))
        self.assertEqual(hit.astimezone(UTC), dt(2026, 3, 8, 7, 0))
        hit = prev_before("30 2 * * *", dt(2026, 3, 8, 3, 0, tz=NY))
        self.assertEqual((hit.day, hit.hour, hit.minute), (7, 2, 30))
        hit = prev_before("30 2 * * *", dt(2026, 3, 9, 12, 0, tz=NY), gap="skip")
        self.assertEqual((hit.day, hit.hour), (9, 2))
        # NY fold policies backwards differ by exactly one hour.
        first = prev_before("30 1 * * *", dt(2026, 11, 2, tz=NY), fold="first")
        second = prev_before("30 1 * * *", dt(2026, 11, 2, tz=NY), fold="second")
        self.assertEqual(second.astimezone(UTC) - first.astimezone(UTC),
                         timedelta(hours=1))
        # London gap backwards: shifted to 02:00 BST on 29 Mar 2026.
        hit = prev_before("30 1 * * *", dt(2026, 3, 29, 3, 0, tz=LONDON))
        self.assertEqual(hit.astimezone(UTC), dt(2026, 3, 29, 1, 0))
        # Lord Howe gap forwards: 02:15 on 4 Oct 2026 shifts to 02:30 +11.
        hit = next_after("15 2 * * *", dt(2026, 10, 3, 12, 0, tz=LORD_HOWE))
        self.assertEqual((hit.day, hit.hour, hit.minute), (4, 2, 30))
        self.assertEqual(hit.utcoffset(), timedelta(hours=11))
        # Apia shift-forward lands on the first valid instant: 31 Dec 00:00 +14.
        hit = next_after("0 12 * * *", dt(2011, 12, 29, 13, 0, tz=APIA))
        self.assertEqual(hit.astimezone(UTC), dt(2011, 12, 30, 10, 0))
        self.assertEqual((hit.day, hit.hour), (31, 0))

    def test_seeded_random_prev_differential(self):
        rng = random.Random(1234)
        for _ in range(40):
            minute = rng.choice(["*", "*/11", str(rng.randrange(60)), "5,25,45"])
            hour = rng.choice(["*", "*/6", str(rng.randrange(24)), "9-17"])
            dom = rng.choice(["*", str(rng.randrange(1, 29)), "L", "LW", "15W"])
            month = rng.choice(["*", str(rng.randrange(1, 13)), "JAN-JUN"])
            dow = rng.choice(["*", "MON-FRI", str(rng.randrange(7)), "5L", "MON#2"])
            src = f"{minute} {hour} {dom} {month} {dow}"
            expr = parse(src)
            t = dt(2026, rng.randrange(1, 13), rng.randrange(1, 28), rng.randrange(24))
            expected = self.oracle_instant(expr, t, -1, limit_minutes=60 * 24 * 70)
            got = prev_before(expr, t)
            if expected is not None:
                self.assertEqual(got.astimezone(UTC), expected, src)
            if got is not None:
                self.assertLess(got.astimezone(UTC), t.astimezone(UTC), src)
                # next(prev(t)-1m) round-trips back to prev(t).
                self.assertEqual(next_after(expr, got - timedelta(minutes=1)), got, src)


class Day3ExplainIntersectCliFuzzTests(unittest.TestCase):
    """Day 3: explain/proof, intersect, CLI hardening, hostile fuzz."""

    def run_cli(self, *argv):
        return subprocess.run([sys.executable, "-m", "cronproof", *argv],
                              capture_output=True, text=True)

    def test_explain_human_readable_specials_and_alias(self):
        text = explain("0 0 13 * FRI")
        self.assertIn("day-of-month: 13", text)
        self.assertIn("day-of-week: Friday", text)
        self.assertIn("OR", text)
        text = explain("30 2 L-1 JAN-MAR MON#2")
        self.assertIn("1 day(s) before the last day", text)
        self.assertIn("January, February, March", text)
        self.assertIn("2nd Monday", text)
        self.assertIn("last Friday", explain("0 0 * * 5L"))
        self.assertIn("nearest weekday to day 15", explain("0 0 15W * *"))
        self.assertIn("every day", explain("@daily"))

    def test_proof_trace_unrestricted_and_gap_occurrence(self):
        trace = proof_trace("* * * * *", dt(2026, 1, 5, 12, 0))
        self.assertTrue(trace["day-of-month"])   # unrestricted, not False
        self.assertTrue(trace["day-of-week"])
        self.assertFalse(trace["dom_restricted"])
        self.assertTrue(trace["matches"] and trace["occurrence"])
        # Gap shift-forward landing: 02:30 job firing 03:00 EDT 8 Mar 2026
        # does not wall-match, but is an occurrence under the default policy.
        landing = dt(2026, 3, 8, 3, 0, tz=NY)
        trace = proof_trace("30 2 * * *", landing)
        self.assertFalse(trace["matches"])
        self.assertTrue(trace["occurrence"])
        self.assertFalse(proof_trace("30 2 * * *", landing, gap="skip")["occurrence"])
        # OR day rule: Friday the 2nd matches via DOW, 13th via DOM.
        self.assertTrue(proof_trace("0 0 13 * FRI", dt(2026, 1, 2))["matches"])
        self.assertTrue(proof_trace("0 0 13 * FRI", dt(2026, 1, 13))["matches"])
        self.assertFalse(proof_trace("0 0 13 * FRI", dt(2026, 1, 14))["matches"])

    def test_intersect_gap_shifted_and_fold_both(self):
        # Both schedules shift 02:30 -> 03:00 EDT on Sun 8 Mar 2026; the
        # common instant is that landing, not the following Sunday.
        hit = intersect_next("30 2 * * *", "30 2 * * SUN", dt(2026, 3, 7, 12, 0, tz=NY))
        self.assertEqual(hit.astimezone(UTC), dt(2026, 3, 8, 7, 0))
        hits = intersect_n("30 1 * * *", "30 1 * * SUN",
                           dt(2026, 10, 31, 12, 0, tz=NY), 2, fold="both")
        self.assertEqual(hits[1].astimezone(UTC) - hits[0].astimezone(UTC),
                         timedelta(hours=1))

    def test_intersect_n_and_disjoint_returns_none_not_crash(self):
        hits = intersect_n("0 9 * * MON-FRI", "0 9 1 * *", dt(2026, 1, 2), 3)
        self.assertEqual(hits, [dt(2026, 4, 1, 9, 0), dt(2026, 5, 1, 9, 0),
                                dt(2026, 6, 1, 9, 0)])
        t0 = time.time()
        self.assertIsNone(intersect_next("0 0 1 1 *", "0 0 2 1 *", dt(2026, 1, 1)))
        self.assertIsNone(intersect_next("0 * * * *", "30 * * * *",
                                         dt(2026, 1, 1), max_steps=200))
        self.assertLess(time.time() - t0, 2.0)  # bounded, never hangs/crashes

    def test_search_calendar_edges_no_overflow(self):
        self.assertIsNone(next_after("0 0 1 1 *", dt(9999, 6, 1)))
        self.assertEqual(prev_before("0 0 1 1 *", dt(1, 6, 1)), dt(1, 1, 1))
        self.assertIsNone(prev_before("0 0 1 1 *", dt(1, 1, 1)))

    def test_cli_all_commands_tz_count_json(self):
        r = self.run_cli("prev", "0 12 * * *", "--count", "2",
                         "--from", "2026-01-03T00:00:00", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["occurrences"],
                         ["2026-01-02T12:00:00+00:00", "2026-01-01T12:00:00+00:00"])
        r = self.run_cli("next", "30 8 * * *", "--tz", "Asia/Makassar",
                         "--from", "2026-06-01T00:00:00", "--count", "2")
        self.assertEqual(r.stdout.splitlines(),
                         ["2026-06-01T08:30:00+08:00", "2026-06-02T08:30:00+08:00"])
        r = self.run_cli("check", "0 0 13 * FRI", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["valid"])
        r = self.run_cli("explain", "0 0 13 * FRI",
                         "--from", "2026-01-13T00:00:00", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["proof"]["matches"])
        r = self.run_cli("intersect", "0 9 * * MON-FRI", "0 9 1 * *",
                         "--count", "2", "--from", "2026-01-02T00:00:00")
        self.assertEqual(r.stdout.splitlines(),
                         ["2026-04-01T09:00:00+00:00", "2026-05-01T09:00:00+00:00"])

    def test_cli_usage_errors_exit2_never_silent(self):
        cases = [
            ("next", "0 12 * * *", "0 13 * * *"),          # extra expression
            ("intersect", "0 12 * * *"),                   # missing second
            ("next", "0 12 * * *", "--count", "0"),
            ("next", "0 12 * * *", "--count", "-3"),
            ("next", "0 12 * * *", "--count", "1001"),
            ("check", "0 12 * * *", "--count", "2"),
            ("next", "0 12 * * *", "--tz", "Nope/Zone"),
            ("next", "0 12 * * *", "--from", "not-a-date"),
            ("next", "61 * * * *", "--json"),
        ]
        for argv in cases:
            r = self.run_cli(*argv)
            self.assertEqual(r.returncode, 2, (argv, r.stdout, r.stderr))
            self.assertEqual(r.stdout, "", argv)

    def test_hostile_fuzz_unicode_mutations_never_crashes(self):
        rng = random.Random(20261221)
        alphabet = ("0123456789*/,-LW#?@ ABCXYZabcxyz\x00\x1f\t\n"
                    "é٥５𝕏~!%^&()_+=[]{}|;:'\"<>\\")
        seeds = ["30 2 L-1 JAN-MAR MON#2", "*/15 9-17 * * MON-FRI",
                 "0 0 29 2 *", "@daily", "0 0 15W * 5L"]
        inputs = ["".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 60)))
                  for _ in range(4000)]
        for _ in range(2000):  # mutations of valid expressions
            s = list(rng.choice(seeds))
            for _ in range(rng.randrange(1, 4)):
                if s:
                    s[rng.randrange(len(s))] = rng.choice(alphabet)
            inputs.append("".join(s))
        t0 = time.time()
        for s in inputs:
            try:
                e = parse(s)
                nxt = next_after(e, dt(2026, 1, 1))
                prv = prev_before(e, dt(2026, 1, 1))
                explain(e)
                proof_trace(e, dt(2026, 1, 1))
                if nxt is not None:
                    self.assertGreater(nxt, dt(2026, 1, 1))
                if prv is not None:
                    self.assertLess(prv, dt(2026, 1, 1))
            except CronError:
                pass  # the only allowed failure mode
        self.assertLess(time.time() - t0, 20.0)  # never hangs

    def test_readme_examples_verified(self):
        cases = [
            (("next", "30 2 * * *", "--tz", "America/New_York",
              "--from", "2026-03-07T12:00:00"), "2026-03-08T03:00:00-04:00"),
            (("next", "0 0 29 2 *", "--from", "2096-03-01T00:00:00"),
             "2104-02-29T00:00:00+00:00"),
            (("intersect", "0 9 * * MON-FRI", "0 9 1 * *",
              "--from", "2026-01-02T00:00:00"), "2026-04-01T09:00:00+00:00"),
        ]
        for argv, expected in cases:
            r = self.run_cli(*argv)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, expected), argv)
        r = self.run_cli("explain", "0 0 13 * FRI", "--from", "2026-01-13T00:00:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("day-of-week: Friday", r.stdout)
        self.assertIn("'matches': True", r.stdout)


if __name__ == "__main__":
    unittest.main()
