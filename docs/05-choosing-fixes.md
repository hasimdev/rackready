# How fixes are chosen

The code is in [fixes.py](../app/fixes.py). Every fix is tried on a copy of the plan and the dates are worked out again, so its effect is measured.

## Two kinds of fix

| Fix | What happens |
|---|---|
| Swap | Another site ships parts from stock now. The late order is redirected to that site to pay it back. |
| Expedite | The supplier delivers the late order sooner for a fee. |

## Why one site is picked over another

1. The site must have stock that isn't reserved.
2. The late site must have enough on order to pay it back.
3. The giving site must not become late, or later than it already was.
4. RackReady tries covering one late pod, then two, and so on, and keeps the amount that saves the most after cost.
5. The site whose swap saves the most comes first. On a tie, it's the site with the most days left before it needs the parts.

Sites that fail are listed with the reason.

## Worked example: Dallas optics are three weeks late

Dallas pods 2, 3 and 4 are late by 17, 3 and 3 days. A late pod-day costs 288 GPUs x 24 hours x $2.50 = $17,280.

| Option | Result |
|---|---|
| Swap with Phoenix | Phoenix has 1,536 optics but no power until 12 March. Saves 23 x $17,280 = $397,440, less $6,000 to move them: **$391,440**. Phoenix gets its optics back on 29 January and still has 44 days to spare. |
| Swap with Columbus | Ruled out. Its 512 optics are reserved for a customer contract. |
| Expedite PO-4417 | Arrives 6 days sooner. Saves 12 x $17,280 = $207,360, less $52,000: **$155,360** |

Expediting gains 6 days for pod 2 but only 3 each for pods 3 and 4, because they were only 3 days late. Days saved past the target date aren't counted.

## Why rank by net value

Cost per day is easy to understand, so it's shown on each fix. Ranking by it would put a $1,000 fix that saves 1 day above a $20,000 fix that saves 17 days, which is the wrong order when a pod-day costs $17,280.

## How it is tested

- The four demo fixes match amounts worked out by hand.
- On 80 randomly changed plans, no swap makes the giving site late, uses reserved stock or overstates its saving.
- The number of parts is the same before and after a swap.
- An automated click-through runs the demo on the dashboard, from $691,200 of delay to $0.

## Known limits

- Fixes are added one at a time. The best first fix isn't always part of the best pair. Comparing every combination is planned for version 2.
- A swap uses one giving site. Parts aren't collected from two sites in one swap.
- Parts are treated as identical. Version, warranty, tax and ownership differences are ignored.
- Parts in transit are assumed to arrive on time.
