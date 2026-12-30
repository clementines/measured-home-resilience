from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def quantity(
    value: Any,
    unit: str | None,
    source: str,
    source_date: str | None,
    uncertainty: str,
    method: str,
    notes: str | None = None,
) -> dict[str, Any]:
    payload = {
        "value": value,
        "unit": unit,
        "source": source,
        "source_date": source_date,
        "retrieved_at": utc_now(),
        "uncertainty": uncertainty,
        "method": method,
    }
    if notes:
        payload["notes"] = notes
    return payload
