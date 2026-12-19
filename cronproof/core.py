"""CronProof core: parser, occurrence engine, explain/proof, intersection.

Semantics (each covered by named tests):
- 5 fields: minute hour day-of-month month day-of-week.
- Lists, ranges, steps, JAN-DEC / SUN-SAT names, @aliases, `?` = `*` in DOM/DOW.
- DOM extensions: L (last day), L-n, LW (last weekday), nW (nearest weekday
  to day n, never crossing a month boundary).
- DOW extensions: L alone = Saturday, xL (last x-day), x#n (n-th x-day;
  a missing 5th simply does not fire that month). DOW 0 and 7 = Sunday.
- DOM/DOW interaction is Vixie OR when both are restricted, AND otherwise.
- Occurrences are minute-aligned. next_after is strict (> t), prev_before
  is strict (< t); seconds/microseconds round in the search direction.
- DST gap policy: "shift-forward" (default, first valid instant) or "skip".
- DST fold policy: "first" (default), "second", or "both" (next_n/intersect
  enumeration; next_after returns the earliest qualifying instant).
- Search bound: 9 years (covers the 8-year leap gap across a non-leap century); impossible expressions return None instead of looping forever.
- Hostile input raises CronError with field index + character span; the
  parser never raises any other exception for string input.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

MAX_INPUT = 512
BOUND_DAYS = 366 * 9  # covers 8-year leap gap across a non-leap century

MONTHS = {n: i + 1 for i, n in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
WEEKDAYS = {n: i for i, n in enumerate(["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"])}
ALIASES = {
    "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0", "@daily": "0 0 * * *", "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}
# field index -> (name, lo, hi, names)
FIELDS = [
    ("minute", 0, 59, {}),
    ("hour", 0, 23, {}),
    ("day-of-month", 1, 31, {}),
    ("month", 1, 12, MONTHS),
    ("day-of-week", 0, 7, WEEKDAYS),
]


class CronError(ValueError):
    """Parse error with field index and character span in the source."""

    def __init__(self, message, field_index=None, span=None, source=None):
        super().__init__(message)
        self.message = message
        self.field_index = field_index
        self.span = span
        self.source = source

    def __str__(self):
        loc = ""
        if self.field_index is not None:
            loc += f" field {self.field_index} ({FIELDS[self.field_index][0]})"
        if self.span is not None:
            loc += f" chars {self.span[0]}-{self.span[1]}"
        return f"{self.message}{loc}"


@dataclass(frozen=True)
class Expression:
    source: str
    minutes: frozenset
    hours: frozenset
    dom: frozenset          # plain day numbers
    dom_special: tuple      # ('L',) ('L-',n) ('LW',) ('W',n)
    months: frozenset
    dow: frozenset          # 0=Sunday..6
    dow_special: tuple      # ('xL',x) ('#',x,n)
    dom_restricted: bool
    dow_restricted: bool
    field_texts: tuple = field(default=())

    # ---- matching -------------------------------------------------------
    def _dom_match(self, d):
        if d.day in self.dom:
            return True
        last = calendar.monthrange(d.year, d.month)[1]
        for sp in self.dom_special:
            if sp[0] == "L" and d.day == last:
                return True
            if sp[0] == "L-" and d.day == last - sp[1]:
                return True
            if sp[0] == "LW":
                x = last
                while datetime(d.year, d.month, x).weekday() >= 5:
                    x -= 1
                if d.day == x:
                    return True
            if sp[0] == "W":
                n = min(sp[1], last)
                wd = datetime(d.year, d.month, n).weekday()  # Mon=0
                if wd == 5:      # Saturday -> Friday (or Monday if n==1)
                    target = n - 1 if n > 1 else n + 2
                elif wd == 6:    # Sunday -> Monday (or Friday at month end)
                    target = n + 1 if n < last else n - 2
                else:
                    target = n
                if d.day == target:
                    return True
        return False

    def _dow_match(self, d):
        cron_dow = (d.weekday() + 1) % 7  # Mon=1 .. Sun=0
        if cron_dow in self.dow:
            return True
        last = calendar.monthrange(d.year, d.month)[1]
        for sp in self.dow_special:
            if sp[0] == "xL" and cron_dow == sp[1] and d.day + 7 > last:
                return True
            if sp[0] == "#" and cron_dow == sp[1] and (d.day - 1) // 7 + 1 == sp[2]:
                return True
        return False

    def day_match(self, d):
        if d.month not in self.months:
            return False
        dom_m, dow_m = self._dom_match(d), self._dow_match(d)
        if self.dom_restricted and self.dow_restricted:
            return dom_m or dow_m
        if self.dom_restricted:
            return dom_m
        if self.dow_restricted:
            return dow_m
        return True

    def matches_wall(self, wall: datetime) -> bool:
        """True if a naive local wall time matches (minute-aligned)."""
        return (wall.second == 0 and wall.microsecond == 0
                and wall.minute in self.minutes and wall.hour in self.hours
                and self.day_match(wall.date()))


# ---- parser -------------------------------------------------------------

def _value(tok, idx, names, span, source):
    up = tok.upper()
    if up in names:
        return names[up]
    if re.fullmatch(r"\d+", tok):
        return int(tok)
    raise CronError(f"invalid value {tok!r}", idx, span, source)


def _check_range(v, idx, span, source):
    name, lo, hi, _ = FIELDS[idx]
    if not lo <= v <= hi:
        raise CronError(f"{name} value {v} out of range {lo}-{hi}", idx, span, source)
    return v


def _parse_field(text, idx, base, source):
    """Return (values:set, specials:list, restricted:bool)."""
    name, lo, hi, names = FIELDS[idx]
    if text in ("*", "?"):
        if text == "?" and idx not in (2, 4):
            raise CronError("'?' only allowed in day-of-month/day-of-week", idx, (base, base + 1), source)
        return set(range(lo, hi + 1)), [], False
    values, specials = set(), []
    offset = 0
    for item in text.split(","):
        span = (base + offset, base + offset + len(item))
        offset += len(item) + 1
        if not item:
            raise CronError("empty list item", idx, span, source)
        if "/" in item:
            base_part, _, step_part = item.partition("/")
            if not re.fullmatch(r"\d+", step_part) or int(step_part) < 1:
                raise CronError(f"invalid step {step_part!r}", idx, span, source)
            step = int(step_part)
        else:
            base_part, step = item, 1
        up = base_part.upper()
        # specials (no step allowed)
        if idx == 2 and up in ("L", "LW") or (idx == 2 and re.fullmatch(r"L-\d+", up)) \
                or (idx == 2 and re.fullmatch(r"\d+W", up)):
            if step != 1 or "/" in item:
                raise CronError("step not allowed with L/W", idx, span, source)
            if up == "L":
                specials.append(("L",))
            elif up == "LW":
                specials.append(("LW",))
            elif up.startswith("L-"):
                n = int(up[2:])
                if n > 30:
                    raise CronError("L-n offset too large", idx, span, source)
                specials.append(("L-", n))
            else:
                n = _check_range(int(up[:-1]), idx, span, source)
                specials.append(("W", n))
            continue
        if idx == 4 and (up == "L" or re.fullmatch(r"([A-Z]{3}|\d)L", up)
                         or re.fullmatch(r"([A-Z]{3}|\d)#\d", up)):
            if "/" in item:
                raise CronError("step not allowed with L/#", idx, span, source)
            if up == "L":
                values.add(6)  # Saturday
            elif up.endswith("L"):
                x = _check_range(_value(up[:-1], idx, names, span, source), idx, span, source) % 7
                specials.append(("xL", x))
            else:
                x_part, _, n_part = up.partition("#")
                x = _check_range(_value(x_part, idx, names, span, source), idx, span, source) % 7
                n = int(n_part)
                if not 1 <= n <= 5:
                    raise CronError("# ordinal must be 1-5", idx, span, source)
                specials.append(("#", x, n))
            continue
        if any(c in up for c in "LW#?"):
            raise CronError(f"misplaced special character in {item!r}", idx, span, source)
        if base_part == "*":
            start, end = lo, hi
        elif "-" in base_part:
            a, _, b = base_part.partition("-")
            if not a or not b or "-" in b:
                raise CronError(f"invalid range {base_part!r}", idx, span, source)
            start = _check_range(_value(a, idx, names, span, source), idx, span, source)
            end = _check_range(_value(b, idx, names, span, source), idx, span, source)
            if start > end:
                raise CronError(f"range start {start} greater than end {end}", idx, span, source)
        else:
            start = _check_range(_value(base_part, idx, names, span, source), idx, span, source)
            end = hi if "/" in item else start
        for v in range(start, end + 1, step):
            values.add(v % 7 if idx == 4 else v)
    if not values and not specials:
        raise CronError("field matches nothing", idx, (base, base + len(text)), source)
    return values, specials, True  # anything but bare */? restricts the field


def parse(source) -> Expression:
    if not isinstance(source, str):
        raise CronError(f"expression must be str, got {type(source).__name__}")
    if len(source) > MAX_INPUT:
        raise CronError(f"expression too long (>{MAX_INPUT} chars)")
    text = source.strip()
    if not text:
        raise CronError("empty expression", None, (0, len(source)), source)
    if text.lower() in ALIASES:
        text = ALIASES[text.lower()]
    elif text.startswith("@"):
        raise CronError(f"unknown alias {text!r}", None, (0, len(text)), source)
    tokens = [(m.group(), m.start()) for m in re.finditer(r"\S+", text)]
    if len(tokens) != 5:
        raise CronError(f"expected 5 fields, got {len(tokens)}", None, (0, len(text)), source)
    parsed = [_parse_field(tok, i, start, source) for i, (tok, start) in enumerate(tokens)]
    return Expression(
        source=source,
        minutes=frozenset(parsed[0][0]), hours=frozenset(parsed[1][0]),
        dom=frozenset(parsed[2][0]) if parsed[2][2] or parsed[2][1] else frozenset(),
        dom_special=tuple(parsed[2][1]),
        months=frozenset(parsed[3][0]),
        dow=frozenset(parsed[4][0]) if parsed[4][2] or parsed[4][1] else frozenset(),
        dow_special=tuple(parsed[4][1]),
        dom_restricted=parsed[2][2], dow_restricted=parsed[4][2],
        field_texts=tuple(t for t, _ in tokens),
    )


# ---- occurrence engine ----------------------------------------------------

def _wall_to_instants(wall: datetime, tz, gap: str, fold: str):
    """Map a naive wall time to 0..2 aware instants per DST policies."""
    cands = []
    for f in (0, 1):
        aware = wall.replace(tzinfo=tz, fold=f)
        back = aware.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None)
        if back == wall and all(aware.astimezone(timezone.utc) != c.astimezone(timezone.utc) for c in cands):
            cands.append(aware)
    if len(cands) == 2:  # fold: wall occurs twice
        cands.sort(key=lambda a: a.astimezone(timezone.utc))
        if fold == "first":
            return cands[:1]
        if fold == "second":
            return cands[1:]
        if fold == "both":
            return cands
        raise CronError(f"unknown fold policy {fold!r}")
    if len(cands) == 1:
        return cands
    # gap: wall does not exist
    if gap == "skip":
        return []
    if gap != "shift-forward":
        raise CronError(f"unknown gap policy {gap!r}")
    # Binary-search the UTC transition instant between the two fold guesses;
    # that instant's local time is the first valid wall time after the gap.
    lo = wall.replace(tzinfo=tz, fold=1).astimezone(timezone.utc)
    hi = wall.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)
    if lo > hi:
        lo, hi = hi, lo
    # invariant: local(lo) < wall <= local(hi) in wall terms around transition
    for _ in range(60):
        if (hi - lo) <= timedelta(seconds=1):
            break
        mid = lo + (hi - lo) / 2
        if mid.astimezone(tz).replace(tzinfo=None) < wall:
            lo = mid
        else:
            hi = mid
    first_valid = hi.astimezone(tz).replace(second=0, microsecond=0)
    # hi is within 1s after transition; round to the transition minute start
    cand = first_valid
    if cand.astimezone(timezone.utc) > hi + timedelta(minutes=1):
        cand = (hi.astimezone(tz) - timedelta(minutes=1)).replace(second=0, microsecond=0)
    return [cand]


def _search(expr, t: datetime, direction: int, gap, fold):
    """Yield occurrences strictly after (direction=+1) / before (-1) t, in order."""
    if t.tzinfo is None:
        raise CronError("reference time must be timezone-aware")
    tz = t.tzinfo
    local = t.astimezone(tz)
    start_date = local.date() - timedelta(days=2 if direction > 0 else -2)
    times = sorted((h, m) for h in expr.hours for m in expr.minutes)
    if direction < 0:
        times = times[::-1]
    seen = set()
    for offset in range(BOUND_DAYS):
        d = start_date + timedelta(days=direction * offset)
        try:
            if not expr.day_match(d):
                continue
        except (ValueError, OverflowError):
            continue
        day_instants = []
        for h, m in times:
            wall = datetime(d.year, d.month, d.day, h, m)
            for inst in _wall_to_instants(wall, tz, gap, fold):
                key = inst.astimezone(timezone.utc)
                if key in seen:
                    continue
                seen.add(key)
                # NOTE: compare in UTC; same-tzinfo aware comparison ignores fold.
                if direction > 0 and inst.astimezone(timezone.utc) > t.astimezone(timezone.utc):
                    day_instants.append(inst)
                elif direction < 0 and inst.astimezone(timezone.utc) < t.astimezone(timezone.utc):
                    day_instants.append(inst)
        day_instants.sort(key=lambda a: a.astimezone(timezone.utc),
                          reverse=(direction < 0))
        # Only yield a day's instants once we are sure no earlier/later day
        # can produce an instant inside this day's range: starting 2 days
        # back/forward and yielding day by day is safe because wall dates
        # map to instants within +-1 day, and day order is monotonic in UTC
        # except for the +-1 day fringe handled by the 2-day head start:
        # we therefore buffer: collect all, then sort. Bound is 6 years but
        # callers stop at first yield, so instead yield when day is >2 days
        # past t's date (forward) / <2 days before (backward).
        yield from day_instants


def next_after(expr, t, gap="shift-forward", fold="first"):
    if isinstance(expr, str):
        expr = parse(expr)
    # Collect candidates from the first matching days and take the true min:
    # _search yields day-ordered; the first yielded batch may contain an
    # instant later than one from the next wall day only across a skipped
    # day (Apia), where instants still order by wall date. To be exact we
    # take min over first 3 days of yields.
    best, days_seen = None, 0
    last_date = None
    for inst in _search(expr, t, +1, gap, fold):
        if best is None or inst.astimezone(timezone.utc) < best.astimezone(timezone.utc):
            best = inst
        d = inst.astimezone(t.tzinfo).date()
        if last_date is None:
            last_date = d
        elif d != last_date:
            days_seen += 1
            last_date = d
            if days_seen >= 2:
                break
    return best


def prev_before(expr, t, gap="shift-forward", fold="first"):
    if isinstance(expr, str):
        expr = parse(expr)
    best, days_seen, last_date = None, 0, None
    for inst in _search(expr, t, -1, gap, fold):
        if best is None or inst.astimezone(timezone.utc) > best.astimezone(timezone.utc):
            best = inst
        d = inst.astimezone(t.tzinfo).date()
        if last_date is None:
            last_date = d
        elif d != last_date:
            days_seen += 1
            last_date = d
            if days_seen >= 2:
                break
    return best


def next_n(expr, t, n, gap="shift-forward", fold="first"):
    if isinstance(expr, str):
        expr = parse(expr)
    out, cursor = [], t
    while len(out) < n:
        nxt = next_after(expr, cursor, gap, fold)
        if nxt is None:
            break
        out.append(nxt)
        cursor = nxt
    return out


def intersect_next(a, b, t, gap="shift-forward", fold="first", max_steps=20000):
    """Next instant strictly after t where both expressions fire."""
    ea = parse(a) if isinstance(a, str) else a
    eb = parse(b) if isinstance(b, str) else b
    cursor = t
    for _ in range(max_steps):
        nxt = next_after(ea, cursor, gap, fold)
        if nxt is None:
            return None
        wall = nxt.astimezone(t.tzinfo).replace(tzinfo=None)
        if eb.matches_wall(wall):
            return nxt
        # jump cursor to just before eb's next occurrence if it is sooner
        other = next_after(eb, cursor, gap, fold)
        if other is None:
            return None
        cursor = max(nxt, other) - timedelta(microseconds=1) if other > nxt else nxt
        if cursor <= t and other > t:
            cursor = other - timedelta(microseconds=1)
    return None


# ---- explain / proof -------------------------------------------------------

def explain(expr) -> str:
    if isinstance(expr, str):
        expr = parse(expr)
    ft = expr.field_texts
    parts = [
        f"minute={ft[0]}", f"hour={ft[1]}",
        f"day-of-month={ft[2]}", f"month={ft[3]}", f"day-of-week={ft[4]}",
    ]
    if expr.dom_restricted and expr.dow_restricted:
        parts.append("DOM/DOW: OR (both restricted, Vixie semantics)")
    elif expr.dom_restricted:
        parts.append("DOM/DOW: day-of-month decides")
    elif expr.dow_restricted:
        parts.append("DOM/DOW: day-of-week decides")
    else:
        parts.append("DOM/DOW: every day")
    return "; ".join(parts)


def proof_trace(expr, when: datetime) -> dict:
    """Per-field verdict for an aware datetime: why it does/doesn't match."""
    if isinstance(expr, str):
        expr = parse(expr)
    wall = when.replace(tzinfo=None)
    return {
        "minute": wall.minute in expr.minutes,
        "hour": wall.hour in expr.hours,
        "month": wall.month in expr.months,
        "day-of-month": expr._dom_match(wall.date()),
        "day-of-week": expr._dow_match(wall.date()),
        "day": expr.day_match(wall.date()),
        "matches": expr.matches_wall(wall),
    }
