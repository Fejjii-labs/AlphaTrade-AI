"""Status of the live (real-money, read-only) journal mirror, for the Real money views."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from app.schemas.common import StrictModel


class LiveMirrorStatus(StrictModel):
    """Outcome of the latest current-window read by the live mirror.

    ``ok``: the last read finished and every closed row it saw is verified or withheld
    by rule. ``incomplete``: some rows were withheld. ``failed``: the last read or the
    key check failed, so figures may be stale. ``page_cap``: the read hit its page cap.
    ``never``: no read has been recorded.
    """

    state: Literal["ok", "incomplete", "failed", "page_cap", "never"]
    updated_at: datetime | None = None
