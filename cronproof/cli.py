"""CronProof CLI. Exit codes: 0 ok, 2 parse/usage error, 3 no occurrence."""
import argparse
import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .core import (CronError, parse, prev_before, next_n,
                   intersect_n, explain, proof_trace)

MAX_COUNT = 1000


def _when(text, tz):
    if text is None:
        return datetime.now(tz)
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


def _fail(args, message):
    print(json.dumps({"error": message}) if args.json else f"error: {message}",
          file=sys.stderr)
    return 2


def main(argv=None):
    p = argparse.ArgumentParser(prog="cronproof", description="Precision cron engine")
    p.add_argument("command", choices=["next", "prev", "check", "explain", "intersect"])
    p.add_argument("expression")
    p.add_argument("expression2", nargs="?")
    p.add_argument("--tz", default="UTC")
    p.add_argument("--from", dest="from_", default=None, help="ISO reference time")
    p.add_argument("--count", type=int, default=1,
                   help=f"occurrences to list, 1-{MAX_COUNT} (next/prev/intersect)")
    p.add_argument("--gap", choices=["shift-forward", "skip"], default="shift-forward")
    p.add_argument("--fold", choices=["first", "second", "both"], default="first")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    # Usage errors are exit 2, never silently ignored or clamped.
    if args.command == "intersect" and not args.expression2:
        return _fail(args, "intersect needs two expressions")
    if args.command != "intersect" and args.expression2:
        return _fail(args, f"{args.command} takes one expression, not two")
    if not 1 <= args.count <= MAX_COUNT:
        return _fail(args, f"--count must be 1-{MAX_COUNT}")
    if args.command in ("check", "explain") and args.count != 1:
        return _fail(args, f"--count does not apply to {args.command}")
    try:
        tz = ZoneInfo(args.tz)
    except (ZoneInfoNotFoundError, ValueError):
        return _fail(args, f"unknown time zone {args.tz!r}")
    try:
        expr = parse(args.expression)
        t = _when(args.from_, tz).astimezone(tz)
        if args.command == "check":
            result = {"expression": args.expression, "valid": True, "explain": explain(expr)}
            print(json.dumps(result) if args.json else f"valid: {explain(expr)}")
            return 0
        if args.command == "explain":
            trace = proof_trace(expr, t, args.gap, args.fold)
            result = {"expression": args.expression, "explain": explain(expr),
                      "at": t.isoformat(), "proof": trace}
            print(json.dumps(result) if args.json else
                  f"{explain(expr)}\nat {t.isoformat()}: {trace}")
            return 0
        if args.command == "intersect":
            hits = intersect_n(expr, parse(args.expression2), t, args.count,
                               args.gap, args.fold)
        elif args.command == "next":
            hits = next_n(expr, t, args.count, args.gap, args.fold)
        else:
            hits, cursor = [], t
            for _ in range(args.count):
                hit = prev_before(expr, cursor, args.gap, args.fold)
                if hit is None:
                    break
                hits.append(hit)
                cursor = hit
        if not hits:
            print(json.dumps({"occurrences": []}) if args.json
                  else "no occurrence within search bound")
            return 3
        if args.json:
            print(json.dumps({"occurrences": [h.isoformat() for h in hits]}))
        else:
            for h in hits:
                print(h.isoformat())
        return 0
    except CronError as e:
        return _fail(args, str(e))
    except ValueError as e:
        return _fail(args, str(e))


if __name__ == "__main__":
    raise SystemExit(main())
