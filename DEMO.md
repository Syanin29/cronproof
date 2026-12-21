# CronProof demo (recorded terminal session, 21 Dec 2026)

```console
$ python3 -m cronproof next "30 2 * * *" --tz America/New_York --from 2026-03-07T12:00:00
2026-03-08T03:00:00-04:00
$ python3 -m cronproof next "0 0 29 2 *" --from 2096-03-01T00:00:00
2104-02-29T00:00:00+00:00
$ python3 -m cronproof intersect "0 9 * * MON-FRI" "0 9 1 * *" --count 3 --from 2026-01-02T00:00:00
2026-04-01T09:00:00+00:00
2026-05-01T09:00:00+00:00
2026-06-01T09:00:00+00:00
$ python3 -m cronproof explain "0 0 13 * FRI" --from 2026-01-13T00:00:00
minute: 0; hour: 0; day-of-month: 13; month: every month; day-of-week: Friday; day rule: OR (both day fields restricted, Vixie semantics)
at 2026-01-13T00:00:00+00:00: {'minute': True, 'hour': True, 'month': True, 'day-of-month': True, 'day-of-week': False, 'dom_restricted': True, 'dow_restricted': True, 'day': True, 'matches': True, 'occurrence': True}
$ python3 -m cronproof next "61 * * * *"; echo exit=$?
error: minute value 61 out of range 0-59 field 0 (minute) chars 0-2
exit=2
$ python3 -m unittest discover -s tests
...................................
----------------------------------------------------------------------
Ran 35 tests

OK
```
