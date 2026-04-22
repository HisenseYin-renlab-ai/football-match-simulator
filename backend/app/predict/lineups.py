"""Pick starting XI + bench for a team based on formation and overall rating."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Sequence

FORMATIONS = {
    "4-3-3": {"GK": 1, "DF": 4, "MF": 3, "FW": 3},
    "4-4-2": {"GK": 1, "DF": 4, "MF": 4, "FW": 2},
    "5-3-2": {"GK": 1, "DF": 5, "MF": 3, "FW": 2},
    "4-2-3-1": {"GK": 1, "DF": 4, "MF": 5, "FW": 1},
}


def _position_group(pos: str) -> str:
    if pos == "GK":
        return "GK"
    if pos in ("CB", "LB", "RB", "LWB", "RWB"):
        return "DF"
    if pos in ("CDM", "CM", "CAM", "LM", "RM"):
        return "MF"
    return "FW"


@dataclass
class PlayerRef:
    id: int
    full_name: str
    name_zh: str | None
    position: str
    jersey_number: int | None
    overall: int


def pick_lineup(players: Sequence[dict], formation: str) -> tuple[list[dict], list[dict]]:
    quota = FORMATIONS.get(formation, FORMATIONS["4-3-3"])
    by_group: dict[str, list[dict]] = {"GK": [], "DF": [], "MF": [], "FW": []}
    for p in players:
        by_group[_position_group(p["position"])].append(p)
    for g in by_group:
        by_group[g].sort(
            key=lambda p: (0 if p.get("is_starter") else 1, -int(p.get("overall") or 0))
        )
    starters: list[dict] = []
    for group, n in quota.items():
        starters.extend(by_group[group][:n])
    chosen_ids = {p["id"] for p in starters}
    bench = [p for p in players if p["id"] not in chosen_ids][:12]
    return starters, bench


def load_coach_formation(conn, team_id: int) -> str:
    row = conn.execute(
        "SELECT preferred_formation FROM coaches WHERE team_id = ?", (team_id,)
    ).fetchone()
    if row and row["preferred_formation"]:
        return row["preferred_formation"]
    return "4-3-3"


def load_sub_minutes(conn, team_id: int) -> list[int]:
    row = conn.execute(
        "SELECT avg_sub_minutes FROM coaches WHERE team_id = ?", (team_id,)
    ).fetchone()
    if row and row["avg_sub_minutes"]:
        return json.loads(row["avg_sub_minutes"])
    return [65, 75, 85]
