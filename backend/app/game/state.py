"""Game state data structures. Player positions use [x, z] (2D ground plane)."""
from __future__ import annotations
from dataclasses import dataclass, field
import math
import time

FIELD_W = 105.0   # x: -52.5 to +52.5
FIELD_H = 68.0    # z: -34 to +34
HOME_GOAL_X = -52.5
AWAY_GOAL_X = 52.5
GOAL_HALF_W = 3.66
GOAL_H = 2.44


def attack_dir(team: str) -> int:
    return 1 if team == "home" else -1


def goal_x_for(team: str) -> float:
    return AWAY_GOAL_X if team == "home" else HOME_GOAL_X


@dataclass
class BallState:
    # pos = [x, y, z]  — 3D, y is height
    pos: list[float] = field(default_factory=lambda: [0.0, 0.22, 0.0])
    vel: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    carrier_id: int | None = None
    carrier_pickup_ts: float = 0.0   # wall-clock time when current carrier picked up
    ignore_ms: float = 0.0        # grace period after kick
    last_kicker_id: int | None = None


@dataclass
class RecentEvent:
    ts: float
    text: str


@dataclass
class PlayerState:
    id: int
    name: str
    name_zh: str
    team: str                     # "home" | "away"
    position: str                 # raw DB position (CB, CM, etc.)
    jersey_number: int
    stats: dict                   # pace, shooting, passing, dribbling, defending, physical
    role: str = "MF"              # simplified role for AI prompt

    # pos / target: [x, z]  — 2D ground plane
    pos: list[float] = field(default_factory=lambda: [0.0, 0.0])
    target: list[float] = field(default_factory=lambda: [0.0, 0.0])
    base_pos: list[float] = field(default_factory=lambda: [0.0, 0.0])

    has_ball: bool = False
    action: str = "idle"
    thought: str | None = None
    thought_ts: float = 0.0
    last_decision_ts: float = 0.0
    decision_source: str = "?"    # "LLM" | "规则" | "反应"
    last_intent: dict | None = None   # full LLM response kept as "current orders"

    # ── LLM inspection: what the player saw and how it replied ──
    last_observation: dict | None = None     # the context JSON sent to LLM
    last_observation_ts: float = 0.0
    last_llm_response: dict | None = None    # LLM's JSON reply
    last_llm_latency_ms: float = 0.0         # round-trip of last LLM call

    # ── Kick charge-up (0.4-0.6s before ball is actually kicked) ──
    charging_action: str | None = None       # "shoot" | "pass" while winding up
    charging_target: list[float] | None = None
    charging_target_player_id: int | None = None
    charging_speed: float = 0.0
    charging_start_ts: float = 0.0
    charging_duration_ms: float = 500.0

    # ── Reactive override: used by physics rules layer, cleared each tick ──
    reactive_override: str | None = None     # "intercept" | "dodge" | "close_down"

    # Celebration (set after goal, cleared on kickoff)
    celebration_action: str | None = None   # "run_to_corner", "slide", etc.
    celebration_shout: str | None = None
    celebration_emotion: str | None = None


@dataclass
class GameState:
    match_id: str
    home_team: dict
    away_team: dict
    home_players: list[PlayerState]
    away_players: list[PlayerState]
    ball: BallState = field(default_factory=BallState)
    score: list[int] = field(default_factory=lambda: [0, 0])
    game_time: float = 0.0
    phase: str = "kickoff"        # kickoff | playing | celebration | halftime | finished
    possession: str = "home"
    speed_mult: float = 6.0

    recent_events: list[RecentEvent] = field(default_factory=list)

    def add_event(self, text: str) -> None:
        """Record a short-term event for LLM context (trimmed to last 20)."""
        self.recent_events.append(RecentEvent(ts=time.time(), text=text))
        if len(self.recent_events) > 20:
            self.recent_events = self.recent_events[-20:]

    def clear_celebrations(self) -> None:
        for p in self.all_players:
            p.celebration_action = None
            p.celebration_shout = None
            p.celebration_emotion = None

    @property
    def all_players(self) -> list[PlayerState]:
        return self.home_players + self.away_players

    def player_by_id(self, pid: int | None) -> PlayerState | None:
        if pid is None:
            return None
        for p in self.all_players:
            if p.id == pid:
                return p
        return None

    def player_by_name(self, name: str, team: str | None = None) -> PlayerState | None:
        pool = self.all_players if team is None else (
            self.home_players if team == "home" else self.away_players
        )
        for p in pool:
            if p.name_zh == name or p.name == name:
                return p
        return None

    def teammates(self, p: PlayerState) -> list[PlayerState]:
        return [q for q in self.all_players if q.team == p.team and q.id != p.id]

    def opponents(self, p: PlayerState) -> list[PlayerState]:
        return [q for q in self.all_players if q.team != p.team]
