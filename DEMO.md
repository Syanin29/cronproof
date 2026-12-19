# CronProof demo (recorded terminal session, 19 Dec 2026)

```console
$ python3 -m cronproof next "30 2 * * *" --tz America/New_York --from 2026-03-07T12:00:00
2026-03-08T03:00:00-04:00
$ python3 -m cronproof next "0 0 29 2 *" --from 2096-03-01T00:00:00
2104-02-29T00:00:00+00:00
$ python3 -m cronproof intersect "0 9 * * MON-FRI" "0 9 1 * *" --from 2026-01-02T00:00:00
2026-04-01T09:00:00+00:00
$ python3 -m cronproof next "61 * * * *"; echo exit=$?
error: minute value 61 out of range 0-59 field 0 (minute) chars 0-2
exit=2
$ python3 -m unittest discover -s tests
....................
----------------------------------------------------------------------
Ran 20 tests in ~11s

OK
```
