# How go-live dates are worked out

The code is in [engine.py](../app/engine.py). It is ordinary arithmetic, with no AI.

## The rule

1. For each thing a pod needs, find the day it is ready.
   - Parts in stock are ready today. Other parts are ready on the day enough have arrived for this pod and every pod before it.
   - A building handover or power-on is ready on its due date, or today if it is marked done.
2. The pod can start on the latest of those days. Whatever sets that day is the blocker.
3. Add the install steps: 6 days to rack, 4 to cable, 7 for burn-in. The last day is the go-live date.

The next blocker is whatever has the second latest day. The gap between the two is how many days you gain by fixing the first one.

## Worked example: Dallas pod 3

Today is 14 December. Dallas needs enough for pods 1, 2 and 3 before pod 3 is covered.

| Need | Units for pods 1-3 | In stock | On order | Ready |
|---|---|---|---|---|
| GPU racks | 12 | 8 | 8 on 15 Jan | 15 Jan |
| Leaf switches | 24 | 16 | 16 on 13 Jan | 13 Jan |
| Optics | 1,536 | 512 | 1,536 on 8 Jan | 8 Jan |
| Cooling units | 3 | 2 | 2 on 20 Jan | 20 Jan |
| Spine switches, busway boxes, fiber | 4, 24, 288 | 4, 32, 384 | | Today |
| Building handover | | | | 8 Jan |
| Power on | | | | **22 Jan** |

- Power is latest, so it is the blocker and the pod can start on 22 January.
- 22 January + 6 + 4 + 7 days = 8 February. The target is 12 February, so it is on time.
- Cooling is next, on 20 January. Getting power earlier would gain only 2 days.

Now the optics slip 21 days, to 29 January. They become the blocker. The pod goes live on 15 February, 3 days late. Fixing the optics gains 7 days, because power takes over again on 22 January.

## All nine pods

| Pod | Waiting for | Can start | Live | Target | Late | Gain if fixed |
|---|---|---|---|---|---|---|
| Dallas 1 | Power | 18 Dec | 4 Jan | 29 Jan | 0 | 4 |
| Dallas 2 | Optics | 8 Jan | 25 Jan | 29 Jan | 0 | 21 |
| Dallas 3 | Power | 22 Jan | 8 Feb | 12 Feb | 0 | 2 |
| Dallas 4 | Power | 22 Jan | 8 Feb | 12 Feb | 0 | 2 |
| Phoenix 1 | Power | 12 Mar | 29 Mar | 31 Mar | 0 | 28 |
| Phoenix 2 | Power | 9 Apr | 26 Apr | 28 Apr | 0 | 35 |
| Phoenix 3 | Power | 9 Apr | 26 Apr | 28 Apr | 0 | 35 |
| Columbus 1 | Cooling unit | 5 Feb | 22 Feb | 5 Feb | 17 | 21 |
| Columbus 2 | Cooling unit | 5 Feb | 22 Feb | 26 Feb | 0 | 7 |

## Special cases

| Case | What happens |
|---|---|
| Two things share the latest date | Both are named. The gain assumes both are fixed. |
| Not enough on order | The pod has no date, and the report says how many more are needed |
| A pod has no date | Its delay cost is unknown. It is listed as not counted instead of adding $0. |
| A due date has passed and the item isn't here | It is marked overdue and counted as arriving today, which is hopeful. Someone needs to get a new date. |

## How it is tested

- All nine pods are checked against the table above.
- A second program gets the answer another way, by walking the calendar one day at a time. The two agree on the sample data and on 100 randomly changed plans, many with shortages.
- For the late optics, the predicted gain is compared with what happens when the optics are fixed.

## Known limits

- Every part must be on site before racking starts, so a delay caused by optics can look up to 6 days longer than it would be.
- Crews, weekends and holidays are ignored, and any number of pods can be installed at once.
- Pod 1 always gets parts first, even when pod 2 could use them sooner.
