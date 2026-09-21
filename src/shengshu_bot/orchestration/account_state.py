from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime


@dataclass
class AccountRunState:
    account_id: str
    account_uuid: str
    plan_id: str = ""
    phase: str = "queued"
    round: int = 0
    current_task: str | None = None
    current_node_id: str | None = None
    current_route: str | None = None
    identity_status: str = "unknown"
    error: str = ""
    updated_at: datetime | None = None
    tasks: list[dict] = field(default_factory=list)
    variables: list[dict] = field(default_factory=list)
    lifecycle_trace: list[dict] = field(default_factory=list)
    account_server: str = ""

    def public(self): return asdict(self)
