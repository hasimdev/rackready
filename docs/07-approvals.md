# How changes are approved

The rules are in [decisions.py](../app/decisions.py), the tickets in [jira.py](../app/jira.py) and the cards in [cards.py](../app/cards.py). [slack_app.py](../app/slack_app.py) is the worker that connects them.

## What happens

```mermaid
sequenceDiagram
    participant D as Database
    participant W as Worker
    participant S as Slack
    participant P as Planner
    participant J as Jira
    W->>D: Any new or changed cards?
    W->>S: Post the card
    P->>S: Approve
    S->>W: Button click
    W->>D: Save the decision, new date, ticket and TPM message together
    W->>S: Update the card, tell the TPM
    W->>J: Create the ticket
    W->>D: Save the ticket number
    W->>S: Add the ticket link to the card
```

The database is the record. Slack and Jira are copies that the worker keeps up to date, so either one can be down without losing a decision.

## What a planner can do

| Card | Buttons |
|---|---|
| Ready | Approve, reject or correct |
| Needs review | Correct or reject. A corrected change still has to be approved. |
| Blocked | None |

If approving makes a pod late, or later than it was, the TPM gets a message with the old and new dates.

## What could go wrong

| Problem | What happens |
|---|---|
| Two people click Approve, or one person clicks twice | The first click takes the database's write lock. The second finds the change already approved and does nothing. |
| One person approves while another rejects | One wins. The other is told what was decided. |
| Someone corrects the change while your card shows the old date | Your click is refused, and the card shows the new date. |
| An older email is approved after a newer one | It's sent back for review, so old news can't replace new. |
| "Three weeks later than promised", but the promised date has moved since | It's sent back for review. |
| Jira is down | The approval is kept. The ticket is tried again after 1, 2, 4 minutes and so on, up to an hour apart. |
| Jira made the ticket but the reply was lost | Each ticket has its own label. Before trying again, the worker searches Jira for that label. |
| Slack is down | The worker tries again every 2 seconds. |
| The worker stops | Start it again. It picks up whatever wasn't sent. |
| An email contains a link or @channel | Email text is sent as plain text, so it can't become a link or a mention. |

Each of these has a test except stopping the worker, which follows from keeping everything in the database.

## Known limits

- If the worker stops in the moment between Slack posting a card and the database saving that, the card is posted twice. Both cards work, and only one approval counts, but the first one is no longer updated.
- Jira's search can take a few seconds to show a new ticket. That is why the first retry waits a minute. A longer lag could still lead to a second ticket.
- Anyone in the Slack channel can approve unless `SLACK_APPROVERS` is filled in.
- There is no undo. A mistake is corrected by a new change.
- The worker runs on one computer. A product for many customers would run it as a hosted service.

## Set up Slack

Use a workspace of your own, not your employer's.

1. Create a public channel called `supply-changes`. It can't be called `rackready`, because the app takes that name. If the channel is private, send `/invite @RackReady` in it once the app is installed.
2. Go to [api.slack.com/apps](https://api.slack.com/apps), choose **Create New App**, then **From a manifest**. Pick your workspace and paste in [setup/slack-manifest.yaml](../setup/slack-manifest.yaml).
3. Choose **Install to Workspace**. Copy the **Bot User OAuth Token**, which starts with `xoxb-`.
4. Under **Basic Information > App-Level Tokens**, generate a token with the `connections:write` scope. It starts with `xapp-`.
5. Put both in your `.env` file.

## Set up Jira

1. Create a free site at [atlassian.com](https://www.atlassian.com/software/jira/free) and a software project in it. Note the project key, such as RR.
2. Create an API token at [id.atlassian.com](https://id.atlassian.com/manage-profile/security/api-tokens).
3. Put the site address, your Atlassian email, the token and the project key in your `.env` file.

RackReady creates one epic for each cluster the first time it needs it.

## Run it

```bash
python -m app.slack_app --check
python -m app.slack_app
```

The first command tests the sign-ins and posts nothing. The second runs until you press Ctrl+C. Keep the dashboard running in another window.
