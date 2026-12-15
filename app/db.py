"""Creates the database, loads CSV data and reads it back as a State.

    python -m app.db            create rackready.db from the sample data
    python -m app.db --reset    throw the current database away and start again
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
from datetime import date
from pathlib import Path

from .models import Cluster, Expedite, Gate, InstallStep, Part, PoLine, State, Supplier

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = Path(__file__).with_name("schema.sql")
SAMPLE = ROOT / "data" / "sample"
DEFAULT_DB = Path(os.environ.get("RACKREADY_DB", ROOT / "rackready.db"))

# Parents before children, so every reference exists when its row is added.
LOAD_ORDER = ["settings", "suppliers", "parts", "clusters", "pods", "cluster_parts", "install_steps",
              "milestones", "milestone_pods", "stock", "order_lines"]
REQUIRED_SETTINGS = ("as_of", "gpu_hour_value")


class BadData(ValueError):
    """A row in a CSV file breaks one of the rules in schema.sql."""


SCHEMA_VERSION = 2


class OldDatabase(Exception):
    """The file was made by an earlier version of schema.sql."""


def connect(path: Path | str) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION and con.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
        con.close()
        raise OldDatabase(f"{path} was made by an earlier version. Run: python -m app.db --reset")
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")  # SQLite leaves this off unless asked
    return con


def create(path: Path | str, folder: Path = SAMPLE) -> sqlite3.Connection:
    """Build a new database. If any row is bad, nothing is kept."""
    con = connect(path)
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        with con:
            counts = {table: _load_csv(con, table, folder / f"{table}.csv") for table in LOAD_ORDER}
            have = {r["key"] for r in con.execute("SELECT key FROM settings")}
            if missing := [k for k in REQUIRED_SETTINGS if k not in have]:
                raise BadData(f"settings.csv is missing: {', '.join(missing)}")
            record(con, "system", "data loaded", counts)
    except Exception:
        con.close()
        if str(path) != ":memory:":
            Path(path).unlink(missing_ok=True)
        raise
    return con


def _load_csv(con: sqlite3.Connection, table: str, path: Path) -> int:
    columns = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
    count = 0
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if unknown := [c for c in reader.fieldnames or [] if c not in columns]:
            raise BadData(f"{path.name}: unknown column {', '.join(map(str, unknown))}")
        names = reader.fieldnames
        sql = f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})"
        for row in reader:
            try:
                con.execute(sql, [row[n] if row[n] not in ("", None) else None for n in names])
            except sqlite3.Error as e:
                raise BadData(f"{path.name}, line {reader.line_num}: {e}") from e
            count += 1
    return count


def record(con: sqlite3.Connection, actor: str, action: str, details: dict) -> None:
    con.execute("INSERT INTO history (actor, action, details) VALUES (?, ?, ?)",
                (actor, action, json.dumps(details)))


def load_state(con: sqlite3.Connection) -> State:
    """Everything the date engine needs, in one object."""
    rows = lambda sql: con.execute(sql).fetchall()
    settings = {r["key"]: r["value"] for r in rows("SELECT * FROM settings")}
    clusters = {r["id"]: Cluster(id=r["id"], name=r["name"], gpus_per_pod=r["gpus_per_pod"],
                                 pod_targets=[], per_pod={}) for r in rows("SELECT * FROM clusters")}
    for r in rows("SELECT * FROM pods ORDER BY cluster_id, number"):
        targets = clusters[r["cluster_id"]].pod_targets
        if r["number"] != len(targets) + 1:
            raise BadData(f"{r['cluster_id']}: pods must be numbered 1, 2, 3 with no gaps")
        targets.append(date.fromisoformat(r["target_date"]))
    for r in rows("SELECT * FROM cluster_parts ORDER BY rowid"):
        c = clusters[r["cluster_id"]]
        c.per_pod[r["part_id"]] = r["qty_per_pod"]
        if r["qty_shared"]:
            c.shared[r["part_id"]] = r["qty_shared"]
    for r in rows("SELECT * FROM stock"):
        c = clusters[r["cluster_id"]]
        c.on_hand[r["part_id"]] = r["qty"]
        if r["reserved_qty"]:
            c.reserved[r["part_id"]] = r["reserved_qty"]
            c.reserved_reason[r["part_id"]] = r["reserved_reason"]
    for r in rows("SELECT m.*, json_group_array(p.pod_number) AS pods FROM milestones m "
                  "JOIN milestone_pods p ON p.milestone_id = m.id GROUP BY m.id ORDER BY m.rowid"):
        clusters[r["cluster_id"]].gates.append(Gate(
            id=r["id"], name=r["name"], supplier=r["supplier_id"], due=r["due_date"],
            done=bool(r["done"]), pods=sorted(json.loads(r["pods"]))))
    return State.model_validate(dict(
        as_of=settings["as_of"], gpu_hour_value=float(settings["gpu_hour_value"]),
        install_steps=[InstallStep(name=r["name"], days=r["days"])
                       for r in rows("SELECT * FROM install_steps ORDER BY step")],
        parts={r["id"]: Part(**dict(r)) for r in rows("SELECT * FROM parts")},
        suppliers={r["id"]: Supplier(**dict(r)) for r in rows("SELECT * FROM suppliers")},
        clusters={k: c.model_dump() for k, c in clusters.items()},
        lines=[PoLine(
            id=r["id"], po=r["po_number"] or "MOVE", supplier=r["supplier_id"] or "internal",
            part=r["part_id"], site=r["cluster_id"], qty=r["qty"], due=r["promised_date"],
            moved_by_us=r["po_number"] is None,
            expedite=Expedite(days_saved=r["expedite_days"], cost=r["expedite_cost"])
            if r["expedite_days"] else None)
            for r in rows("SELECT * FROM order_lines ORDER BY rowid")]))


def main() -> int:
    ap = argparse.ArgumentParser(description="Create the RackReady database from CSV files.")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--data", type=Path, default=SAMPLE)
    ap.add_argument("--reset", action="store_true", help="delete the existing database first")
    args = ap.parse_args()
    if args.db.exists():
        if not args.reset:
            print(f"{args.db.name} already exists. Use --reset to rebuild it.")
            return 1
        args.db.unlink()
    try:
        con = create(args.db, args.data)
    except BadData as e:
        print(f"Could not load the data. {e}")
        return 1
    for table in LOAD_ORDER:
        print(f"{table:<15}{con.execute(f'SELECT count(*) FROM {table}').fetchone()[0]:>4}")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
