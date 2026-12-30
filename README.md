# RackReady

**A supplier's delay email becomes an approved plan change, a Jira ticket and a ranked list of fixes.**

A GPU cluster goes live only when its parts, building and power are all ready. One late box of optics can leave hundreds of GPUs idle. RackReady shows what is holding up each cluster, what the delay costs and which fix saves the most.

![Demo: a supplier email makes three Dallas pods late, and two swaps with Phoenix bring every pod back on time](docs/demo.gif)

In the demo, an optics delay takes the cost of late pods from $293,760 to $691,200. Phoenix has parts it can't use until its power is on, so two swaps costing $20,000 bring every pod back on time.

This is a portfolio project. All companies, prices, dates, quantities and emails in it are made up.

## How it works

<img src="docs/workflow.png" width="620" alt="Workflow: Claude finds the order and the change in a supplier email, Python checks it and works out the date, a planner approves it in Slack, and SQLite saves it. A Jira ticket, a Slack message and the dashboard follow.">

Claude reads, code calculates and a person decides. That split is the main design choice:

- **Claude never works out a date or a cost.** It reports "3 weeks, counted from the promised date" with the supplier's exact words. Code does the arithmetic, so the same email reading always gives the same date.
- **Nothing changes without approval.** An email that is unclear goes to a person. One from an unknown sender is blocked.
- **The approval is saved before Slack or Jira are told.** If either is down, no decision is lost, and a double click still makes one ticket.

## Results

| What I measured | Result |
|---|---|
| Clear date changes Claude read correctly | 21 of 23 (91%). My target was 95%, so this one missed. |
| Unclear emails sent to a person | 12 of 12 |
| Wrong dates marked ready to approve | 0 of 40 emails |
| The same test with simple rules instead of Claude | 14 of 23 clear changes read, and 6 wrong dates marked ready |
| Cost to read all 40 test emails | $0.44 |

This was the first full run, on 40 emails written for this project. Real supplier emails will be messier. [How the test works](docs/06-reading-emails.md)

## Try it

You need Python 3.12 or later. No accounts are needed for this part.

```bash
git clone https://github.com/hasimdev/rackready.git
cd rackready
pip install -r requirements.txt
python -m app.demo --no-slack
```

Click **Try the demo delay**, then add the suggested fixes and watch the cost fall. On the **Supplier emails** page, pick a test email or paste your own.

To read emails with Claude, copy `.env.example` to `.env` and add an Anthropic API key. To approve changes in Slack and create Jira tickets, follow the [setup steps](docs/07-approvals.md), then run `python -m app.demo`.

Run the tests with `python -m pytest`.

## Product documents

| Document | What it covers |
|---|---|
| [Market research](docs/01-market-research.md) | What holds up launches, with each source marked by how well it was checked |
| [PRD](docs/02-prd.md) | Problem, users, scope and what was left out |
| [Data model](docs/03-data-model.md) | Tables and the rules that keep bad data out |
| [Go-live dates](docs/04-date-engine.md) | How the blocking part and the next one are found |
| [Choosing fixes](docs/05-choosing-fixes.md) | Swaps, faster delivery and how they are ranked |
| [Reading emails](docs/06-reading-emails.md) | Checks, test emails and scores |
| [Approvals](docs/07-approvals.md) | Slack and Jira, and what happens when they fail |
| [System design](docs/08-system-design.md) | How it fits together, and what would change for 100 customers |
| [Decision records](docs/09-decisions.md) | Eight design choices, what each one costs and what would change my mind |

## What I don't know yet

- **Nobody in this job has used it.** The PRD is based on published sources. User feedback comes next.
- **Whether sites would swap parts.** I found it in general supply chains, but no public example for GPU clusters.
- **How it does with real emails.** Attachments, long threads and other languages are untested.

It runs on one computer for one team. There is no inbox connection, so emails are pasted in.

## Related projects

| Project | Question it answers |
|---|---|
| [gpu-npi-risk-planner](https://github.com/hasimdev/gpu-npi-risk-planner) | Will a new GPU board launch on time? |
| [ai-infra-supply-twin](https://github.com/hasimdev/ai-infra-supply-twin) | Where could the wider supply chain break, and what would it cost? |
| RackReady | Which part is holding up this cluster, and what should we do about it? |
| [gpu-cluster-bringup-program](https://github.com/hasimdev/gpu-cluster-bringup-program) | How does a delivered cluster get to running jobs? |

Built with Claude Code.
