"""Simple football physics — runs on the backend game loop.

Physics pipeline per tick:
  1. _update_ball            — integrate ball motion / carrier lock
  2. _tick_charges           — advance kick charge-ups; fire kick_ball when done
  3. _reactive_behaviors     — micro-reactions that override LLM target
  4. _update_players         — integrate player motion toward target
  5. _check_possession       — pick up loose ball
"""
from __future__ import annotations
import math
import random
import time
from .state import (
    GameState, PlayerState, FIELD_W, FIELD_H,
    HOME_GOAL_X, AWAY_GOAL_X, GOAL_HALF_W, GOAL_H,
    attack_dir, goal_x_for,
)

PLAYER_SPEED_BASE = 7.0   # m/s at pace=70
PICKUP_RADIUS = 1.6        # m — distance to pick up the ball
BALL_GRAVITY = 9.8
BALL_FRICTION = 0.80       # per-second speed decay on ground

# Reactive-layer tuning
INTERCEPT_MAX_DIST = 14.0       # won't chase a ball farther than this
PRESSURE_RADIUS = 1.3           # opponent this close = being pressed
AUTO_SHOOT_RANGE = 22.0         # distance-to-goal for auto-shoot
AUTO_SHOOT_CLEAR_CONE = 4.5     # required clear radius in front of shooter


def player_speed(p: PlayerState) -> float:
    pace = p.stats.get("pace", 70) / 100.0
    return PLAYER_SPEED_BASE * (0.7 + pace * 0.5)


def update_physics(state: GameState, dt: float) -> None:
    """Advance physics by dt seconds (real time)."""
    _update_ball(state, dt)
    _tick_charges(state, dt)
    _reactive_behaviors(state, dt)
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
        # Player winding up a kick — anchor them in place (target = current pos)
        if p.charging_action:
            p.target[0] = p.pos[0]
            p.target[1] = p.pos[1]
            continue

        tx, tz = p.target[0], p.target[1]
        dx = tx - p.pos[0]
        dz = tz - p.pos[1]
        dist = math.hypot(dx, dz)
        if dist > 0.12:
            spd = player_speed(p)
            step = min(dist, spd * dt)
            p.pos[0] += (dx / dist) * step
            p.pos[1] += (dz / dist) * step


# ─────────────────────────── Kick charge-up ────────────────────────────

def start_kick_charge(
    state: GameState,
    kicker: PlayerState,
    action: str,                    # "shoot" | "pass"
    target_xz: list[float],
    speed: float,
    duration_ms: float,
    target_player_id: int | None = None,
) -> None:
    """Start a wind-up period before the ball is actually kicked.
    During the charge, the player is anchored; opponents can close in and tackle.
    """
    kicker.charging_action = action
    kicker.charging_target = [float(target_xz[0]), float(target_xz[1])]
    kicker.charging_target_player_id = target_player_id
    kicker.charging_speed = float(speed)
    kicker.charging_start_ts = time.time()
    kicker.charging_duration_ms = float(duration_ms)


def _tick_charges(state: GameState, dt: float) -> None:
    """Advance all in-progress kick charges. When duration elapsed, fire kick_ball."""
    now = time.time()
    for p in state.all_players:
        if not p.charging_action:
            continue
        # If player lost the ball during wind-up (tackled), cancel the charge.
        if not p.has_ball:
            _clear_charge(p)
            continue
        elapsed_ms = (now - p.charging_start_ts) * 1000.0
        if elapsed_ms >= p.charging_duration_ms:
            target = p.charging_target or [0.0, 0.0]
            kick_ball(state, p, target, speed=p.charging_speed)
            action = p.charging_action
            _clear_charge(p)
            # event log handled by caller


def _clear_charge(p: PlayerState) -> None:
    p.charging_action = None
    p.charging_target = None
    p.charging_target_player_id = None
    p.charging_speed = 0.0


# ─────────────────────────── Reactive layer ────────────────────────────

def _nearest(p: PlayerState, pool: list[PlayerState]) -> tuple[PlayerState | None, float]:
    return _nearest_to(p.pos[0], p.pos[1], pool)


def _nearest_to(x: float, z: float, pool: list[PlayerState]) -> tuple[PlayerState | None, float]:
    best, best_d = None, float("inf")
    for q in pool:
        d = math.hypot(q.pos[0] - x, q.pos[1] - z)
        if d < best_d:
            best_d = d
            best = q
    return best, best_d


def _reactive_behaviors(state: GameState, dt: float) -> None:
    """Per-tick micro-reactions. May override target_pos for the current tick
    (LLM-driven intent is preserved in last_intent; we only steer locally).
    """
    # Clear last-tick overrides (they're purely transient signals)
    for p in state.all_players:
        if p.reactive_override:
            p.reactive_override = None

    # Skip reactive layer during kickoff / celebration / halftime
    if state.phase not in ("playing",):
        return

    bx, bz = state.ball.pos[0], state.ball.pos[2]
    ball_speed = math.hypot(state.ball.vel[0], state.ball.vel[2])
    ball_airborne = state.ball.carrier_id is None and state.ball.pos[1] > 0.3
    ball_loose = state.ball.carrier_id is None
    carrier = state.player_by_id(state.ball.carrier_id)

    # ── Rule 1: AUTO-INTERCEPT ──
    # If the ball is loose/flying, the single closest player on each team
    # (not the last kicker) auto-targets the ball's predicted position.
    if ball_loose:
        for team in ("home", "away"):
            teammates = [q for q in state.all_players if q.team == team and q.role != "GK"]
            # Exclude the last kicker briefly (so they don't immediately re-pick up their own kick)
            if state.ball.last_kicker_id is not None:
                teammates = [q for q in teammates if q.id != state.ball.last_kicker_id]
            if not teammates:
                continue
            nearest, d = _nearest_to(bx, bz, teammates)
            if nearest and d < INTERCEPT_MAX_DIST and not nearest.charging_action:
                # Predict ball position ~0.5s ahead
                predict_x = bx + state.ball.vel[0] * 0.35
                predict_z = bz + state.ball.vel[2] * 0.35
                # Clamp inside field
                predict_x = max(-FIELD_W / 2 + 2, min(FIELD_W / 2 - 2, predict_x))
                predict_z = max(-FIELD_H / 2 + 2, min(FIELD_H / 2 - 2, predict_z))
                nearest.target = [predict_x, predict_z]
                nearest.reactive_override = "intercept"
                nearest.action = "chase"

    # ── Rule 2: AUTO-SHOOT ──
    # Ball carrier near goal with a clear shot lane → start a shot charge.
    if carrier and not carrier.charging_action and carrier.role != "GK":
        gx = goal_x_for(carrier.team)
        dist_to_goal = math.hypot(gx - carrier.pos[0], carrier.pos[1])
        if dist_to_goal < AUTO_SHOOT_RANGE:
            # Check clear shot lane: no opponent within cone in front of player
            dir_x = 1 if carrier.team == "home" else -1
            opponents = state.opponents(carrier)
            threat = False
            for opp in opponents:
                if opp.role == "GK":
                    continue
                # In front of me (toward goal) and within cone radius
                forward = (opp.pos[0] - carrier.pos[0]) * dir_x
                lateral = abs(opp.pos[1] - carrier.pos[1])
                if 0 < forward < dist_to_goal and lateral < AUTO_SHOOT_CLEAR_CONE:
                    threat = True
                    break
            if not threat:
                shooting = carrier.stats.get("shooting", 70) / 100.0
                # aim a bit off-center for realism
                aim_z = max(-GOAL_HALF_W + 0.4, min(GOAL_HALF_W - 0.4,
                                                   random.uniform(-2.0, 2.0) * (1.0 - shooting)))
                speed = 24.0 + shooting * 10.0 + random.uniform(-3, 3)
                # Longer wind-up when farther (heavier shot); shorter when close
                dur_ms = 350.0 + min(200.0, (dist_to_goal - 6.0) * 8.0)
                start_kick_charge(state, carrier, "shoot",
                                  [gx, aim_z], speed, dur_ms)
                carrier.reactive_override = "auto_shoot"
                carrier.action = "shoot"
                state.add_event(f"{carrier.name_zh} 抓住机会起脚！")

    # ── Rule 3: AUTO-PASS (under pressure) ──
    # Ball carrier being pressed AND has an open teammate → quick pass.
    if carrier and not carrier.charging_action and carrier.role != "GK":
        # Is any opponent within PRESSURE_RADIUS?
        pressers = [o for o in state.opponents(carrier)
                    if math.hypot(o.pos[0] - carrier.pos[0], o.pos[1] - carrier.pos[1]) < PRESSURE_RADIUS]
        if pressers:
            # Find most open advanced teammate
            dir_x = 1 if carrier.team == "home" else -1
            best_mate = None
            best_score = -1e9
            for mate in state.teammates(carrier):
                if mate.role == "GK" or mate.charging_action:
                    continue
                # Advanced in attacking direction, with clearance around it
                advance = (mate.pos[0] - carrier.pos[0]) * dir_x
                if advance < 2.0:
                    continue
                # Clearance = distance to nearest opponent
                _, opp_d = _nearest(mate, state.opponents(carrier))
                score = advance + opp_d * 1.2
                if score > best_score:
                    best_score = score
                    best_mate = mate
            if best_mate:
                passing = carrier.stats.get("passing", 70) / 100.0
                lead = [
                    best_mate.pos[0] + (best_mate.target[0] - best_mate.pos[0]) * 0.35,
                    best_mate.pos[1] + (best_mate.target[1] - best_mate.pos[1]) * 0.35,
                ]
                speed = 15.0 + passing * 6.0
                start_kick_charge(state, carrier, "pass",
                                  lead, speed,
                                  duration_ms=260.0,
                                  target_player_id=best_mate.id)
                carrier.reactive_override = "auto_pass"
                carrier.action = "pass"
                state.add_event(f"{carrier.name_zh} 急传 {best_mate.name_zh}")

    # ── Rule 4: CLOSE DOWN — defenders mark the carrier when they're the nearest opponent ──
    if carrier and not carrier.charging_action:
        opps = state.opponents(carrier)
        if opps:
            nearest_opp, d = _nearest(carrier, opps)
            if nearest_opp and nearest_opp.role != "GK" and d < 6.0 and not nearest_opp.charging_action:
                # Only if the LLM hasn't already sent them somewhere more important
                # (we detect this by a loose heuristic: their intent action isn't shoot/pass)
                intent_action = (nearest_opp.last_intent or {}).get("action", "")
                if intent_action not in ("shoot", "pass"):
                    # Aim 1m in front of carrier (cut off forward path)
                    dir_x = 1 if carrier.team == "home" else -1
                    nearest_opp.target = [carrier.pos[0] + dir_x * 0.8, carrier.pos[1]]
                    nearest_opp.reactive_override = "close_down"
                    nearest_opp.action = "tackle"

    # ── Rule 5: GK POSITIONING ── (augment; physics already has GK logic but make sharper)
    for gk in [q for q in state.all_players if q.role == "GK"]:
        my_goal_x = HOME_GOAL_X if gk.team == "home" else AWAY_GOAL_X
        threat = carrier and carrier.team != gk.team
        # If attacker is close and shooting range → step out 4-6m
        if threat:
            dist = math.hypot(carrier.pos[0] - my_goal_x, carrier.pos[1])
            if dist < 20.0:
                step_out = 2.5 + min(4.5, 20.0 - dist) * 0.25
                dir_sign = 1 if gk.team == "home" else -1
                gk.target = [my_goal_x + dir_sign * step_out,
                             max(-4.0, min(4.0, carrier.pos[1] * 0.5))]
                gk.reactive_override = "gk_step_out"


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
        prev_team = state.possession
        for p in state.all_players:
            p.has_ball = False
        b.carrier_id = best.id
        b.carrier_pickup_ts = time.time()
        best.has_ball = True
        state.possession = best.team

        # ── EVENT TRIGGER: possession change ──
        # New carrier reassesses immediately; teammates and nearby opponents too.
        best.last_decision_ts = 0.0
        if prev_team != best.team:
            # Turnover — all defenders near the new carrier should re-plan defense.
            for p in state.all_players:
                if p.team != best.team and p.role != "GK":
                    d = math.hypot(p.pos[0] - best.pos[0], p.pos[1] - best.pos[1])
                    if d < 18.0:
                        p.last_decision_ts = 0.0
            # And forward teammates should re-plan attacking runs.
            for p in state.all_players:
                if p.team == best.team and p.id != best.id and p.role in ("FW", "LW", "RW", "AM", "CM"):
                    d = math.hypot(p.pos[0] - best.pos[0], p.pos[1] - best.pos[1])
                    if d < 25.0:
                        p.last_decision_ts = 0.0


def kick_ball(state: GameState, kicker: PlayerState,
              target_xz: list[float], speed: float = 20.0) -> None:
    """Kick ball from kicker's position toward target [x, z].

    Arc height (vy) varies with distance and intent:
      - short (< 12m): flat/grounded pass
      - mid (12–30m): medium arc
      - long (> 30m): lofted
    """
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

    # Trajectory profile by distance
    if dist < 12.0:
        vy = 0.6 + dist * 0.04         # near flat
    elif dist < 30.0:
        vy = 1.8 + (dist - 12.0) * 0.08
    else:
        vy = 3.2 + min(2.5, (dist - 30.0) * 0.09)
    # A touch of vertical randomness keeps trajectories varied
    vy += random.uniform(-0.2, 0.3)

    b.pos = [px + nx * 0.6, 0.3, pz + nz * 0.6]
    b.vel = [nx * speed, vy, nz * speed]

    # ── EVENT TRIGGER: ball just left the kicker ──
    # Players near the ball's predicted landing point should re-plan (intercept/receive).
    # Predict ~0.6s ahead for landing.
    pred_x = px + nx * speed * 0.6
    pred_z = pz + nz * speed * 0.6
    for p in state.all_players:
        if p.id == kicker.id:
            continue
        d = math.hypot(p.pos[0] - pred_x, p.pos[1] - pred_z)
        if d < 12.0 and p.role != "GK":
            p.last_decision_ts = 0.0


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
    state.ball.carrier_pickup_ts = time.time()  # reset hold-timer
    state.possession = kickoff_team

    for p in state.all_players:
        p.pos = list(p.base_pos)
        p.target = list(p.base_pos)
        p.has_ball = False
        # After kickoff, everyone's LLM intent is stale — force fresh decisions.
        p.last_decision_ts = 0.0

    # Give ball to attacking FW/CM
    fws = [p for p in state.all_players
           if p.team == kickoff_team and p.role in ("FW", "CM", "AM")]
    if fws:
        fw = fws[0]
        state.ball.carrier_id = fw.id
        fw.has_ball = True
    state.phase = "playing"
