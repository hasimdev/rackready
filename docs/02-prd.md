# RackReady PRD

| | |
|---|---|
| Owner | Abu Ansari |
| Status | Draft 1, 13 December 2026 |
| Evidence | Published sources only. No user conversations yet. |

## Why I'm building this

Infrastructure TPMs and data center bring-up leads have trouble answering a basic question: when will this GPU cluster go live? I've seen the same problem in software releases that involved several teams. Schedule changes sat in email and Slack while Jira fell out of date, and people had to chase updates by hand.

In a data center, that lag costs more. One late shipment of optics or power shelves can hold up a cluster for weeks while expensive GPUs sit idle. Teams need a faster way to turn a supplier's delay email into a reviewed schedule change, see which part is holding up the launch, and work out which fix moves the date.

## Problem

A GPU cluster goes live only when its parts, building and power are all ready. One late item holds up everything else. CoreWeave cut its 2025 revenue guidance by up to $200 million after a single developer delivered a powered building late ([research](01-market-research.md)).

Three questions are hard to answer from a spreadsheet:

1. Which item is holding up this cluster today?
2. If we fix it, how many days do we gain before something else becomes the problem?
3. Is there a cheaper fix, such as parts sitting at a site that can't use them yet?

## Users

| User | What they need |
|---|---|
| Infrastructure TPM (main user) | One date per cluster they can defend, and the reason behind it |
| Supply chain planner | Supplier changes recorded without retyping, and a ranked list of fixes |
| Infrastructure lead | What a delay costs, and what decision is needed |

## What success looks like

The product measure is the share of pods that go live by their target date. Version 1 uses made-up data, so it can't prove that. It can prove these:

| Measure | Target for version 1 |
|---|---|
| Order number and date both correct, on clear test emails | 95% |
| Unclear test emails sent to a person | 100% |
| Wrong dates marked ready to approve | 0 |
| Go-live dates that match a hand calculation | 100% |
| Time from email to Slack card | Under 1 minute |

## Requirements

### Must have

**R1. Go-live date.** As a TPM, I can see when each pod goes live and what is holding it up.
- The date is the latest of all parts, building handover and power, plus 17 days to install.
- The TPM sees a separate date for racking, cabling and burn-in.
- Parts at a site go to pod 1 first, then pod 2, and so on.
- If not enough parts are on order, the pod shows "no date" and names the part. Its delay cost is reported as unknown.
- An order or milestone whose date has passed is marked overdue, and the plan assumes it arrives today.

**R2. Next blocker.** As a TPM, I can see how many days fixing the blocker gains before the next one takes over.

**R3. Supplier email.** As a planner, I can turn a supplier's email into proposed date changes.
- One email can change several orders. Each change is checked and approved separately.
- A supplier can delay part of an order. The rest keeps its date.
- Each change shows the exact sentence it came from.
- "Two weeks late" counts from the promised date or the email date, whichever the supplier means. If that is unclear, the planner picks from both dates.
- An email from the wrong domain can't be approved.
- A repeated email creates nothing new.

**R4. Approval.** As a planner, I can approve or reject a change in Slack after seeing its effect on go-live dates.
- No date changes without approval, and each decision records who made it and when.
- If an approved change makes a cluster late, or later than it was, the TPM gets a Slack message with the old and new dates.
- Clicking Approve twice has the same result as clicking once.

**R5. Swaps.** As a planner, I can see when another site could give us parts now and be paid back from our late order.
- A swap includes the days the parts spend in transit.
- A swap never makes the giving site late. If the full amount would, a smaller swap is tried.
- Stock marked as reserved is never offered.
- Each site that can't help is listed with the reason.

**R6. Ranked fixes.** As an infrastructure lead, I can compare fixes by the delay cost they save, less what they cost.
- A fix is a swap or a faster delivery of the late order.
- A fix that costs more than it saves isn't shown.
- I can add fixes to a plan one at a time, and the list updates after each one.

### Should have

**R7. Jira ticket.** An approved change creates one ticket under the cluster's epic. If Jira is down, the approval is kept and the ticket is tried again.

**R8. Delay cost.** The value of a GPU hour is shown and can be changed.

### Not in version 1

Supplier track records, an MCP server, second-source parts, choosing the best set of fixes for a budget, spreadsheet import through the app, logins, and ERP connections.

### Never

- Placing or changing an order with a supplier.
- Letting AI calculate a date or a cost.

## Walkthrough

All figures are from the sample data, at $2.50 per GPU hour.

1. Dallas is on plan. Columbus is 17 days late because of a cooling unit.
2. Lumenar emails that PO-4417, 1,536 optics for Dallas, will be three weeks late.
3. RackReady shows that Dallas pod 2 slips 17 days and pods 3 and 4 slip 3 days. Together with Columbus, that is 40 late pod-days. At 288 GPUs per pod, 24 hours a day and $2.50 an hour, the delay costs $691,200.
4. The planner approves the change, and a Jira ticket is created.
5. Phoenix has optics and cooling units it can't use until its power is on in March. Swapping 1,536 optics costs $6,000 and takes 4 days. Swapping one cooling unit costs $14,000 and takes 5 days. Together, for $20,000, they bring every pod back to its target date.

## What we haven't proved

Listed with the riskiest first.

| Assumption | If it's wrong | How we'll test it |
|---|---|---|
| Teams are allowed to swap parts between sites, and would | The main feature has little use | First question in demo feedback |
| Date changes arrive late or get lost between email and the tracker | Email reading matters less, and spreadsheet import matters more | Demo feedback |
| Planners would trust a ranked list | They need to see the working, or build their own plan | Ask them to pick a fix before seeing ours |
| No internal tool already does this | The opening is smaller companies only | Demo feedback |

## Risks

| Risk | Response |
|---|---|
| Claude reads an email wrongly | Checks in code, then a person approves |
| Someone sends a fake supplier email | Sender domain check. A real product also needs email authentication (SPF, DKIM and DMARC). |
| Rental price overstates the cost of delay | Show the rate and let the user change it |
| Supplier emails contain confidential terms | Version 1 uses made-up emails only |

## Simplifications

- Each pod is 288 GPUs: 4 racks of 72. All pods in a cluster are the same.
- Every pod takes 17 days to install: 6 to rack, 4 to cable and 7 for burn-in. Crew limits and weekends are ignored.
- Racking starts only when every part is on site. In practice optics could arrive as late as the start of cabling, so a delay caused by optics can look up to 6 days longer than it would be. Version 2 will tie each part to the step that needs it.
- A late building handover doesn't push back the power date by itself.
- Moving a part between sites has a fixed cost and takes a fixed 3 to 6 days, depending on the part. Quantity and distance are ignored.

## Decisions

Made on 13 December 2026.

| Decision | Reason | What we give up |
|---|---|---|
| The infrastructure TPM is the main user | They own the go-live date and have to explain it | Planner features, such as bulk updates, come later |
| A late building doesn't push back the power date by itself | One less rule to explain, and the two dates come from different suppliers | If the building slips and nobody updates the power date, the go-live date can look too early |
| The planner approves changes, and the TPM is told when a cluster becomes late | Updates don't wait on one person | A wrong approval could stand until the TPM sees the message |
