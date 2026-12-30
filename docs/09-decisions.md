# Decision records

The product decisions are in the [PRD](02-prd.md#decisions). These are the design decisions that would be hardest to change later.

## 1. AI reads, code calculates

**Decision:** Claude reports what the email says, such as "3 weeks, counted from the promised date". Code works out the date and every cost.

**Instead of:** Asking Claude for the new date.

**Why:** Code gives the same answer every time, can be tested and shows where a mistake came from. A wrong date from a model looks as convincing as a right one.

**What it costs:** Each new way of describing a delay needs a rule in code. Without one, the email goes to a person.

**I'd change it if:** Never for dates and costs. This is a rule of the product.

## 2. A person approves every change

**Decision:** Nothing reaches the plan without a click, even when every check passes.

**Instead of:** Approving clear changes automatically.

**Why:** Claude read 91% of clear test emails correctly, on emails made up for this project. That doesn't support letting it act alone, and one wrong date can send people and trucks to the wrong place.

**What it costs:** Someone has to look at every change. If there are too many, people may start clicking without reading.

**I'd change it if:** Real use showed almost no corrections over several months. I'd start with small changes that don't move a go-live date.

## 3. Save the decision first, then tell Slack and Jira

**Decision:** An approval, its waiting ticket and its message are saved together. A separate worker sends them.

**Instead of:** Calling Jira as soon as someone clicks Approve.

**Why:** Jira can be down, slow or cut off halfway. The approval matters more than the ticket.

**What it costs:** A second program to run, and a ticket that appears a few seconds later.

**I'd change it if:** The app stopped using outside services.

## 4. Look for a ticket before trying again

**Decision:** Each ticket carries its own label. After a failed try, the worker searches Jira for that label before creating another.

**Instead of:** Simply trying again.

**Why:** A lost reply looks the same as a failure. Trying again blindly would create two tickets.

**What it costs:** An extra search on each retry, and a one-minute wait, because Jira's search can take a few seconds to show a new ticket. A longer lag could still cause a second ticket.

**I'd change it if:** Jira offered a way to send the same request twice safely.

## 5. SQLite for version 1

**Decision:** One database file, with the important rules written into the database itself.

**Instead of:** Postgres from the start.

**Why:** One team on one computer doesn't need a database server, and anyone can try the project with one command.

**What it costs:** Only one write at a time, and a move to Postgres before a second customer.

**I'd change it if:** Two customers, or two computers, needed to use it.

## 6. Rank fixes by money saved, not cost per day

**Decision:** The top fix is the one that saves the most after its own cost.

**Instead of:** Ranking by cost for each day gained.

**Why:** A $1,000 fix that saves 1 day has a lower cost per day than a $20,000 fix that saves 17. When a late pod costs $17,280 a day, the second one is clearly better.

**What it costs:** The ranking depends on the value of a GPU hour, which people may argue about. It is shown on screen and can be changed.

**I'd change it if:** TPMs said they think in days and don't trust the dollar figure.

## 7. Add fixes one at a time

**Decision:** RackReady suggests the best next fix and recalculates after each one is added.

**Instead of:** Searching every combination for the best set.

**Why:** Each step is easy to follow and explain. In the demo, two steps bring every pod back on time.

**What it costs:** The best first fix isn't always part of the best pair, so the result can be good without being the best possible.

**I'd change it if:** Users had a fixed budget to spend across many late sites.

## 8. Slack for approvals, and a separate dashboard

**Decision:** People approve in Slack and explore the plan in the dashboard.

**Instead of:** Doing everything in one web page.

**Why:** A delay needs a quick answer, and I assumed planners already have Slack open. Comparing fixes needs more room than a card has.

**What it costs:** Two places to look. The dashboard refreshes email results every few seconds so they agree.

**I'd change it if:** Feedback showed that planners use Teams, or want to compare fixes before they approve.
