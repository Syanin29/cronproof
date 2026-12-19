import random
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, ".")
from cronproof import (CronError, parse, next_after, prev_before, next_n,
                       intersect_next, explain, proof_trace)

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


if __name__ == "__main__":
    unittest.main()
