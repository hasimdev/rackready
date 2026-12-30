# System design

Two designs are described here: version 1, which is built and runs on one computer, and what would change for 100 customers, which is only a plan.

## The problem

A supplier's delay has to become an approved schedule change quickly, without a wrong date getting into the plan. The TPM then needs to know what it holds up, what it costs and what to do.

| What the design has to do | How it is met |
|---|---|
| Never put a wrong date in the plan on its own | Claude only reads. Code checks and calculates. A person approves. |
| Never lose a decision | The decision is saved before Slack or Jira hears about it |
| Never act twice on one decision | The database allows one approval and one ticket for each change |
| Show where every date came from | The supplier's words, the person and the time are stored |
| Slack card within a minute of reading an email | The slowest test email took 8.4 seconds to read, and the worker checks for new cards every 2 seconds |

## Version 1

```mermaid
flowchart LR
    P[Planner] -->|pastes email| UI[Dashboard<br/>Streamlit]
    UI -->|email text| C[Claude API]
    C -->|order, change, quote| K[Checks and<br/>date rules]
    K --> DB[(SQLite)]
    DB --> E[Date engine<br/>and fixes]
    E --> UI
    DB <--> W[Worker]
    W <-->|cards and clicks| S[Slack]
    W -->|one ticket per change| J[Jira]
```

There are two programs, the dashboard and the worker. They never call each other. They share one database, and either can restart without the other.

| Part | Job | What it isn't allowed to do |
|---|---|---|
| Claude | Find the order, the change and the sentence that says so | Work out a date, or mark a change as safe |
| Checks | Compare the email with the orders, then set ready, needs review or blocked | Change the plan |
| Date engine | Work out go-live dates, blockers and delay cost | Read or write the database |
| Worker | Keep Slack and Jira matching the database | Decide anything itself. It passes on what a person clicked. |

## What happens to one change

1. The planner pastes an email. A repeated email is recognised and stored once.
2. Claude returns the order, the size of the delay, what it counts from and the exact quote.
3. Code checks the sender, order, quantity and quote, then works out the date.
4. The worker posts a card that shows which pods move and what the delay costs.
5. Someone clicks Approve. One database transaction saves the decision, the new date, a waiting ticket, a history entry and, if a pod becomes later, a message for the TPM. Either all of it is saved or none of it is.
6. The worker sends what is waiting to Slack and Jira, and keeps trying until each one accepts it.

Step 5 is the most important part. If the app saved the approval and then called Jira directly, a crash between the two would lose the ticket without anyone noticing. Saving the work to be done next to the decision is known as the outbox pattern.

## When things fail

| Failure | Result |
|---|---|
| Claude is down or its answer can't be used | Nothing is saved, and the planner is told |
| Claude misreads an email | The checks may catch it. If not, the approver sees the quote beside the date. |
| Slack or Jira is down | The decision is kept and sending is tried again. This happened for real: an approval waited four days for Jira to be connected, then got its ticket on the first try. |
| Jira makes a ticket but the reply is lost | The worker searches Jira for the ticket's own label before making another |
| Two people click at once | The first click takes the write lock. The second is told what was decided. |
| The computer is off | Nothing happens until it is back, then the worker catches up |

The full list is in [How changes are approved](07-approvals.md).

## For 100 customers

This has not been built. The numbers are assumptions to size the design, and I would check them with real customers first.

| Assumption | Working | Result |
|---|---|---|
| 200 supplier emails a day for each customer | 100 x 200 | 20,000 emails a day |
| The busiest moments are 10 times the average | 20,000 / 86,400 seconds x 10 | About 2.5 a second |
| Up to 8.4 seconds to read each one | 2.5 x 8.4 | About 20 being read at once |
| $0.011 an email, as in the test | 20,000 x $0.011 | About $220 a day |
| 10 KB stored for each email | 20,000 x 10 KB | About 200 MB a day |

The load is small. The difficult parts are keeping customers apart, reading varied emails correctly and connecting to each customer's own systems.

```mermaid
flowchart LR
    M[Customer inboxes] --> I[Intake<br/>and sender checks]
    I --> Q1[[Read queue]]
    Q1 --> R[Readers] --> C[Claude API]
    R --> DB[(Postgres<br/>rows kept apart by customer)]
    DB --> Q2[[Send queue]]
    Q2 --> N[Senders] --> S[Slack] & J[Jira]
    DB --> A[API and dashboard]
    ERP[Order data<br/>from ERP] --> DB
```

| Change | Why |
|---|---|
| Postgres in place of SQLite | Many people write at once, and its row-level security keeps customers apart |
| Queues for reading and sending | One customer's flood of email, or a Jira outage, doesn't hold up the others |
| Inbox connection | Nobody wants to paste emails. It also allows sender authentication with SPF, DKIM and DMARC. |
| ERP connection | Order data has to come from the system that owns it |
| Company sign-in and roles | Only planners should approve |
| A cheap filter before Claude | Most supplier emails probably change no date, so skipping those cuts most of the reading cost. A wrongly skipped email is a missed delay, so skipped ones need to be sampled and checked. |

These would stay the same: Claude reads, code calculates and a person decides, and every decision is saved with its follow-up work.

### What I would watch

| Signal | Why it matters |
|---|---|
| Changes that people correct before approving | The best sign of reading accuracy on real emails |
| Skipped or "no change" emails that did have one | A missed delay is worse than an extra review |
| Time from email to decision | Whether the tool is speeding anyone up |
| Oldest message waiting for Slack or Jira | Shows an outage before a user reports it |
| Approvals per person, and how fast they click | Very fast approval of everything means nobody is really checking |

### Order of work

1. Test with one team, using copies of its emails and approvals that change nothing real.
2. Connect the inbox and order data for that team.
3. Move to Postgres, sign-in and queues before adding a second customer.
4. Add more customers only when the correction rate stays low.

Step 1 comes first because the biggest risk is whether teams would swap parts at all, and no amount of engineering answers that.

## Known gaps

- Emails are pasted in by hand.
- Swaps can be planned in the dashboard, but they aren't saved or sent for approval.
- The worker runs on one computer. If it is off, nothing is sent.
- Anyone in the Slack channel can approve unless a list of approvers is set.
- Optics are assumed to be needed before racking starts, so a delay to them can look up to 6 days longer than it is.
