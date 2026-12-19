"""CronProof CLI. Exit codes: 0 ok, 2 parse/usage error, 3 no occurrence."""
import argparse
import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .core import CronError, parse, next_after, prev_before, next_n, intersect_next, explain, proof_trace


def _when(text, tz):
    if text is None:
        return datetime.now(tz)
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


def main(argv=None):
    p = argparse.ArgumentParser(prog="cronproof", description="Precision cron engine")
    p.add_argument("command", choices=["next", "prev", "check", "explain", "intersect"])
    p.add_argument("expression")
    p.add_argument("expression2", nargs="?")
    p.add_argument("--tz", default="UTC")
    p.add_argument("--from", dest="from_", default=None, help="ISO reference time")
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--gap", choices=["shift-forward", "skip"], default="shift-forward")
    p.add_argument("--fold", choices=["first", "second", "both"], default="first")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    try:
        tz = ZoneInfo(args.tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        print(f"error: unknown time zone {args.tz!r}", file=sys.stderr)
        return 2
    try:
        expr = parse(args.expression)
        t = _when(args.from_, tz).astimezone(tz)
        if args.command == "check":
            result = {"expression": args.expression, "valid": True, "explain": explain(expr)}
            print(json.dumps(result) if args.json else f"valid: {explain(expr)}")
            return 0
        if args.command == "explain":
            trace = proof_trace(expr, t)
            result = {"expression": args.expression, "explain": explain(expr),
                      "at": t.isoformat(), "proof": trace}
            print(json.dumps(result) if args.json else
                  f"{explain(expr)}\nat {t.isoformat()}: {trace}")
            return 0
        if args.command == "intersect":
            if not args.expression2:
                print("error: intersect needs two expressions", file=sys.stderr)
                return 2
            hits = [intersect_next(expr, parse(args.expression2), t, args.gap, args.fold)]
        elif args.command == "next":
            hits = next_n(expr, t, max(1, args.count), args.gap, args.fold)
        else:
            hits, cursor = [], t
            for _ in range(max(1, args.count)):
                hit = prev_before(expr, cursor, args.gap, args.fold)
                if hit is None:
                    break
                hits.append(hit)
                cursor = hit
        hits = [h for h in hits if h is not None]
        if not hits:
            print(json.dumps({"occurrences": []}) if args.json else "no occurrence within search bound")
            return 3
        if args.json:
            print(json.dumps({"occurrences": [h.isoformat() for h in hits]}))
        else:
            for h in hits:
                print(h.isoformat())
        return 0
    except CronError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
