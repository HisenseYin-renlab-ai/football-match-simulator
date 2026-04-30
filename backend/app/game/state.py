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
    # ── Shot outcome telemetry (set by llm_agent when a shot fires; consumed by physics) ──
    shot_outcome: str | None = None     # "goal" | "saved" | "off" | "post" | "blocked"
    shot_player_name: str | None = None
    # ── Intended pass receiver (set by start_kick_charge for passes; cleared on pickup) ──
    # The reactive layer uses this to send the receiver toward the predicted landing
    # before the team's nearest auto-intercept fires for someone else.
    intended_receiver_id: int | None = None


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
    # Current velocity for inertia-based movement (no instant turning)
    vel: list[float] = field(default_factory=lambda: [0.0, 0.0])
    # Max distance from base_pos this player is allowed to roam (formation discipline)
    deviation_limit: float = 25.0

    # ── Real-world probability profile (derived from FIFA stats today;
    #    will be replaced with scraped FBref/Transfermarkt data later) ──
    stats_real: dict = field(default_factory=dict)

    has_ball: bool = False
    action: str = "idle"
    thought: str | None = None
    thought_ts: float = 0.0
    last_decision_ts: float = 0.0
    decision_source: str = "?"    # "LLM" | "rule" | "reactive"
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

    # Last time we ran a dribble-vs-defender challenge for this carrier
    last_dribble_check_ts: float = 0.0

    # Cooldown after receiving an auto-pass — auto-pass rule won't fire on this
    # player until this timestamp passes, so receivers get to actually do something.
    no_auto_pass_until: float = 0.0

    # Stamina (0-100). Drops while running, recovers while still.
    # < 50 reduces max speed; < 25 hurts decisively.
    stamina: float = 100.0

    # Disciplinary state
    yellow_cards: int = 0
    red_card: bool = False
    fouls: int = 0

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

    # Stoppage time accumulated during each half (in seconds)
    stoppage_first_half: float = 0.0   # added by goals/fouls/subs in 1st half
    stoppage_second_half: float = 0.0
    is_second_half: bool = False

    # Substitutes: bench players (raw dict from DB), and how many subs each team made (max 3)
    home_bench: list[dict] = field(default_factory=list)
    away_bench: list[dict] = field(default_factory=list)
    home_subs_used: int = 0
    away_subs_used: int = 0
    last_sub_check_minute: int = 0

    # Restart pause (set-piece taking time)
    restart_until_ts: float = 0.0
    restart_kind: str | None = None   # "corner" | "throwin" | "goalkick" | "freekick"

    # Offside event (for frontend to draw the offside line briefly)
    last_offside: dict | None = None

    # Live match stats — incremented by physics layer
    home_shots: int = 0
    away_shots: int = 0
    home_corners: int = 0
    away_corners: int = 0
    home_fouls: int = 0
    away_fouls: int = 0
    home_pass_count: int = 0   # for possession% rough calculation
    away_pass_count: int = 0

    # Commentary throttling
    last_commentary_ts: float = 0.0
    last_commentary_event_id: int = 0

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
