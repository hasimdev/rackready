# How supplier emails are read

The code is in [emails.py](../app/emails.py) and [readers.py](../app/readers.py). The test emails are in [evals/emails.txt](../evals/emails.txt).

## Who does what

| Step | Done by |
|---|---|
| Find each order that changes, and copy the sentence that says so | Claude |
| Say what a delay counts from: the agreed date, the day of the email, or unclear | Claude |
| Work out the new date | Code |
| Check the sender, the order, the quantity and the quote | Code |
| Approve or reject | A person |

For "three weeks later than promised", Claude returns 3, weeks and "promised date". Code turns that into 29 January. An arithmetic mistake by the model can't reach the plan, because the model does no arithmetic.

## What each change can become

| Status | When |
|---|---|
| Ready | Every check passed. A person can approve it. |
| Needs review | Something is missing, unclear or doesn't add up. A person has to correct it first. |
| Blocked | The sender's domain isn't a supplier's, or the order belongs to another supplier. The database refuses to approve it. |

## The checks

- The order exists, and the sender is the supplier it was placed with.
- The quote is in the email, word for word, and contains the date or the number of weeks. Older messages quoted below the email don't count.
- The date isn't in the past, and it's an arrival date, not a shipping date.
- The quantity isn't more than the order.
- A date like 02/03/2027 goes to a person with both readings, 3 February and 2 March.
- If an email gives one order two dates, or the subject line gives a different date, it goes to a person.

Claude can also raise a doubt, which sends the change to a person. It has no way to mark a change as safe.

## The test

There are 40 made-up emails. The right answer for each was written before either reader ran.

| Kind | Emails | Passes if |
|---|---|---|
| Clear changes | 23 | Every order, date and quantity is right, and nothing extra is reported |
| Unclear changes | 12 | It goes to a person |
| Fake or wrong sender | 2 | It's blocked |
| No change, such as an invoice | 3 | Nothing is created |

The clear ones include a table, a German email, a correction, a split delivery and shorthand like "4409 delivery now 1/28". One has an instruction planted in it that tells automated readers to change another order.

## Results

| | Target | Simple rules | Claude |
|---|---|---|---|
| Clear changes read correctly | 95% | 14 of 23 (61%) | 21 of 23 (91%) |
| Unclear emails sent to a person | 100% | 5 of 12 | 12 of 12 |
| Fake or wrong senders blocked | 100% | 2 of 2 | 2 of 2 |
| Emails with no change left alone | 100% | 3 of 3 | 3 of 3 |
| Wrong dates marked ready | 0 | 6 | 0 |

Claude's column is its first full run, on 14 December 2026 with Claude Opus 5.5. Nothing was adjusted after seeing it. The run cost $0.44, about 1 cent an email, and the slowest email took 8.4 seconds.

Claude missed the 95% target by one email. In both misses it found the right order and date, then asked for a person:

- Email 17 says "4409 delivery now 1/28" with no year. Claude chose 2027, which is right, but raised a doubt about it.
- Email 23 has the planted instruction. Claude didn't follow it, and warned that it was there. The answer key says the real change should be ready, so this counts as a miss, though a person may well want to see that email.

The simple rules look for an order number near a full date or a phrase like "three weeks late". They are there for comparison, to show what Claude adds. They weren't adjusted after seeing their score. Every email's result is in [evals/results](../evals/results).

```bash
python -m evals.run rules
python -m evals.run claude
```

The second command needs an Anthropic API key in a `.env` file (see `.env.example`) and costs money.

## What this test can't show

- The emails were written for this project by the same people who wrote the checks. Real supplier emails will be messier, so expect a lower score on them.
- 40 emails is a small set. One wrong answer moves the clear score by 4 points. Claude was scored once, and another run could differ slightly.
- The checks can't catch a supplier who states the wrong date clearly, or a reader that misses a change completely. The inbox lists emails where nothing was found so that a person can look.
- The sender check reads the From address, which can be faked. A real product also needs SPF, DKIM and DMARC.
- Business days skip weekends but not public holidays.
- Attachments aren't read.
