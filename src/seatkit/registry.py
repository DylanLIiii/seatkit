"""Seat registry: who exists, on which host, with which reference.

Seats come from the config; the registry adds the mutable part (heartbeat,
current brief) so the config stays a declaration and the store stays the state.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Config, Seat
from .store import registry_path


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_state(config: Config) -> dict[str, Any]:
    path = registry_path(config)
    if not path.is_file():
        return {"seats": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: not valid JSON ({exc})") from exc
    data.setdefault("seats", {})
    return data


def write_state(config: Config, state: dict[str, Any]) -> Path:
    path = registry_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def listing(config: Config) -> list[dict[str, Any]]:
    state = read_state(config)
    rows = []
    for seat_id in sorted(config.seats):
        seat = config.seats[seat_id]
        row = asdict(seat)
        row["scope"] = list(seat.scope)
        row.update(state["seats"].get(seat_id, {}))
        rows.append(row)
    return rows


def show(config: Config, seat_id: str) -> dict[str, Any]:
    seat = config.seat(seat_id)
    row = asdict(seat)
    row["scope"] = list(seat.scope)
    row.update(read_state(config)["seats"].get(seat_id, {}))
    return row


def touch(config: Config, seat_id: str, **fields: Any) -> dict[str, Any]:
    """Record seat state (heartbeat, current brief). Unknown seats are rejected."""
    config.seat(seat_id)
    state = read_state(config)
    entry = state["seats"].setdefault(seat_id, {})
    entry.update({k: v for k, v in fields.items() if v is not None})
    entry["seen_at"] = _now()
    write_state(config, state)
    return entry


def render_config_block(seat: Seat) -> str:
    """The TOML a human pastes into seatkit.toml for a new seat."""
    from .initialise import _toml_string

    lines = [f"[seats.{seat.id}]", f"host = {_toml_string(seat.host)}"]
    if seat.ref:
        lines.append(f"ref = {_toml_string(seat.ref)}")
    if seat.role and seat.role != "seat":
        lines.append(f"role = {_toml_string(seat.role)}")
    for name in ("provider", "model", "worktree"):
        value = getattr(seat, name)
        if value:
            lines.append(f"{name} = {_toml_string(value)}")
    if seat.scope:
        rendered = ", ".join(_toml_string(s) for s in seat.scope)
        lines.append(f"scope = [{rendered}]")
    return "\n".join(lines) + "\n"


def forget(config: Config, seat_id: str) -> bool:
    state = read_state(config)
    existed = state["seats"].pop(seat_id, None) is not None
    if existed:
        write_state(config, state)
    return existed


def unknown_state_seats(config: Config) -> list[str]:
    """Seats with state but no declaration: usually a seat deleted from the config."""
    return sorted(set(read_state(config)["seats"]) - set(config.seats))
