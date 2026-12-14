# Market research

Desk research, 13 December 2026. It uses published sources only. No user interviews have been done yet, and this document doesn't stand in for them. Feedback sessions follow once there is a demo to show.

Each source is marked:

- **Read**: the page was opened and the fact checked on it.
- **Summary**: the page blocked access, so the fact comes from a search result summary. Open it yourself before quoting it.

## What we learned

| Question | Short answer | Evidence |
|---|---|---|
| What holds up a launch? | Power and the building first. Network and optics are a smaller but real risk. | Strong |
| How do teams find out about delays? | Nothing public measures it. | Weak |
| Where are delivery dates tracked? | Often in spreadsheets and by hand. | Medium |
| Do sites share parts to save a date? | It is common practice in general supply chains. No public example for GPU clusters. | Weak |
| How are fixes chosen? | Sources describe the options, not how teams choose. | Weak |

## 1. What holds up a launch?

- CoreWeave cut its 2025 revenue guidance from $5.15-5.35 billion to $5.05-5.15 billion after one outside data center developer fell behind ([Saxo](https://www.home.saxo/en-gb/content/articles/equities/coreweave-earnings-11112025), Read). Its CEO said the problem was the powered shell, not a shortage of power ([GuruFocus on Yahoo Finance](https://finance.yahoo.com/news/coreweave-inc-crwv-q3-2025-050636392.html), 10 November 2025, Read).
- Microsoft's CEO said the company could have chips in inventory that it can't plug in, because powered buildings weren't ready ([DCD](https://www.datacenterdynamics.com/en/news/microsoft-has-ai-gpus-sitting-in-inventory-because-it-lacks-the-power-necessary-to-install-them/), Summary).
- One procurement article gives lead times of about 45 to 80 weeks for switchgear and 80 to 210 weeks for large transformers, against 8 to 16 weeks for GPU systems. The GPU and transformer figures come from 2024 reports. It also calls optics and networking hidden bottlenecks ([SCMR](https://www.scmr.com/article/the-ai-data-center-bill-of-materials-what-procurement-should-lock-first), February 2026, Read).
- In a survey of 100 data center and supply chain executives, 51% reported supplier failures and 44% material shortages. DP World, a logistics company, paid for it ([Tech Times](https://www.techtimes.com/articles/322148/20260729/data-center-supply-chains-emerge-ai-buildouts-third-chokepoint-survey-finds.htm), July 2026, Read).
- Distributor blogs report waits of 30 to 40 weeks or more for 800G and 1.6T optics ([example](https://resilient-tec.com/blogs/news/nvidia-800g-400g-transceiver-shortage-2026-lead-times), Summary). These companies sell optics, so treat the number with care.

**For RackReady:** power and building milestones have to count as possible blockers, alongside parts. The CoreWeave case shows that "power" is too vague. The building handover and the power-on date should be separate milestones.

## 2. How do teams find out about delays?

- No independent survey was found on how late buyers hear about a slipped date.
- A software vendor's blog says Gartner found that half of purchase order lines change after they are issued. The original could not be found, so we don't use this number.
- Microsoft's Dynamics 365 has an agent that reads supplier emails and proposes purchase order changes ([Microsoft](https://learn.microsoft.com/en-us/dynamics365/supply-chain/procurement/supplier-com-agent-apply-email-changes), Summary). A large vendor building this suggests that date changes do arrive by email, but it doesn't prove how often.

**For RackReady:** reading supplier emails is a reasonable feature, but it isn't what makes the product different. This is the first thing to ask people after the demo.

## 3. Where are delivery dates tracked?

- 46% of 317 US supply chain professionals at companies that make, use or buy semiconductors still track supply risk by hand or in spreadsheets ([Tradeverifyd](https://tradeverifyd.com/resources/semiconductor-supply-chain-management-survey), December 2025, Read).
- 85% of 400 US inventory and operations workers use spreadsheets to track inventory ([inFlow](https://www.inflowinventory.com/blog/state-of-inventory-management-2026/), fielded March 2026, Read).

Both companies sell software that replaces spreadsheets, and neither survey covers data center teams.

**For RackReady:** spreadsheet import should come first in v2, before any ERP connection.

## 4. Do sites share parts to save a date?

- Supply chain research calls this lateral transshipment. The decision depends mainly on the cost of moving stock, the cost of the shortage and the distance ([overview paper](https://www.researchgate.net/publication/301573096_A_case-based_roadmap_for_lateral_transshipment_in_supply_chain_inventory_management), Summary).
- No public report was found of a company moving parts between GPU sites to protect a launch date.

**For RackReady:** this is our main feature and our least proven assumption. There may be good reasons teams don't do it, such as stock already assigned to a customer, different part versions, warranty terms or tax. Version 1 should let a planner mark stock as not available to move.

## 5. How are fixes chosen?

- The SCMR article recommends pre-approved substitutes and spares for switches, optics and cables, plus contracts with firm delivery dates (Read).
- FedEx says deliveries must arrive in a set order, with power equipment usually installed before racks ([FedEx](https://www.fedex.com/en-sg/business-insights/tech-innovation/ai-data-center-precision-logistics.html), July 2026, Read). It sells this service.
- Delay has a price. On 3 December 2026 the cheapest listed on-demand rates were $2.69 per GPU hour for an H100 and $5.98 for a B200 ([GPUwerk](https://gpuwerk.com/blog/h100-h200-b200-rental-prices/), Read).

**For RackReady:** ranking fixes by dollars saved makes sense. The sample data uses $2.50 per GPU hour, which is below both listed rates, and the user can change it. Rental price is only a stand-in for what a delay really costs.

## Changes to version 1

1. Split the building handover and power-on into separate milestones.
2. Let a planner mark stock as not available to move.
3. Show the GPU hour value on screen and let the user change it.

## What we still don't know

These go into the PRD as untested assumptions, in order of risk:

1. Teams are allowed to move parts between sites, and would.
2. Date changes arrive late or get lost between email and the tracker.
3. Planners would trust a ranked list of fixes.
4. Nobody already has this view in an internal tool.

## Questions to ask after the demo

Show the 90-second video or the live demo first.

1. What in this matches how your team works, and what doesn't?
2. Would you be allowed to swap parts between sites like this? What would stop you?
3. How do you find out today that a part will be late?
4. Which fix would you have picked, and why?
5. What would it need before you used it on a real launch?
