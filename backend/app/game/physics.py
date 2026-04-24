"""Simple football physics — runs on the backend game loop."""
from __future__ import annotations
import math
import random
from .state import (
    GameState, PlayerState, FIELD_W, FIELD_H,
    HOME_GOAL_X, AWAY_GOAL_X, GOAL_HALF_W, GOAL_H,
    attack_dir,
)

PLAYER_SPEED_BASE = 7.0   # m/s at pace=70
PICKUP_RADIUS = 1.6        # m — distance to pick up the ball
BALL_GRAVITY = 9.8
BALL_FRICTION = 0.80       # per-second speed decay on ground


def player_speed(p: PlayerState) -> float:
    pace = p.stats.get("pace", 70) / 100.0
    return PLAYER_SPEED_BASE * (0.7 + pace * 0.5)


def update_physics(state: GameState, dt: float) -> None:
    """Advance physics by dt seconds (real time)."""
    _update_ball(state, dt)
    _update_players(state, dt)
    _check_possession(state)


def _update_ball(state: GameState, dt: float) -> None:
    b = state.ball

    if b.carrier_id is not None:
        carrier = state.player_by_id(b.carrier_id)
        if carrier:
            dir_x = attack_dir(carrier.team)
            b.pos[0] = carrier.pos[0] + dir_x * 0.5
            b.pos[1] = 0.22
            b.pos[2] = carrier.pos[1]   # carrier.pos[1] is z
            b.vel = [0.0, 0.0, 0.0]
            return
        else:
            b.carrier_id = None

    if b.ignore_ms > 0:
        b.ignore_ms -= dt * 1000

    b.pos[0] += b.vel[0] * dt
    b.pos[1] += b.vel[1] * dt
    b.pos[2] += b.vel[2] * dt
    b.vel[1] -= BALL_GRAVITY * dt

    # Ground bounce
    if b.pos[1] < 0.22:
        b.pos[1] = 0.22
        if abs(b.vel[1]) > 0.5:
            b.vel[1] = -b.vel[1] * 0.35
        else:
            b.vel[1] = 0.0
        b.vel[0] *= 0.75
        b.vel[2] *= 0.75

    # Rolling friction
    if b.pos[1] <= 0.23:
        spd = math.hypot(b.vel[0], b.vel[2])
        if spd > 0.05:
            f = max(0.0, 1.0 - dt * 2.8)
            b.vel[0] *= f
            b.vel[2] *= f

    # Clamp far out-of-bounds → reset
    if abs(b.pos[0]) > FIELD_W / 2 + 6 or abs(b.pos[2]) > FIELD_H / 2 + 6:
        _reset_loose_ball(state)


def _reset_loose_ball(state: GameState) -> None:
    state.ball.pos = [0.0, 0.22, 0.0]
    state.ball.vel = [0.0, 0.0, 0.0]
    state.ball.carrier_id = None
    give_to = "away" if state.possession == "home" else "home"
    mids = [p for p in state.all_players
            if p.team == give_to and p.role in ("CM", "DM", "AM", "MF")]
    if mids:
        m = random.choice(mids[:3])
        for p in state.all_players:
            p.has_ball = False
        state.ball.carrier_id = m.id
        m.has_ball = True
        state.possession = give_to


def _update_players(state: GameState, dt: float) -> None:
    for p in state.all_players:
        tx, tz = p.target[0], p.target[1]
        dx = tx - p.pos[0]
        dz = tz - p.pos[1]
        dist = math.hypot(dx, dz)
        if dist > 0.12:
            spd = player_speed(p)
            step = min(dist, spd * dt)
            p.pos[0] += (dx / dist) * step
            p.pos[1] += (dz / dist) * step


def _check_possession(state: GameState) -> None:
    b = state.ball
    if b.carrier_id is not None or b.ignore_ms > 0:
        return
    if b.pos[1] > 1.8:      # ball too high
        return

    bx, bz = b.pos[0], b.pos[2]
    best, best_d = None, float("inf")
    for p in state.all_players:
        d = math.hypot(p.pos[0] - bx, p.pos[1] - bz)
        if d < best_d:
            best_d = d
            best = p

    if best and best_d < PICKUP_RADIUS:
        for p in state.all_players:
            p.has_ball = False
        b.carrier_id = best.id
        best.has_ball = True
        state.possession = best.team


def kick_ball(state: GameState, kicker: PlayerState,
              target_xz: list[float], speed: float = 20.0) -> None:
    """Kick ball from kicker's position toward target [x, z]."""
    b = state.ball
    for p in state.all_players:
        p.has_ball = False
    b.carrier_id = None
    b.last_kicker_id = kicker.id
    b.ignore_ms = 450

    px, pz = kicker.pos[0], kicker.pos[1]
    tx, tz = target_xz[0], target_xz[1]
    dist = math.hypot(tx - px, tz - pz)

    if dist < 0.01:
        return

    nx = (tx - px) / dist
    nz = (tz - pz) / dist
    vy = min(3.5, max(0.4, dist * 0.06))

    b.pos = [px + nx * 0.6, 0.3, pz + nz * 0.6]
    b.vel = [nx * speed, vy, nz * speed]


def check_goal(state: GameState) -> dict | None:
    """Return goal event dict if ball entered a goal, else None."""
    b = state.ball
    bx, by, bz = b.pos

    # Away goal — home team scores
    if bx > AWAY_GOAL_X and abs(bz) < GOAL_HALF_W and 0 < by < GOAL_H:
        scorer = state.player_by_id(b.last_kicker_id)
        state.score[0] += 1
        _reset_after_goal(state, "away")
        return {
            "type": "goal", "team": "home",
            "player": scorer.name_zh if scorer else "?",
            "score": list(state.score),
        }

    # Home goal — away team scores
    if bx < HOME_GOAL_X and abs(bz) < GOAL_HALF_W and 0 < by < GOAL_H:
        scorer = state.player_by_id(b.last_kicker_id)
        state.score[1] += 1
        _reset_after_goal(state, "home")
        return {
            "type": "goal", "team": "away",
            "player": scorer.name_zh if scorer else "?",
            "score": list(state.score),
        }

    return None


def _reset_after_goal(state: GameState, kickoff_team: str) -> None:
    state.phase = "kickoff"
    state.ball.pos = [0.0, 0.22, 0.0]
    state.ball.vel = [0.0, 0.0, 0.0]
    state.ball.carrier_id = None
    state.possession = kickoff_team

    for p in state.all_players:
        p.pos = list(p.base_pos)
        p.target = list(p.base_pos)
        p.has_ball = False

    # Give ball to attacking FW/CM
    fws = [p for p in state.all_players
           if p.team == kickoff_team and p.role in ("FW", "CM", "AM")]
    if fws:
        fw = fws[0]
        state.ball.carrier_id = fw.id
        fw.has_ball = True
    state.phase = "playing"
