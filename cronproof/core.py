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

import bisect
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
#
# Field-jumping search: the candidate wall time jumps month -> day ->
# hour -> minute to the next value each field allows, instead of stepping
# minute by minute (dense "* * * * *" next_n(50) took ~4.8 s with the old
# day-stepping engine; field-jumping makes it milliseconds). Day matching
# (L/W/#, DOM/DOW OR) is evaluated per candidate date, at most 31 dates
# per allowed month.
#
# Wall candidates are generated in wall-time order and mapped to instants
# through the DST gap/fold policies. The earliest-instant mapping is
# monotone non-decreasing in wall time (likewise latest-instant), so away
# from a UTC-offset transition the first candidate mapping past t is the
# answer. Within 48 h of a transition (fold/gap/skipped day) a wall time
# before t can still map to an instant after t (second fold occurrence,
# gap shift-forward), so the search starts 2 days back and keeps scanning
# until candidate walls are 2 days past the best instant found; offsets
# span at most -12..+14 h, so no later wall can then map earlier.


def _validate_policies(gap, fold):
    if gap not in ("shift-forward", "skip"):
        raise CronError(f"unknown gap policy {gap!r}")
    if fold not in ("first", "second", "both"):
        raise CronError(f"unknown fold policy {fold!r}")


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
        return cands  # both (validated by caller)
    if len(cands) == 1:
        return cands
    # gap: wall does not exist
    if gap == "skip":
        return []
    # Binary-search the UTC transition instant between the two fold guesses;
    # that instant's local time is the first valid wall time after the gap.
    lo = wall.replace(tzinfo=tz, fold=1).astimezone(timezone.utc)
    hi = wall.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)
    if lo > hi:
        lo, hi = hi, lo
    for _ in range(60):
        if (hi - lo) <= timedelta(seconds=1):
            break
        mid = lo + (hi - lo) / 2
        if mid.astimezone(tz).replace(tzinfo=None) < wall:
            lo = mid
        else:
            hi = mid
    first_valid = hi.astimezone(tz).replace(second=0, microsecond=0)
    cand = first_valid
    if cand.astimezone(timezone.utc) > hi + timedelta(minutes=1):
        cand = (hi.astimezone(tz) - timedelta(minutes=1)).replace(second=0, microsecond=0)
    return [cand]


def _jump_month(cur, months, direction):
    if direction > 0:
        later = [m for m in months if m > cur.month]
        if later:
            return cur.replace(month=later[0], day=1, hour=0, minute=0)
        return cur.replace(year=cur.year + 1, month=months[0], day=1, hour=0, minute=0)
    earlier = [m for m in months if m < cur.month]
    if earlier:
        m = earlier[-1]
        return cur.replace(month=m, day=calendar.monthrange(cur.year, m)[1],
                           hour=23, minute=59)
    m = months[-1]
    return cur.replace(year=cur.year - 1, month=m,
                       day=calendar.monthrange(cur.year - 1, m)[1],
                       hour=23, minute=59)


def _wall_candidates(expr, start, direction, limit):
    """Yield matching naive wall times in order, jumping field by field."""
    months, hours, minutes = sorted(expr.months), sorted(expr.hours), sorted(expr.minutes)
    cur = start
    while (cur <= limit) if direction > 0 else (cur >= limit):
        try:
            if cur.month not in expr.months:
                cur = _jump_month(cur, months, direction)
                continue
            if not expr.day_match(cur.date()):
                cur = ((cur + timedelta(days=1)).replace(hour=0, minute=0)
                       if direction > 0 else
                       (cur - timedelta(days=1)).replace(hour=23, minute=59))
                continue
            if cur.hour not in expr.hours:
                if direction > 0:
                    i = bisect.bisect_right(hours, cur.hour)
                    cur = (cur.replace(hour=hours[i], minute=0) if i < len(hours)
                           else (cur + timedelta(days=1)).replace(hour=0, minute=0))
                else:
                    i = bisect.bisect_left(hours, cur.hour) - 1
                    cur = (cur.replace(hour=hours[i], minute=59) if i >= 0
                           else (cur - timedelta(days=1)).replace(hour=23, minute=59))
                continue
            if cur.minute not in expr.minutes:
                if direction > 0:
                    i = bisect.bisect_right(minutes, cur.minute)
                    cur = (cur.replace(minute=minutes[i]) if i < len(minutes)
                           else (cur + timedelta(hours=1)).replace(minute=0))
                else:
                    i = bisect.bisect_left(minutes, cur.minute) - 1
                    cur = (cur.replace(minute=minutes[i]) if i >= 0
                           else (cur - timedelta(hours=1)).replace(minute=59))
                continue
        except (OverflowError, ValueError):
            return  # ran off the representable calendar (year 1 / 9999)
        yield cur
        try:
            cur += timedelta(minutes=direction)
        except OverflowError:
            return


def _near_transition(tz, t_utc):
    """True if the UTC offset changes within +-48 h of t (DST/skipped day)."""
    offsets = set()
    for h in range(-48, 49, 6):
        try:
            offsets.add((t_utc + timedelta(hours=h)).astimezone(tz).utcoffset())
        except OverflowError:
            pass  # year 1 / 9999 edge: unrepresentable probes don't count
    return len(offsets) > 1


def _search(expr, t, direction, gap, fold):
    _validate_policies(gap, fold)
    if t.tzinfo is None:
        raise CronError("reference time must be timezone-aware")
    tz = t.tzinfo
    t_utc = t.astimezone(timezone.utc)
    wall = t.astimezone(tz).replace(tzinfo=None, second=0, microsecond=0)
    near = _near_transition(tz, t_utc)
    # Clamp to the representable calendar instead of overflowing near
    # year 1 / 9999 (a disjoint intersect can walk the cursor that far).
    lo_wall, hi_wall = datetime(1, 1, 1), datetime(9999, 12, 31, 23, 59)
    try:
        start = wall + timedelta(days=-2 * direction) if near else wall
    except OverflowError:
        start = wall
    try:
        limit = start + timedelta(days=direction * BOUND_DAYS)
    except OverflowError:
        limit = hi_wall if direction > 0 else lo_wall
    start = min(max(start, lo_wall), hi_wall)
    limit = min(max(limit, lo_wall), hi_wall)
    best, best_utc, seen = None, None, set()
    for cand in _wall_candidates(expr, start, direction, limit):
        if best is not None and near:
            best_wall = best.astimezone(tz).replace(tzinfo=None)
            if direction > 0 and cand > best_wall + timedelta(days=2):
                break
            if direction < 0 and cand < best_wall - timedelta(days=2):
                break
        for inst in _wall_to_instants(cand, tz, gap, fold):
            # Compare in UTC; same-tzinfo aware comparison ignores fold.
            inst_utc = inst.astimezone(timezone.utc)
            if inst_utc in seen:
                continue
            seen.add(inst_utc)
            if direction > 0 and inst_utc > t_utc and (best_utc is None or inst_utc < best_utc):
                best, best_utc = inst, inst_utc
            elif direction < 0 and inst_utc < t_utc and (best_utc is None or inst_utc > best_utc):
                best, best_utc = inst, inst_utc
        if best is not None and not near:
            return best  # monotone wall->instant mapping: first hit wins
    return best


def next_after(expr, t, gap="shift-forward", fold="first"):
    if isinstance(expr, str):
        expr = parse(expr)
    return _search(expr, t, +1, gap, fold)


def prev_before(expr, t, gap="shift-forward", fold="first"):
    if isinstance(expr, str):
        expr = parse(expr)
    return _search(expr, t, -1, gap, fold)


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


def _is_occurrence(expr, instant, gap, fold):
    """True if instant is an occurrence of expr under the DST policies.

    A wall-time match is enough except for a gap shift-forward landing
    (e.g. 02:30 -> 03:00), whose wall time does not match the expression;
    that case is settled by asking the engine itself.
    """
    wall = instant.replace(tzinfo=None)
    if expr.matches_wall(wall):
        return True
    if gap != "shift-forward":
        return False
    try:
        # Subtract in UTC: aware arithmetic is wall-based, so 03:00 EDT
        # minus one minute would land at 02:59 EST (07:59Z), not 06:59Z.
        before = (instant.astimezone(timezone.utc)
                  - timedelta(minutes=1)).astimezone(instant.tzinfo)
        probe = next_after(expr, before, gap, fold)
    except OverflowError:
        return False
    return (probe is not None
            and probe.astimezone(timezone.utc) == instant.astimezone(timezone.utc))


def intersect_next(a, b, t, gap="shift-forward", fold="first", max_steps=20000):
    """Next instant strictly after t where both expressions fire.

    Returns None when either side has no occurrence in its search bound,
    when the candidate passes the 40-year horizon (covers the 28-year
    leap-day/weekday cycle), or when max_steps candidate jumps are
    exhausted (disjoint schedules); None therefore means "none found
    within the bound", not a proof that the schedules can never coincide.
    """
    ea = parse(a) if isinstance(a, str) else a
    eb = parse(b) if isinstance(b, str) else b
    try:
        horizon = t.astimezone(timezone.utc) + timedelta(days=366 * 40)
    except OverflowError:
        horizon = None
    cursor = t
    for _ in range(max_steps):
        nxt = next_after(ea, cursor, gap, fold)
        if nxt is None:
            return None
        if horizon is not None and nxt.astimezone(timezone.utc) > horizon:
            return None
        if _is_occurrence(eb, nxt, gap, fold):
            return nxt
        other = next_after(eb, cursor, gap, fold)
        if other is None:
            return None
        # Any common instant is >= max(nxt, other) in UTC (compare in UTC:
        # same-tzinfo comparison ignores fold). Jump there, never backwards.
        if other.astimezone(timezone.utc) > nxt.astimezone(timezone.utc):
            jumped = (other.astimezone(timezone.utc)
                      - timedelta(microseconds=1)).astimezone(other.tzinfo)
            cursor = jumped if jumped.astimezone(timezone.utc) > cursor.astimezone(timezone.utc) else nxt
        else:
            cursor = nxt
    return None


def intersect_n(a, b, t, n, gap="shift-forward", fold="first"):
    """Up to n successive intersection instants strictly after t."""
    if n < 0:
        raise CronError("count must be >= 0")
    out, cursor = [], t
    while len(out) < n:
        hit = intersect_next(a, b, cursor, gap, fold)
        if hit is None:
            break
        out.append(hit)
        cursor = hit
    return out


# ---- explain / proof -------------------------------------------------------

_MONTH_NAMES = ["January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November", "December"]
_DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday",
              "Friday", "Saturday"]
_ORDINALS = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th"}


def _describe_values(values, lo, hi, every, names=None):
    if len(values) == hi - lo + 1:
        return every
    items = [names[v] if names else str(v) for v in sorted(values)]
    return ", ".join(items)


def explain(expr) -> str:
    """Human-readable reading of an expression, field by field."""
    if isinstance(expr, str):
        expr = parse(expr)
    dom_parts = []
    if expr.dom:
        dom_parts.append(_describe_values(expr.dom, 1, 31, "every day-of-month"))
    for sp in expr.dom_special:
        dom_parts.append({
            "L": "last day of the month",
            "LW": "last weekday of the month",
        }.get(sp[0]) or (f"{sp[1]} day(s) before the last day of the month"
                         if sp[0] == "L-"
                         else f"nearest weekday to day {sp[1]}"))
    dow_parts = []
    if expr.dow:
        dow_parts.append(_describe_values(expr.dow, 0, 6, "every day-of-week",
                                          _DAY_NAMES))
    for sp in expr.dow_special:
        dow_parts.append(f"last {_DAY_NAMES[sp[1]]}" if sp[0] == "xL"
                         else f"{_ORDINALS[sp[2]]} {_DAY_NAMES[sp[1]]}")
    parts = [
        "minute: " + _describe_values(expr.minutes, 0, 59, "every minute"),
        "hour: " + _describe_values(expr.hours, 0, 23, "every hour"),
        "day-of-month: " + (", ".join(dom_parts) if dom_parts else "any"),
        "month: " + _describe_values(expr.months, 1, 12, "every month",
                                     {i + 1: n for i, n in enumerate(_MONTH_NAMES)}),
        "day-of-week: " + (", ".join(dow_parts) if dow_parts else "any"),
    ]
    if expr.dom_restricted and expr.dow_restricted:
        parts.append("day rule: OR (both day fields restricted, Vixie semantics)")
    elif expr.dom_restricted:
        parts.append("day rule: day-of-month decides")
    elif expr.dow_restricted:
        parts.append("day rule: day-of-week decides")
    else:
        parts.append("day rule: every day")
    return "; ".join(parts)


def proof_trace(expr, when: datetime, gap="shift-forward", fold="first") -> dict:
    """Per-field verdict for an aware datetime: why it does/doesn't match.

    An unrestricted day field reports True (it imposes no restriction).
    "matches" is the wall-time verdict; "occurrence" additionally counts
    a DST gap shift-forward landing (02:30 firing at 03:00), which does
    not wall-match but is an occurrence under the default policy.
    """
    if isinstance(expr, str):
        expr = parse(expr)
    _validate_policies(gap, fold)
    wall = when.replace(tzinfo=None)
    return {
        "minute": wall.minute in expr.minutes,
        "hour": wall.hour in expr.hours,
        "month": wall.month in expr.months,
        "day-of-month": (expr._dom_match(wall.date())
                         if expr.dom_restricted else True),
        "day-of-week": (expr._dow_match(wall.date())
                        if expr.dow_restricted else True),
        "dom_restricted": expr.dom_restricted,
        "dow_restricted": expr.dow_restricted,
        "day": expr.day_match(wall.date()),
        "matches": expr.matches_wall(wall),
        "occurrence": _is_occurrence(expr, when, gap, fold),
    }
