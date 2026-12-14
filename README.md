# RackReady

RackReady shows which part is delaying a GPU cluster and what each fix would gain.

Status: in development. The PRD, database and date engine are done and tested. Swaps and ranked fixes are next, and there is no user interface yet.

All companies, prices, dates and quantities in this repo are made up.

## Related projects

| Project | Question it answers |
|---|---|
| [gpu-npi-risk-planner](https://github.com/hasimdev/gpu-npi-risk-planner) | Will a new GPU board launch on time? |
| [ai-infra-supply-twin](https://github.com/hasimdev/ai-infra-supply-twin) | Where could the wider supply chain break, and what would it cost? |
| RackReady | Which part is holding up this cluster, and what should we do about it? |
| [gpu-cluster-bringup-program](https://github.com/hasimdev/gpu-cluster-bringup-program) | How does a delivered cluster get to running jobs? |

## Documents

- [Market research](docs/01-market-research.md)
- [PRD](docs/02-prd.md)
- [Data model](docs/03-data-model.md)
- [How go-live dates are worked out](docs/04-date-engine.md)

## Try it

```bash
pip install -r requirements.txt
python -m app.report
python -m app.report --delay PO-4417 21
```

The second report shows what happens if an order is 21 days late. It doesn't save anything.

Built with Claude Code.
