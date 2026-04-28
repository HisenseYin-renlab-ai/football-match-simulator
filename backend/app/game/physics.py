"""Simple football physics — runs on the backend game loop.

Physics pipeline per tick:
  1. _update_ball            — integrate ball motion / carrier lock
  2. _tick_charges           — advance kick charge-ups; fire kick_ball when done
  3. _reactive_behaviors     — micro-reactions that override LLM target
  4. _update_players         — integrate player motion toward target
  5. _check_possession       — pick up loose ball
"""
from __future__ import annotations
import logging
import math
import random
import time

log = logging.getLogger(__name__)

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
    base = PLAYER_SPEED_BASE * (0.7 + pace * 0.5)
    # Stamina affects max speed: 100=1.0x, 50=0.92x, 25=0.78x, 0=0.65x
    stamina_factor = 0.65 + (p.stamina / 100.0) * 0.35
    return base * stamina_factor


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

    # ── WALL/BODY DEFLECTION ──
    # During the post-kick grace window, defenders can't auto-pick the ball
    # but their bodies should still BLOCK shots/free-kicks. Check collision and
    # deflect the ball if it intersects an opponent of the kicker.
    spd = math.hypot(b.vel[0], b.vel[2])
    if b.ignore_ms > 0 and spd > 8.0 and 0.1 < b.pos[1] < 2.2:
        kicker = state.player_by_id(b.last_kicker_id)
        if kicker:
            for p in state.all_players:
                if p.team == kicker.team or p.role == "GK":
                    continue
                if p.red_card:
                    continue
                d = math.hypot(p.pos[0] - b.pos[0], p.pos[1] - b.pos[2])
                if d < 0.65:
                    # Hit body — bounce back with energy loss + lateral randomness
                    nx = (b.pos[0] - p.pos[0]) / max(d, 0.1)
                    nz = (b.pos[2] - p.pos[1]) / max(d, 0.1)
                    speed_after = spd * 0.4
                    b.vel[0] = nx * speed_after + random.uniform(-2, 2)
                    b.vel[2] = nz * speed_after + random.uniform(-2, 2)
                    b.vel[1] = abs(b.vel[1]) * 0.5 + 1.0
                    # Push ball outside body so it doesn't immediately re-collide
                    b.pos[0] = p.pos[0] + nx * 0.7
                    b.pos[2] = p.pos[1] + nz * 0.7
                    b.ignore_ms = 200  # cooldown so it doesn't ping-pong inside body
                    state.add_event(f"⚠️ {p.name_zh} 用身体挡住！")
                    break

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

    # ── OUT OF BOUNDS detection ──
    # Side line (z out): throw-in
    # End line (x out, not goal): goal kick or corner depending on last toucher
    out_x = abs(b.pos[0]) > FIELD_W / 2 + 1.0
    out_z = abs(b.pos[2]) > FIELD_H / 2 + 1.0

    # Early-return only if ball is STRICTLY between posts — let engine.check_goal
    # detect a real goal. If ball is past goal line but wide of posts, it's a
    # legitimate corner / goal-kick situation and set-piece should fire.
    in_goal_area = (
        abs(b.pos[0]) > FIELD_W / 2
        and abs(b.pos[2]) < GOAL_HALF_W       # strictly within posts
        and -0.5 < b.pos[1] < GOAL_H + 0.5
    )

    if (out_x or out_z) and not in_goal_area:
        # Pending shot outcome resolves here for "off" / "post"
        if b.shot_outcome:
            outcome_msg = {
                "off":  f"⚽ {b.shot_player_name or '?'} 的射门偏出！",
                "post": f"⚽ {b.shot_player_name or '?'} 击中门柱！",
            }.get(b.shot_outcome)
            if outcome_msg:
                state.add_event(outcome_msg)
            b.shot_outcome = None
            b.shot_player_name = None
        _award_set_piece(state, out_x, out_z)


def _award_foul(state: GameState, fouler: PlayerState, victim: PlayerState) -> None:
    """Award a foul: free kick (or penalty if in box) + possible card.
    Carded players can be sent off after 2 yellows or a straight red.
    """
    fouler.fouls += 1
    if fouler.team == "home":
        state.home_fouls += 1
    else:
        state.away_fouls += 1
    spot_x, spot_z = victim.pos[0], victim.pos[1]

    # Inside opponent's penalty box → penalty
    own_goal_x = HOME_GOAL_X if fouler.team == "home" else AWAY_GOAL_X
    is_in_box = (
        abs(spot_x - own_goal_x) < 16.5  # 16.5m box depth
        and abs(spot_z) < 20.16  # 40.32m box width / 2
    )

    # Card decision: more reckless fouls (low defending stat) tend to get cards
    # 1st foul: 25% yellow; 2nd foul: 50% yellow; 3rd: 75%; reckless tackles (random) red
    yellow_p = min(0.85, 0.15 + fouler.fouls * 0.20)
    if random.random() < yellow_p:
        fouler.yellow_cards += 1
        if fouler.yellow_cards >= 2:
            fouler.red_card = True
            state.add_event(f"🟥 红牌 - {fouler.name_zh}（两黄变一红）")
        else:
            state.add_event(f"🟨 黄牌 - {fouler.name_zh}")
    # Direct red card on 1% of fouls (very rare but possible)
    elif random.random() < 0.01:
        fouler.red_card = True
        state.add_event(f"🟥 直接红牌 - {fouler.name_zh}")

    if is_in_box:
        state.add_event(f"⚠️ 点球！{fouler.name_zh} 在禁区内犯规")
        # Set up penalty spot (11m from goal line)
        pk_x = own_goal_x + (11 if own_goal_x < 0 else -11)
        spot_x, spot_z = pk_x, 0.0
        state.phase = "penalty"
        # Clear penalty box: move everyone except the taker and the defending GK
        # outside the 16.5m box
        box_x_min, box_x_max = (own_goal_x, own_goal_x + 16.5) if own_goal_x < 0 \
                                else (own_goal_x - 16.5, own_goal_x)
        for q in state.all_players:
            if q.role == "GK":
                # GK on goal line at center
                q.pos = [own_goal_x + (0.5 if own_goal_x < 0 else -0.5), 0.0]
                continue
            in_box = (box_x_min <= q.pos[0] <= box_x_max) and abs(q.pos[1]) < 20.16
            if in_box and q.team != victim.team:
                # Push defenders out of box on the box edge
                q.pos = [box_x_max if own_goal_x < 0 else box_x_min, q.pos[1]]
            elif in_box and q.team == victim.team:
                # Attackers other than taker also wait outside arc
                q.pos = [box_x_max if own_goal_x < 0 else box_x_min, q.pos[1]]
    else:
        state.add_event(f"⚠️ 任意球 - {fouler.name_zh} 犯规 ({victim.name_zh})")
        # Form a 3-player wall 9.15m from the ball, between ball and own goal
        defenders = [p for p in state.all_players
                     if p.team == fouler.team and p.role != "GK" and not p.red_card]
        # Direction from ball to defending goal
        gx = HOME_GOAL_X if fouler.team == "home" else AWAY_GOAL_X
        dxw, dzw = gx - spot_x, 0 - spot_z
        dlen = max(0.1, math.hypot(dxw, dzw))
        nx, nz = dxw / dlen, dzw / dlen
        wall_center = [spot_x + nx * 9.15, spot_z + nz * 9.15]
        # Pick 3 closest defenders to be in the wall
        defenders.sort(key=lambda p: math.hypot(p.pos[0] - wall_center[0], p.pos[1] - wall_center[1]))
        # Spread them laterally (perpendicular to ball→goal vector)
        perp_x, perp_z = -nz, nx
        for i, defender in enumerate(defenders[:3]):
            offset = (i - 1) * 1.0  # -1, 0, +1 meters apart
            defender.pos = [wall_center[0] + perp_x * offset,
                            wall_center[1] + perp_z * offset]

    # Award the free kick spot to the victim's team
    state.ball.pos = [spot_x, 0.22, spot_z]
    state.ball.vel = [0.0, 0.0, 0.0]
    state.ball.carrier_id = None
    state.ball.last_kicker_id = None
    # Move taker to spot — pick nearest teammate of victim
    candidates = [p for p in state.all_players
                  if p.team == victim.team and p.role != "GK" and not p.red_card]
    if candidates:
        taker = min(candidates,
                    key=lambda p: math.hypot(p.pos[0] - spot_x, p.pos[1] - spot_z))
        taker.pos = [spot_x, spot_z]
        taker.has_ball = True
        state.ball.carrier_id = taker.id
        state.ball.carrier_pickup_ts = time.time()
        state.possession = victim.team
        taker.last_decision_ts = 0.0


def _award_set_piece(state: GameState, out_x: bool, out_z: bool) -> None:
    """Decide whether a ball-out-of-bounds is a throw-in, goal kick, or corner.
    Sets the ball position to the spot of the restart and gives possession.
    Phase becomes 'restart' for ~1.5 sec (game time) so players can position.
    """
    bx, by, bz = state.ball.pos
    last_kicker = state.player_by_id(state.ball.last_kicker_id)
    last_team = last_kicker.team if last_kicker else state.possession

    # Default opposite team gets the ball
    other_team = "away" if last_team == "home" else "home"

    if out_x:
        # Crossed end line. Determine which goal line.
        x_sign = 1 if bx > 0 else -1
        # If ball crossed the goal-line of last_team's OWN goal → corner for opponent
        # If ball crossed the goal-line of last_team's OPPONENT goal → goal kick for that team
        own_goal_x_sign = -1 if last_team == "home" else 1
        if x_sign == own_goal_x_sign:
            # Last toucher pushed ball over their OWN end line → CORNER for other team
            kind = "corner"
            give_to = other_team
            # Spot at corner flag — choose corner near where ball went out
            corner_z = math.copysign(FIELD_H / 2 - 0.5, bz)
            spot = [x_sign * (FIELD_W / 2 - 0.5), corner_z]
            if give_to == "home":
                state.home_corners += 1
            else:
                state.away_corners += 1
            state.add_event(f"🚩 角球 - {give_to_name(state, give_to)}")
        else:
            # Last toucher pushed ball over OPPONENT'S end line → GOAL KICK for opponent
            kind = "goalkick"
            give_to = other_team
            # Spot in 6-yard box on the side ball went out
            z_sign = 1 if bz > 0 else -1
            spot = [x_sign * (FIELD_W / 2 - 5.5), z_sign * 5.0]
            state.add_event(f"⚽ 球门球 - {give_to_name(state, give_to)}")
    else:
        # Side line crossed → THROW-IN for the team that didn't last touch
        kind = "throwin"
        give_to = other_team
        # Clamp ball to side line at exit z
        spot = [max(-FIELD_W / 2 + 1, min(FIELD_W / 2 - 1, bx)),
                math.copysign(FIELD_H / 2 - 0.3, bz)]
        state.add_event(f"⚪ 界外球 - {give_to_name(state, give_to)}")

    state.ball.pos = [spot[0], 0.22, spot[1]]
    state.ball.vel = [0.0, 0.0, 0.0]
    state.ball.carrier_id = None
    state.ball.last_kicker_id = None

    # ── Pick a designated taker (don't always teleport — let near players walk) ──
    candidates = [p for p in state.all_players
                  if p.team == give_to and p.role != "GK" and not p.red_card]
    if kind == "goalkick":
        # GK takes goal kicks — they're already in their box, just move to spot
        gk = next((p for p in state.all_players
                   if p.team == give_to and p.role == "GK" and not p.red_card), None)
        taker = gk
        if taker:
            taker.pos = list(spot)
    elif kind == "corner":
        # Prefer a winger (LW/RW) on the side that matches the corner z direction.
        # Their natural position is near the touchline, so teleport feels minimal.
        prefer_left = spot[1] < 0
        wing_role = "LW" if prefer_left else "RW"
        wingers = [p for p in candidates if p.role == wing_role]
        if wingers:
            taker = wingers[0]
        else:
            # Fallback: any wide midfielder, otherwise closest player
            wide = [p for p in candidates if p.role in ("LB", "RB", "AM", "CM")]
            taker = min(wide or candidates,
                        key=lambda p: math.hypot(p.pos[0] - spot[0], p.pos[1] - spot[1]))
        # Walk them to corner over the 1.5s pause — set target, don't teleport.
        # If too far away (>15m), do a short teleport halfway so they make it in time.
        d = math.hypot(taker.pos[0] - spot[0], taker.pos[1] - spot[1])
        if d > 15:
            # Teleport partway: 5m from spot toward their natural position
            taker.pos = [spot[0] * 0.7 + taker.pos[0] * 0.3,
                          spot[1] * 0.7 + taker.pos[1] * 0.3]
        taker.target = list(spot)
    elif kind == "throwin":
        # Closest fullback or winger — naturally on the touchline already
        taker = min(candidates, key=lambda p: math.hypot(p.pos[0] - spot[0], p.pos[1] - spot[1]))
        d = math.hypot(taker.pos[0] - spot[0], taker.pos[1] - spot[1])
        if d > 8:
            taker.pos = [spot[0], (spot[1] + taker.pos[1]) / 2]
        taker.target = list(spot)
    else:
        if not candidates:
            return
        taker = min(candidates, key=lambda p: math.hypot(p.pos[0] - spot[0], p.pos[1] - spot[1]))
        taker.target = list(spot)

    if taker:
        for p in state.all_players:
            p.has_ball = False
        # NOTE: don't snap carrier yet — they'll pick up via _check_possession
        # when they actually arrive at the ball during the restart pause.
        # If they're already at the spot (within 2m) attach immediately.
        d_to_spot = math.hypot(taker.pos[0] - spot[0], taker.pos[1] - spot[1])
        if d_to_spot < 2.0:
            taker.has_ball = True
            state.ball.carrier_id = taker.id
            state.ball.carrier_pickup_ts = time.time()
        state.possession = give_to
        # Brief "restart" pause — gives the player visual time to understand
        # what just happened (ball "warps" from out-of-bounds to spot otherwise).
        state.phase = "restart"
        state.restart_until_ts = time.time() + 1.5
        state.restart_kind = kind

        # ── Position other players for the set-piece ──
        _setup_set_piece_positions(state, taker, kind, give_to)

        # Trigger an immediate LLM decision so the taker actually does something
        # (after the pause ends)
        taker.last_decision_ts = 0.0


def _setup_set_piece_positions(state: GameState, taker: PlayerState,
                                kind: str, attacking_team: str) -> None:
    """Move other players to realistic set-piece positions.
    During the 1.5s restart pause, players walk to these target points.
    """
    defending_team = "away" if attacking_team == "home" else "home"
    gx = AWAY_GOAL_X if attacking_team == "home" else HOME_GOAL_X
    dir_to_goal = -1 if gx > 0 else 1   # toward own goal (defender)
    dir_attack = 1 if gx > 0 else -1    # toward opp goal (attacker)
    spot_x, spot_z = state.ball.pos[0], state.ball.pos[2]

    attackers = [p for p in state.all_players
                 if p.team == attacking_team and p.role != "GK"
                 and p.id != taker.id and not p.red_card]
    defenders = [p for p in state.all_players
                 if p.team == defending_team and p.role != "GK" and not p.red_card]

    if kind == "corner":
        # 4 attackers crash the box: near-post / penalty spot / far-post / top-of-box
        box_front_x = gx - dir_attack * 6.0      # 6m in from goal line
        sign = 1 if spot_z > 0 else -1            # near vs far based on which corner
        spots = [
            (gx - dir_attack * 5.0,  sign * 2.5),    # near post
            (gx - dir_attack * 6.0,  0.0),            # penalty spot
            (gx - dir_attack * 5.0, -sign * 2.5),    # far post
            (gx - dir_attack * 14.0, 0.0),            # top of box (rebound)
        ]
        # Pick top 4 attackers by physical (taller players go in box)
        sorted_attackers = sorted(attackers, key=lambda p: p.stats.get("physical", 70), reverse=True)
        for spot, atk in zip(spots, sorted_attackers[:4]):
            atk.target = [spot[0], spot[1]]
            atk.last_decision_ts = 0.0  # they should re-think
        # Mark them — assign closest defender to each attacker spot
        for atk_spot, defender in zip(spots, defenders[:4]):
            m_x = atk_spot[0] + dir_to_goal * 1.0
            m_z = atk_spot[1] + 0.4
            defender.target = [m_x, m_z]

    elif kind == "throwin":
        # 1-2 nearby attackers come close as receivers
        sorted_atk = sorted(attackers,
                            key=lambda p: math.hypot(p.pos[0] - spot_x, p.pos[1] - spot_z))
        for off, mate in zip([-3.0, 4.0], sorted_atk[:2]):
            # Inside the field, near the throw-in spot
            mate.target = [spot_x + off,
                           spot_z * 0.7]  # pulled toward middle of pitch
            mate.last_decision_ts = 0.0

    elif kind == "goalkick":
        # 2 defenders + 1 midfielder spread to receive short pass option
        # Pick 2 closest defenders (CB/LB/RB)
        cbs = sorted(
            (p for p in attackers if p.role in ("CB", "LB", "RB")),
            key=lambda p: math.hypot(p.pos[0] - taker.pos[0], p.pos[1] - taker.pos[1])
        )
        for off, cb in zip([(8, 12), (8, -12)], cbs[:2]):
            cb.target = [taker.pos[0] + dir_attack * off[0], off[1]]
            cb.last_decision_ts = 0.0
        # 1 deep midfielder shows for ball
        mids = [p for p in attackers if p.role in ("DM", "CM")]
        if mids:
            m = mids[0]
            m.target = [taker.pos[0] + dir_attack * 22.0, 0.0]
            m.last_decision_ts = 0.0


def give_to_name(state: GameState, team: str) -> str:
    t = state.home_team if team == "home" else state.away_team
    return t.get("name_zh") or t.get("name", team)


def _reset_loose_ball(state: GameState) -> None:
    """Legacy fallback — only used for non-out-of-bounds ball resets."""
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
    # Game-time delta (account for speed_mult so stamina drops at match pace)
    sim_dt = dt * state.speed_mult
    for p in state.all_players:
        # Sent-off players walk to sideline and stop
        if p.red_card:
            sideline_z = math.copysign(FIELD_H / 2 + 5, p.pos[1] or 1)
            p.target = [p.pos[0], sideline_z]
            tx, tz = p.target[0], p.target[1]
            dx, dz = tx - p.pos[0], tz - p.pos[1]
            d = math.hypot(dx, dz)
            if d > 0.2:
                spd = 3.0
                step = min(d, spd * dt)
                p.pos[0] += dx / d * step
                p.pos[1] += dz / d * step
            continue
        # Player winding up a kick — anchor them in place (target = current pos)
        if p.charging_action:
            p.target[0] = p.pos[0]
            p.target[1] = p.pos[1]
            # Slow stamina recovery while standing still winding up
            p.stamina = min(100.0, p.stamina + 0.15 * sim_dt)
            continue

        tx, tz = p.target[0], p.target[1]
        dx = tx - p.pos[0]
        dz = tz - p.pos[1]
        dist = math.hypot(dx, dz)

        # ── Stamina drain/recovery ──
        if dist > 1.5:
            # Sprinting hard — heavy drain
            p.stamina = max(0.0, p.stamina - 0.55 * sim_dt)
        elif dist > 0.4:
            # Jogging
            p.stamina = max(0.0, p.stamina - 0.25 * sim_dt)
        else:
            # Standing — recover
            p.stamina = min(100.0, p.stamina + 0.30 * sim_dt)

        if dist > 0.12:
            spd = player_speed(p)
            # ── PRESSURE SLOWDOWN ──
            # Carrier slows when an opponent is within 2m (closer = slower).
            if p.has_ball:
                nearest_opp_d = float("inf")
                for opp in state.all_players:
                    if opp.team == p.team or opp.role == "GK":
                        continue
                    d = math.hypot(opp.pos[0] - p.pos[0], opp.pos[1] - p.pos[1])
                    if d < nearest_opp_d:
                        nearest_opp_d = d
                if nearest_opp_d < 2.0:
                    # 0.7x at 0m, 1.0x at 2m
                    spd *= 0.7 + 0.3 * (nearest_opp_d / 2.0)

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
    # Stats — track shots and passes for the live stats panel
    if action == "shoot":
        if kicker.team == "home":
            state.home_shots += 1
        else:
            state.away_shots += 1
    elif action == "pass":
        if kicker.team == "home":
            state.home_pass_count += 1
        else:
            state.away_pass_count += 1


def _tick_charges(state: GameState, dt: float) -> None:
    """Advance all in-progress kick charges. When duration elapsed, fire kick_ball.
    Before firing a pass, check offside on the named receiver — if offside, award
    a free kick to the defending team and skip the actual pass.
    """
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

            # ── OFFSIDE CHECK ── only on passes (not shots) with a named receiver
            if (p.charging_action in ("pass",) and p.charging_target_player_id is not None):
                receiver = state.player_by_id(p.charging_target_player_id)
                if receiver and is_offside(receiver, p, state):
                    # Compute the offside line (second-to-last opponent's x)
                    opp_xs = sorted(
                        (q.pos[0] for q in state.opponents(receiver)),
                        key=lambda x: x * (1 if receiver.team == "home" else -1),
                    )
                    offside_line_x = opp_xs[-2] if len(opp_xs) >= 2 else receiver.pos[0]
                    # Tell frontend so it can draw the line for ~3s
                    state.last_offside = {
                        "ts": time.time(),
                        "line_x": round(offside_line_x, 1),
                        "receiver_x": round(receiver.pos[0], 1),
                        "receiver_z": round(receiver.pos[1], 1),
                        "receiver_name": receiver.name_zh,
                    }
                    spot_x, spot_z = receiver.pos[0], receiver.pos[1]
                    award_offside_freekick(state, p.team, spot_x, spot_z)
                    state.add_event(f"⚠️ 越位 - {receiver.name_zh}")
                    log.info("OFFSIDE: %s tried to pass to %s (offside)",
                             p.name_zh, receiver.name_zh)
                    _clear_charge(p)
                    continue

            kick_ball(state, p, target, speed=p.charging_speed)
            _clear_charge(p)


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


# ─────────────────────────── Offside rule ────────────────────────────

def is_offside(receiver: PlayerState, kicker: PlayerState, state: GameState) -> bool:
    """Return True if receiver is in an offside position at the moment of the pass.

    Rules (simplified — close to FIFA Law 11):
      1. Receiver and kicker must be on the same team.
      2. Receiver must be in the opponent's half (x past midfield in attacking direction).
      3. Receiver must be closer to opponent's goal line than the second-last opposing
         player (typically the last defender — GK is usually furthest back).
      4. Receiver must be closer to opponent's goal line than the ball.
      5. GKs and players in their own half are NOT offside.
    """
    if receiver.team != kicker.team:
        return False
    if receiver.role == "GK":
        return False

    dir_x = 1 if receiver.team == "home" else -1
    rx = receiver.pos[0]
    kx = kicker.pos[0]

    # Rule 2: must be in opponent half (past midfield in attack direction)
    if rx * dir_x <= 0:
        return False

    # Rule 4: must be ahead of the ball (kicker's x at moment of pass)
    if rx * dir_x <= kx * dir_x:
        return False

    # Rule 3: ahead of second-last opponent
    opp_xs = [p.pos[0] for p in state.opponents(receiver)]
    if len(opp_xs) < 2:
        return False
    # Sort by attacking direction so [-1] is the deepest (closest to goal line)
    sorted_xs = sorted(opp_xs, key=lambda x: x * dir_x)
    second_last = sorted_xs[-2]  # 2nd from goal line
    if rx * dir_x <= second_last * dir_x:
        return False

    return True


def award_offside_freekick(state: GameState, attacking_team: str, ball_x: float, ball_z: float) -> None:
    """Award an indirect free kick to the defending team at the offside spot."""
    defending_team = "away" if attacking_team == "home" else "home"
    state.ball.pos = [ball_x, 0.22, ball_z]
    state.ball.vel = [0.0, 0.0, 0.0]
    state.ball.carrier_id = None
    state.ball.last_kicker_id = None

    # Hand the ball to a defender near the offside spot (DM/CB)
    candidates = [p for p in state.all_players
                  if p.team == defending_team and p.role in ("DM", "CB", "CM", "MF")]
    if not candidates:
        candidates = [p for p in state.all_players if p.team == defending_team and p.role != "GK"]
    if candidates:
        receiver = min(candidates,
                       key=lambda p: math.hypot(p.pos[0] - ball_x, p.pos[1] - ball_z))
        receiver.last_decision_ts = 0.0  # force LLM to think about restart
        # Don't immediately attach the ball — let physics handle pickup organically
    state.possession = defending_team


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

    # ── STUCK DETECTION ──
    # If a player has been within 1.2m of their target AND hasn't received
    # a fresh decision in 4 seconds, force-refresh their LLM intent.
    now = time.time()
    for p in state.all_players:
        if p.role == "GK" or p.charging_action:
            continue
        d = math.hypot(p.target[0] - p.pos[0], p.target[1] - p.pos[1])
        idle_time = now - p.last_decision_ts
        if d < 1.2 and idle_time > 4.0:
            p.last_decision_ts = 0.0  # mark due → next scheduler tick fires LLM

    # ── DRIBBLE CHALLENGE ──
    # If carrier is dribbling and an opponent is within 1.2m, run a stat-based
    # tackle attempt. Cooldown 1.2s to avoid spamming.
    carrier = state.player_by_id(state.ball.carrier_id)
    if (carrier and carrier.action == "dribble"
            and not carrier.charging_action
            and now - carrier.last_dribble_check_ts > 1.2):
        # Find nearest opponent
        challenger = None
        challenger_d = float("inf")
        for opp in state.opponents(carrier):
            if opp.role == "GK":
                continue
            d = math.hypot(opp.pos[0] - carrier.pos[0], opp.pos[1] - carrier.pos[1])
            if d < challenger_d:
                challenger_d = d
                challenger = opp
        if challenger and challenger_d < 1.2:
            carrier.last_dribble_check_ts = now
            drib = carrier.stats.get("dribbling", 70) / 100.0
            defe = challenger.stats.get("defending", 70) / 100.0
            # base 50/50, bias by skill differential
            success_p = max(0.2, min(0.85, 0.5 + (drib - defe) * 0.6))
            roll = random.random()
            if roll > success_p:
                # ── FOUL CHECK ──
                # If defender is faster than carrier and lost the duel anyway,
                # 35% chance it was a foul. Reckless defenders foul more.
                foul_p = 0.20 + (1.0 - defe) * 0.30
                if random.random() < foul_p:
                    _award_foul(state, fouler=challenger, victim=carrier)
                else:
                    # Clean tackle — ball loose
                    state.ball.carrier_id = None
                    carrier.has_ball = False
                    state.ball.pos = [carrier.pos[0] - 0.5, 0.22, carrier.pos[1]]
                    state.ball.vel = [random.uniform(-2, 2), 0.0, random.uniform(-2, 2)]
                    state.ball.ignore_ms = 250
                    state.add_event(f"⚠️ {challenger.name_zh} 抢断 {carrier.name_zh}！")
                    challenger.last_decision_ts = 0.0
                    for q in state.all_players:
                        if q.team == challenger.team and q.id != challenger.id:
                            d = math.hypot(q.pos[0] - state.ball.pos[0], q.pos[1] - state.ball.pos[2])
                            if d < 12:
                                q.last_decision_ts = 0.0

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
    # Ball carrier being pressed AND has an open teammate → quick SHORT pass.
    # Bias toward close-and-open over far-and-advanced (no more hopeful long balls).
    # Heavily de-bounced: tighter pressure threshold + receiver grace period
    # to prevent A→B→A ping-pong.
    AUTO_PASS_RADIUS = 1.0   # tighter than the general PRESSURE_RADIUS
    AUTO_PASS_RECEIVER_GRACE = 2.5  # seconds — receiver can't be auto-passed-on
    AUTO_PASS_HOLD_MIN = 1.2          # carrier must hold ball this long before triggering

    if carrier and not carrier.charging_action and carrier.role != "GK":
        held_for = now - state.ball.carrier_pickup_ts
        in_grace = now < carrier.no_auto_pass_until
        pressers = [o for o in state.opponents(carrier)
                    if math.hypot(o.pos[0] - carrier.pos[0], o.pos[1] - carrier.pos[1]) < AUTO_PASS_RADIUS]
        if pressers and held_for > AUTO_PASS_HOLD_MIN and not in_grace:
            dir_x = 1 if carrier.team == "home" else -1
            best_mate = None
            best_score = -1e9
            for mate in state.teammates(carrier):
                if mate.role == "GK" or mate.charging_action:
                    continue
                advance = (mate.pos[0] - carrier.pos[0]) * dir_x
                d = math.hypot(mate.pos[0] - carrier.pos[0], mate.pos[1] - carrier.pos[1])
                # Reject: too close, too far, or behind carrier
                if d < 3.0 or d > 22.0 or advance < 0.5:
                    continue
                _, opp_d = _nearest(mate, state.opponents(carrier))
                # Heavy clearance bonus, light forward bonus, quadratic distance penalty
                score = opp_d * 2.0 + min(advance, 12) * 0.4 - (d * d) / 50
                if score > best_score:
                    best_score = score
                    best_mate = mate
            if best_mate:
                passing = carrier.stats.get("passing", 70) / 100.0
                lead = [
                    best_mate.pos[0] + (best_mate.target[0] - best_mate.pos[0]) * 0.35,
                    best_mate.pos[1] + (best_mate.target[1] - best_mate.pos[1]) * 0.35,
                ]
                # Pass speed scales with distance (closer = softer)
                pass_dist = math.hypot(lead[0] - carrier.pos[0], lead[1] - carrier.pos[1])
                speed = 12.0 + passing * 4.0 + min(8.0, pass_dist * 0.4)
                start_kick_charge(state, carrier, "pass",
                                  lead, speed,
                                  duration_ms=260.0,
                                  target_player_id=best_mate.id)
                carrier.reactive_override = "auto_pass"
                carrier.action = "pass"
                # Receiver gets a grace period — won't be auto-passed-on for 2.5s
                best_mate.no_auto_pass_until = now + AUTO_PASS_RECEIVER_GRACE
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

        # ── SHOT RESOLUTION ──
        # If pickup is by the opposing GK and an outcome is pending, log it.
        if b.shot_outcome and best.role == "GK" and best.team != (
            "home" if state.player_by_id(b.last_kicker_id) and
            state.player_by_id(b.last_kicker_id).team == "home" else "away"
        ):
            outcome_msg = {
                "saved": f"⚽ {b.shot_player_name or '?'} 的射门被门将神勇扑出！",
                "blocked": f"⚽ {b.shot_player_name or '?'} 的射门被封堵！",
            }.get(b.shot_outcome)
            if outcome_msg:
                state.add_event(outcome_msg)
            b.shot_outcome = None
            b.shot_player_name = None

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
