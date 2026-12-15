# RackReady

RackReady shows which part is delaying a GPU cluster and what each fix would gain.

Status: in development. The dashboard, date engine, swaps and ranked fixes work and are tested. Reading supplier emails, Slack approval and Jira tickets come next.

![The RackReady dashboard, with Dallas optics three weeks late](docs/dashboard.jpg)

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
- [How fixes are chosen](docs/05-choosing-fixes.md)

## Try it

```bash
pip install -r requirements.txt
streamlit run streamlit_app.py
```

Click "Try the demo delay" to make the Dallas optics three weeks late, then add fixes to see what they do. Nothing is saved.

The same dates are available as text with `python -m app.report --delay PO-4417 21`.

Built with Claude Code.
