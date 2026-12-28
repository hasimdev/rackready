"""Starts a clean demo: the dashboard, plus the Slack and Jira worker.

    python -m app.demo               everything, with fresh sample data
    python -m app.demo --no-slack    the dashboard only, no accounts needed

It uses its own database, demo.db, and rebuilds it every time. rackready.db is never touched.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from . import db

DEMO_DB = db.ROOT / "demo.db"


def fresh(path: Path = DEMO_DB) -> Path:
    """Replace the demo database with one that holds only the sample data."""
    path.unlink(missing_ok=True)
    db.create(path).close()
    return path


def main() -> int:
    ap = argparse.ArgumentParser(description="Start a clean RackReady demo.")
    ap.add_argument("--no-slack", action="store_true", help="start the dashboard only")
    ap.add_argument("--port", type=int, default=8502)
    args = ap.parse_args()
    if not args.no_slack and subprocess.run([sys.executable, "-m", "app.slack_app", "--check"], cwd=db.ROOT).returncode:
        print("Fix the sign-in above, or use --no-slack to start only the dashboard.")
        return 1
    try:
        env = os.environ | {"RACKREADY_DB": str(fresh())}
    except PermissionError:
        print("demo.db is in use. Stop the other demo first with Ctrl+C.")
        return 1

    commands = [["streamlit", "run", "streamlit_app.py", "--server.port", str(args.port)]]
    if not args.no_slack:
        commands.append(["app.slack_app"])
    running = [subprocess.Popen([sys.executable, "-m", *c], cwd=db.ROOT, env=env) for c in commands]
    print(f"Demo running at http://localhost:{args.port}. Press Ctrl+C to stop.")
    try:
        while all(p.poll() is None for p in running):
            time.sleep(0.5)
        print("One part of the demo stopped, so the rest is stopping too.")
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for p in running:
            p.terminate()
        for p in running:
            p.wait()


if __name__ == "__main__":
    sys.exit(main())
