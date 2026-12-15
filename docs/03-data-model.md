# Data model

The tables are defined in [schema.sql](../app/schema.sql), and the sample data is a folder of CSV files in [data/sample](../data/sample).

```mermaid
erDiagram
    clusters ||--|{ pods : has
    clusters ||--|{ cluster_parts : needs
    parts ||--o{ cluster_parts : ""
    clusters ||--o{ milestones : "waits for"
    milestones ||--|{ milestone_pods : covers
    pods ||--o{ milestone_pods : ""
    suppliers ||--o{ milestones : delivers
    clusters ||--o{ stock : holds
    parts ||--o{ stock : ""
    suppliers ||--o{ order_lines : ships
    parts ||--o{ order_lines : ""
    clusters ||--o{ order_lines : receives
    emails ||--o{ changes : asks_for
    changes ||--o| tickets : creates
    changes ||--o| slack_cards : shown_on
    changes ||--o| notices : warns_with
```

Three tables stand alone: `settings`, `install_steps` and `history`.

## Choices worth explaining

| Choice | Reason |
|---|---|
| A pod is its own row | Part of a cluster can go live while the rest waits |
| Orders are stored as lines, not whole purchase orders | One order can be split between two sites after a swap |
| `original_date` and `promised_date` are separate, and the original can't change | We can always show how far an order has slipped |
| The PO number in `changes` has no link to `order_lines` | A supplier can quote a number that doesn't exist. We need to store that and flag it. |
| A change and its ticket have separate statuses | If Jira fails, the approval is still saved |
| `tickets` uses the change ID as its key | The database can't hold two tickets for one change |
| A change from a wrong sender is "blocked" for good | Nobody can approve a fake email, even by mistake |
| A delay is stored as a number and a unit, such as 3 weeks | Code works out the date, and we can show what the supplier wrote |
| A decision is saved before Slack or Jira hears about it | Either one can be down and nothing is lost |
| `slack_cards` remembers what each card shows | The worker can tell which cards are out of date and update only those |
| A change can be approved only from "ready", and only once | The rule holds even if the app has a bug |
| `history` rows can't be edited or deleted through the database | The record of who decided what stays complete |
| A milestone has a `done` mark | A date in the past doesn't prove the work was finished |
| Reserved stock needs a reason | People can see why a swap wasn't offered |

## Why SQLite

Version 1 has one user on one computer, and SQLite needs no server. For many customers the design moves to Postgres, which handles many people writing at once and can keep each customer's rows apart.

## Run it

```bash
pip install -r requirements.txt
python -m app.db
python -m pytest -q
```

A bad row stops the load, names the file and line, and leaves no half-built database behind.
