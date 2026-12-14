"""Data model. Dates are ISO dates in JSON and datetime.date in Python."""
from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class Part(BaseModel):
    id: str
    name: str
    unit: str = "units"
    move_days: int = 4        # transit time between two of our own sites
    move_cost: int = 0        # flat freight and handling per site-to-site move


class Supplier(BaseModel):
    id: str
    name: str
    email_domain: str
    slip_history: list[int] = Field(default_factory=list)  # v2: needs real delivery records


class Gate(BaseModel):
    """A facility milestone that a group of pods needs: building handover or power."""
    id: str
    name: str
    supplier: str
    due: date
    pods: list[int]


class Cluster(BaseModel):
    id: str
    name: str
    gpus_per_pod: int
    pod_targets: list[date]
    per_pod: dict[str, int]                                  # part id -> quantity per pod
    shared: dict[str, int] = Field(default_factory=dict)     # needed before the first pod
    gates: list[Gate] = Field(default_factory=list)
    on_hand: dict[str, int] = Field(default_factory=dict)
    reserved: dict[str, int] = Field(default_factory=dict)   # on hand, but may not be moved

    def can_give(self, part: str) -> int:
        return self.on_hand.get(part, 0) - self.reserved.get(part, 0)


class Expedite(BaseModel):
    days_saved: int
    cost: int


class PoLine(BaseModel):
    id: str
    po: str
    supplier: str
    part: str
    site: str
    qty: int
    due: date
    expedite: Expedite | None = None
    moved_by_us: bool = False  # stock in transit between our sites: no supplier risk


class Alternate(BaseModel):
    """An approved second source that can be bought now."""
    id: str
    part: str
    supplier: str
    name: str
    qty: int
    lead_days: int
    requal_days: int
    unit_premium: float


class InstallStep(BaseModel):
    name: str
    days: int


class State(BaseModel):
    as_of: date
    gpu_hour_value: float
    install_steps: list[InstallStep]
    parts: dict[str, Part]
    suppliers: dict[str, Supplier]
    clusters: dict[str, Cluster]
    lines: list[PoLine]
    alternates: list[Alternate] = Field(default_factory=list)

    @property
    def install_days(self) -> int:
        return sum(s.days for s in self.install_steps)
