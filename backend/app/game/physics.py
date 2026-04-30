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
# Rolling friction coefficient. Empirically a real ball on grass loses ~40-50%
# velocity per second. We use exponential decay: vel *= exp(-k*dt). k≈0.55 gives
# ~58% retention per second (good middle of grass conditions).
BALL_ROLL_FRICTION_K = 0.55
# Per-bounce horizontal energy retention. Real grass bounce: 0.82-0.90.
BALL_BOUNCE_HORIZONTAL_RETAIN = 0.86
# Per-bounce vertical restitution.
BALL_BOUNCE_VERTICAL_RESTITUTE = 0.40
# Player-to-player soft repulsion radius (collision avoidance).
PLAYER_SEPARATION_RADIUS = 1.0
PLAYER_SEPARATION_FORCE = 1.6   # m/s push when fully overlapping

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
    _separate_players(state, dt)
    _check_possession(state)


def _update_ball(state: GameState, dt: float) -> None:
    b = state.ball

    if b.carrier_id is not None:
        carrier = state.player_by_id(b.carrier_id)
        if carrier:
            dir_x = attack_dir(carrier.team)
            # Clamp the carrier-locked ball strictly inside the field so a player
            # chasing the touchline doesn't drag the ball into out-of-bounds /
            # phantom-goal territory. Goal-line clamp uses FIELD_W/2 - 0.3 so the
            # ball never sits inside the goal frame from carrying alone.
            ball_x = carrier.pos[0] + dir_x * 0.5
            ball_z = carrier.pos[1]
            ball_x = max(-FIELD_W / 2 + 0.3, min(FIELD_W / 2 - 0.3, ball_x))
            ball_z = max(-FIELD_H / 2 + 0.3, min(FIELD_H / 2 - 0.3, ball_z))
            b.pos[0] = ball_x
            b.pos[1] = 0.22
            b.pos[2] = ball_z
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
                    state.add_event(f"⚠️ {p.name} blocks with the body!")
                    break

    # Ground bounce — only damp horizontal on the actual landing tick (vy < 0).
    if b.pos[1] < 0.22:
        b.pos[1] = 0.22
        if abs(b.vel[1]) > 0.5:
            b.vel[1] = -b.vel[1] * BALL_BOUNCE_VERTICAL_RESTITUTE
            # Real bounces preserve most horizontal energy.
            b.vel[0] *= BALL_BOUNCE_HORIZONTAL_RETAIN
            b.vel[2] *= BALL_BOUNCE_HORIZONTAL_RETAIN
        else:
            # Settled on ground — kill micro-vertical jitter only.
            b.vel[1] = 0.0

    # Rolling friction — applies whenever the ball is at rest height.
    if b.pos[1] <= 0.23:
        spd = math.hypot(b.vel[0], b.vel[2])
        if spd > 0.05:
            # Exponential decay; ≈58% retention per real second at default k.
            f = math.exp(-BALL_ROLL_FRICTION_K * dt)
            b.vel[0] *= f
            b.vel[2] *= f
        elif spd > 0.0:
            # Tiny residual speed — snap to zero so ball settles cleanly.
            b.vel[0] = 0.0
            b.vel[2] = 0.0

    # ── OUT OF BOUNDS detection ──
    # Side line (z out): throw-in
    # End line (x out, not goal): goal kick or corner depending on last toucher
    out_x = abs(b.pos[0]) > FIELD_W / 2 + 1.0
    out_z = abs(b.pos[2]) > FIELD_H / 2 + 1.0

    # Early-return only if ball is in the goal mouth — past the goal line but
    # still within the goal frame's depth (so a ball that flew over the bar and
    # is now landing 5m behind the net doesn't get treated as a goal).
    in_goal_area = (
        FIELD_W / 2 < abs(b.pos[0]) < FIELD_W / 2 + 2.5     # within ~2.5m of goal line
        and abs(b.pos[2]) < GOAL_HALF_W                     # strictly within posts
        and -0.05 < b.pos[1] < GOAL_H                       # strictly under bar
    )

    if (out_x or out_z) and not in_goal_area:
        # Pending shot outcome resolves here for "off" / "post"
        if b.shot_outcome:
            outcome_msg = {
                "off":  f"⚽ {b.shot_player_name or '?'} fires it wide!",
                "post": f"⚽ {b.shot_player_name or '?'} hits the post!",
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
    if fouler.red_card:
        # Already off the field — refuse to process further fouls. Defensive guard;
        # all callers are now expected to filter red-card players first.
        return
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
            state.add_event(f"🟥 Red card - {fouler.name} (second yellow)")
        else:
            state.add_event(f"🟨 Yellow card - {fouler.name}")
    # Direct red card on 1% of fouls (very rare but possible)
    elif random.random() < 0.01:
        fouler.red_card = True
        state.add_event(f"🟥 Straight red - {fouler.name}")

    if is_in_box:
        state.add_event(f"⚠️ Penalty! {fouler.name} fouls inside the box")
        # Set up penalty spot (11m from goal line)
        pk_x = own_goal_x + (11 if own_goal_x < 0 else -11)
        spot_x, spot_z = pk_x, 0.0
        # Use restart pause — engine's existing logic clears it after restart_until_ts.
        # Without this, phase="penalty" would never tick physics and the game hangs.
        state.phase = "restart"
        state.restart_until_ts = time.time() + 2.5
        state.restart_kind = "penalty"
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
        state.add_event(f"⚠️ Free kick - {fouler.name} fouls {victim.name}")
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
            wall_pos = [wall_center[0] + perp_x * offset,
                        wall_center[1] + perp_z * offset]
            defender.pos = list(wall_pos)
            # Lock target to wall spot so they don't drift during the pause
            defender.target = list(wall_pos)
            # Suppress LLM input until restart ends — they should hold the wall
            defender.last_decision_ts = time.time() + 4.0
            defender.thought = "wall"
            defender.thought_ts = time.time()

    # Award the free kick spot to the victim's team
    state.ball.pos = [spot_x, 0.22, spot_z]
    state.ball.vel = [0.0, 0.0, 0.0]
    state.ball.carrier_id = None
    state.ball.last_kicker_id = None
    state.ball.intended_receiver_id = None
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
        # Add a brief restart pause for non-penalty free kicks too — gives the
        # wall time to set up and prevents defenders from immediately mobbing
        # the taker. Penalty already set restart above; don't overwrite.
        if state.phase != "restart":
            state.phase = "restart"
            # 5s — long enough that the 3-player wall is clearly visible before kick.
            state.restart_until_ts = time.time() + 5.0
            state.restart_kind = "freekick"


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
            state.add_event(f"🚩 Corner - {give_to_name(state, give_to)}")
        else:
            # Last toucher pushed ball over OPPONENT'S end line → GOAL KICK for opponent
            kind = "goalkick"
            give_to = other_team
            # Spot in 6-yard box on the side ball went out
            z_sign = 1 if bz > 0 else -1
            spot = [x_sign * (FIELD_W / 2 - 5.5), z_sign * 5.0]
            state.add_event(f"⚽ Goal kick - {give_to_name(state, give_to)}")
    else:
        # Side line crossed → THROW-IN for the team that didn't last touch
        kind = "throwin"
        give_to = other_team
        # Clamp ball to side line at exit z
        spot = [max(-FIELD_W / 2 + 1, min(FIELD_W / 2 - 1, bx)),
                math.copysign(FIELD_H / 2 - 0.3, bz)]
        state.add_event(f"⚪ Throw-in - {give_to_name(state, give_to)}")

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
        prefer_left = spot[1] < 0
        wing_role = "LW" if prefer_left else "RW"
        wingers = [p for p in candidates if p.role == wing_role]
        if wingers:
            taker = wingers[0]
        else:
            wide = [p for p in candidates if p.role in ("LB", "RB", "AM", "CM")]
            taker = min(wide or candidates,
                        key=lambda p: math.hypot(p.pos[0] - spot[0], p.pos[1] - spot[1]))
        # Teleport directly to the corner spot — the previous "walk to it" approach
        # left the taker stranded with no ball if they didn't arrive in 1.5s.
        taker.pos = list(spot)
        taker.target = list(spot)
    elif kind == "throwin":
        taker = min(candidates, key=lambda p: math.hypot(p.pos[0] - spot[0], p.pos[1] - spot[1]))
        # Always teleport to the touchline — same reason as corners.
        taker.pos = list(spot)
        taker.target = list(spot)
    else:
        if not candidates:
            return
        taker = min(candidates, key=lambda p: math.hypot(p.pos[0] - spot[0], p.pos[1] - spot[1]))
        taker.target = list(spot)

    if taker:
        for p in state.all_players:
            p.has_ball = False
        # Snap the ball to the taker so the LLM context flags this as a set-piece
        # (the corner/freekick prompt only fires when the taker actually has the ball).
        taker.has_ball = True
        state.ball.carrier_id = taker.id
        state.ball.carrier_pickup_ts = time.time()
        state.ball.pos = [spot[0], 0.22, spot[1]]
        state.ball.vel = [0.0, 0.0, 0.0]
        state.possession = give_to
        # Restart pause — gives the player visual time to see the ball get placed,
        # the wall to assemble (free kicks), and runners to crash the box (corners).
        state.phase = "restart"
        # Free kicks: 5s so the 3-player wall is clearly visible
        # Corners: 3s so runners can crash the box
        # Throw-in / goal-kick: 2s, less ceremony
        pause_by_kind = {"freekick": 5.0, "corner": 3.0}
        state.restart_until_ts = time.time() + pause_by_kind.get(kind, 2.0)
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
    return t.get("name", team)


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
        # Calibrated so a top-condition player wears down to ~30 stamina around
        # minute 70-80, matching real-football pacing. sim_dt = real_dt × speed_mult,
        # so coefficients here are "per game-second": sprint loses 0.30/game-sec,
        # jog 0.13/game-sec, recovery +0.50/game-sec.
        if dist > 1.5:
            p.stamina = max(0.0, p.stamina - 0.30 * sim_dt)
        elif dist > 0.4:
            p.stamina = max(0.0, p.stamina - 0.13 * sim_dt)
        else:
            p.stamina = min(100.0, p.stamina + 0.50 * sim_dt)

        # ── Inertia-based velocity model ──
        # Real players accelerate ~3-4 m/s² and brake faster than they accelerate.
        # Sharp turns require slowing down first. We compute a desired velocity
        # toward the target, then move the actual velocity toward it with a hard
        # acceleration cap. This eliminates the "robotic instant-turn" look.
        spd = player_speed(p)

        # Pressure slowdown for the carrier
        if p.has_ball:
            nearest_opp_d = float("inf")
            for opp in state.all_players:
                if opp.team == p.team or opp.role == "GK":
                    continue
                d = math.hypot(opp.pos[0] - p.pos[0], opp.pos[1] - p.pos[1])
                if d < nearest_opp_d:
                    nearest_opp_d = d
            if nearest_opp_d < 2.0:
                spd *= 0.7 + 0.3 * (nearest_opp_d / 2.0)

        # Desired velocity: toward target, magnitude scaled by remaining distance.
        # If close to target (< 0.6m), ramp velocity down so they decelerate into spot.
        if dist > 0.12:
            arrive_factor = min(1.0, dist / 1.2)        # ramp 0→1 within last 1.2m
            desired_vx = (dx / dist) * spd * arrive_factor
            desired_vz = (dz / dist) * spd * arrive_factor
        else:
            desired_vx = 0.0
            desired_vz = 0.0

        # Acceleration cap (m/s²). Brake faster (1.6x) than accelerate — real players
        # decelerate quicker than they speed up. Reverse direction = even faster brake.
        cur_vx, cur_vz = p.vel[0], p.vel[1]
        dvx = desired_vx - cur_vx
        dvz = desired_vz - cur_vz
        dv_mag = math.hypot(dvx, dvz)

        if dv_mag > 1e-4:
            # Detect direction reversal: if desired velocity is opposite current, brake hard
            cur_speed = math.hypot(cur_vx, cur_vz)
            des_speed = math.hypot(desired_vx, desired_vz)
            dot = (cur_vx * desired_vx + cur_vz * desired_vz)
            is_reversing = (cur_speed > 1.5 and des_speed > 0.5 and dot < 0)
            base_accel = 18.0 if is_reversing else (8.0 if des_speed > cur_speed else 13.0)
            max_dv = base_accel * dt
            if dv_mag <= max_dv:
                p.vel[0] = desired_vx
                p.vel[1] = desired_vz
            else:
                k = max_dv / dv_mag
                p.vel[0] = cur_vx + dvx * k
                p.vel[1] = cur_vz + dvz * k

        # Apply velocity, cap at player_speed (safety — desired_v already capped)
        v_mag = math.hypot(p.vel[0], p.vel[1])
        if v_mag > spd:
            p.vel[0] *= spd / v_mag
            p.vel[1] *= spd / v_mag

        p.pos[0] += p.vel[0] * dt
        p.pos[1] += p.vel[1] * dt

        # ── Hard pitch boundary clamp ──
        BOUNDARY_MARGIN = 1.0
        p.pos[0] = max(-FIELD_W / 2 - BOUNDARY_MARGIN,
                       min( FIELD_W / 2 + BOUNDARY_MARGIN, p.pos[0]))
        p.pos[1] = max(-FIELD_H / 2 - BOUNDARY_MARGIN,
                       min( FIELD_H / 2 + BOUNDARY_MARGIN, p.pos[1]))


# ─────────────────────────── Shot resolution ────────────────────────────

def resolve_shot(
    state: GameState,
    shooter: PlayerState,
    aim_z: float | None = None,
    snap: bool = False,
) -> tuple[str, list[float], float, float]:
    """Roll a shot outcome and return (outcome, target_xz, speed, duration_ms).

    Used by BOTH the LLM-driven shoot in `_apply_decision` and the reactive
    auto-shoot. Single source of truth for goal/save/off/post/blocked
    distribution so the per-90 conversion rate is consistent regardless of
    who triggered the shot.

    Args:
        aim_z: where the LLM/AI wanted to put the ball laterally (for "goal"
               outcome, used as the aim point near the post). None = random.
        snap:  True for reactive auto-shots (a touch less accurate, faster
               wind-up, more variance) vs deliberate LLM shots.
    """
    gx = AWAY_GOAL_X if shooter.team == "home" else HOME_GOAL_X
    px, pz = shooter.pos[0], shooter.pos[1]
    shooting = shooter.stats.get("shooting", 70) / 100.0
    dist_to_goal = math.hypot(gx - px, pz)
    angle_penalty = min(1.0, abs(pz) / 22.0)

    opp_gk = next((p for p in state.opponents(shooter) if p.role == "GK"), None)
    gk_save = (opp_gk.stats.get("defending", 70) / 100.0) if opp_gk else 0.7

    # Distance bands roughly match real-football conversion curves
    # (xG averages ~0.10/shot league-wide; close-range chances peak ~0.35).
    if dist_to_goal > 30:
        dist_factor = 0.08
    elif dist_to_goal > 22:
        dist_factor = 0.22
    elif dist_to_goal > 16:
        dist_factor = 0.45
    elif dist_to_goal > 10:
        dist_factor = 0.75
    else:
        dist_factor = 1.0

    base = 0.26 if not snap else 0.18   # snap shots convert worse
    p_goal = max(0.02, min(0.28, shooting * base * dist_factor
                                  * (1 - angle_penalty * 0.65)
                                  * (1 - gk_save * 0.85)))

    roll = random.random()
    if roll < p_goal:
        outcome = "goal"
    elif roll < p_goal + (1 - p_goal) * 0.40:
        outcome = "saved"
    elif roll < p_goal + (1 - p_goal) * 0.78:
        outcome = "off"
    elif roll < p_goal + (1 - p_goal) * 0.86:
        outcome = "post"
    else:
        outcome = "blocked"

    if aim_z is None:
        aim_z = random.uniform(-GOAL_HALF_W + 0.4, GOAL_HALF_W - 0.4)
    aim_z = max(-GOAL_HALF_W + 0.4, min(GOAL_HALF_W - 0.4, aim_z))

    if outcome == "goal":
        target = [gx, aim_z + random.uniform(-0.8, 0.8)]
        speed = 25.0 + shooting * 10.0
    elif outcome == "saved":
        gk_z = opp_gk.pos[1] if opp_gk else 0.0
        target = [gx, gk_z + random.uniform(-0.5, 0.5)]
        speed = 22.0 + shooting * 8.0
    elif outcome == "off":
        sign = random.choice([-1, 1])
        target = [gx, sign * (GOAL_HALF_W + random.uniform(0.5, 2.5))]
        speed = 22.0 + shooting * 8.0
    elif outcome == "post":
        sign = random.choice([-1, 1])
        target = [gx, sign * (GOAL_HALF_W - 0.05)]
        speed = 26.0 + shooting * 8.0
    else:  # blocked — shot stuffed by a defender's body
        dir_x = 1 if shooter.team == "home" else -1
        target = [px + dir_x * 4.0, pz + random.uniform(-2, 2)]
        speed = 14.0 + shooting * 4.0

    base_dur = 320.0 if snap else 380.0
    dur_ms = base_dur + min(220.0, max(0, dist_to_goal - 6.0) * 8.0)
    return outcome, target, speed, dur_ms


# ─────────────────────────── Player-vs-player separation ────────────────

def _separate_players(state: GameState, dt: float) -> None:
    """Apply soft repulsion so two players never occupy the same spot.

    Pairwise O(n²) is fine for 22 players. The push is symmetric (both move),
    capped per-tick so it never replaces real motion. Carriers and players in
    a kick charge are treated as "anchored" — opponents move around them
    instead of pushing them off-spot.
    """
    players = state.all_players
    n = len(players)
    radius = PLAYER_SEPARATION_RADIUS
    radius_sq = radius * radius
    for i in range(n):
        a = players[i]
        if a.red_card:
            continue
        for j in range(i + 1, n):
            b = players[j]
            if b.red_card:
                continue
            dx = a.pos[0] - b.pos[0]
            dz = a.pos[1] - b.pos[1]
            dsq = dx * dx + dz * dz
            if dsq >= radius_sq or dsq < 1e-6:
                continue
            d = math.sqrt(dsq)
            # Linear push that goes to zero at radius and PLAYER_SEPARATION_FORCE
            # at full overlap.
            push = PLAYER_SEPARATION_FORCE * (1.0 - d / radius) * dt
            nx = dx / d
            nz = dz / d
            a_anchored = a.charging_action or a.has_ball
            b_anchored = b.charging_action or b.has_ball
            if a_anchored and not b_anchored:
                # Only b moves — and a bit further so b actually clears.
                b.pos[0] -= nx * push * 2.0
                b.pos[1] -= nz * push * 2.0
            elif b_anchored and not a_anchored:
                a.pos[0] += nx * push * 2.0
                a.pos[1] += nz * push * 2.0
            else:
                # Both move equally.
                a.pos[0] += nx * push
                a.pos[1] += nz * push
                b.pos[0] -= nx * push
                b.pos[1] -= nz * push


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
                        "receiver_name": receiver.name,
                    }
                    spot_x, spot_z = receiver.pos[0], receiver.pos[1]
                    award_offside_freekick(state, p.team, spot_x, spot_z)
                    state.add_event(f"⚠️ Offside - {receiver.name}")
                    log.info("OFFSIDE: %s tried to pass to %s (offside)",
                             p.name, receiver.name)
                    _clear_charge(p)
                    continue

            # Hand off the intended receiver so reactive routing can guide them.
            intended_receiver = (
                p.charging_target_player_id
                if p.charging_action == "pass" else None
            )
            kick_ball(state, p, target, speed=p.charging_speed,
                       intended_receiver_id=intended_receiver)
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
            and not carrier.red_card
            and now - carrier.last_dribble_check_ts > 1.2):
        # Find nearest opponent — red-carded players are off the field, skip.
        challenger = None
        challenger_d = float("inf")
        for opp in state.opponents(carrier):
            if opp.role == "GK" or opp.red_card:
                continue
            d = math.hypot(opp.pos[0] - carrier.pos[0], opp.pos[1] - carrier.pos[1])
            if d < challenger_d:
                challenger_d = d
                challenger = opp
        # Don't let the SAME challenger spam tackles either — apply the cooldown
        # symmetrically. Stops a defender chasing a loose ball from re-tackling
        # the same carrier within 1.2s of pick-up.
        if challenger and now - challenger.last_dribble_check_ts < 1.2:
            challenger = None
        if challenger and challenger_d < 1.2:
            carrier.last_dribble_check_ts = now
            challenger.last_dribble_check_ts = now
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
                    state.add_event(f"⚠️ {challenger.name} dispossesses {carrier.name}!")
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
    # The named pass-receiver always gets routed first — they were already
    # running into space when the kicker chose them; we don't want a different
    # teammate beating them to "their" ball.
    if ball_loose:
        # Predict ball position ~0.35s ahead, clamp to field.
        predict_x = bx + state.ball.vel[0] * 0.35
        predict_z = bz + state.ball.vel[2] * 0.35
        predict_x = max(-FIELD_W / 2 + 2, min(FIELD_W / 2 - 2, predict_x))
        predict_z = max(-FIELD_H / 2 + 2, min(FIELD_H / 2 - 2, predict_z))

        # Named receiver — route them, claim them as the team's intercept slot.
        receiver = state.player_by_id(state.ball.intended_receiver_id)
        receiver_team_claimed: str | None = None
        if (receiver and not receiver.red_card and not receiver.charging_action
                and receiver.role != "GK"):
            d_recv = math.hypot(receiver.pos[0] - bx, receiver.pos[1] - bz)
            if d_recv < INTERCEPT_MAX_DIST + 6.0:   # generous range for the named receiver
                receiver.target = [predict_x, predict_z]
                receiver.reactive_override = "intercept"
                receiver.action = "chase"
                receiver_team_claimed = receiver.team

        for team in ("home", "away"):
            teammates = [q for q in state.all_players
                          if q.team == team and q.role != "GK" and not q.red_card]
            # Exclude the last kicker briefly (so they don't immediately re-pick up their own kick)
            if state.ball.last_kicker_id is not None:
                teammates = [q for q in teammates if q.id != state.ball.last_kicker_id]
            # If we already routed the named receiver for this team, skip — don't
            # double-assign two teammates to the same ball.
            if team == receiver_team_claimed:
                continue
            if not teammates:
                continue
            nearest, d = _nearest_to(bx, bz, teammates)
            if nearest and d < INTERCEPT_MAX_DIST and not nearest.charging_action:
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
                if opp.role == "GK" or opp.red_card:
                    continue
                # In front of me (toward goal) and within cone radius
                forward = (opp.pos[0] - carrier.pos[0]) * dir_x
                lateral = abs(opp.pos[1] - carrier.pos[1])
                if 0 < forward < dist_to_goal and lateral < AUTO_SHOOT_CLEAR_CONE:
                    threat = True
                    break
            if not threat:
                # Snap-shot uses the same outcome roll as deliberate LLM shoots
                # so conversion rate stays realistic regardless of who triggered it.
                shooting = carrier.stats.get("shooting", 70) / 100.0
                preferred_z = random.uniform(-2.0, 2.0) * (1.0 - shooting)
                outcome, target, speed, dur_ms = resolve_shot(
                    state, carrier, aim_z=preferred_z, snap=True
                )
                start_kick_charge(state, carrier, "shoot", target, speed, dur_ms)
                state.ball.shot_outcome = outcome
                state.ball.shot_player_name = carrier.name
                carrier.reactive_override = "auto_shoot"
                carrier.action = "shoot"
                state.add_event(f"{carrier.name} seizes the chance and shoots!")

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
                    if not o.red_card
                    and math.hypot(o.pos[0] - carrier.pos[0], o.pos[1] - carrier.pos[1]) < AUTO_PASS_RADIUS]
        if pressers and held_for > AUTO_PASS_HOLD_MIN and not in_grace:
            dir_x = 1 if carrier.team == "home" else -1
            best_mate = None
            best_score = -1e9
            for mate in state.teammates(carrier):
                if mate.role == "GK" or mate.charging_action or mate.red_card:
                    continue
                advance = (mate.pos[0] - carrier.pos[0]) * dir_x
                d = math.hypot(mate.pos[0] - carrier.pos[0], mate.pos[1] - carrier.pos[1])
                # Tight short-pass band only (under-pressure passes are short-and-quick).
                if d < 3.0 or d > 14.0 or advance < -1.0:
                    continue
                _, opp_d = _nearest(mate, state.opponents(carrier))
                # Bell-shaped distance preference centered at 7m — quick lay-off range.
                dist_pref = -((d - 7.0) ** 2) / 8.0
                score = opp_d * 1.5 + min(advance, 8) * 0.3 + dist_pref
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
                state.add_event(f"{carrier.name} quick pass to {best_mate.name}")

    # ── Rule 4: CLOSE DOWN — defenders mark the carrier when they're the nearest opponent ──
    if carrier and not carrier.charging_action:
        opps = [o for o in state.opponents(carrier) if not o.red_card]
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

    # ── Rule 6: SHORT-PASS SUPPORT ──
    # Pull the 2 nearest non-GK teammates of the carrier into a 7-9m support
    # orbit so the carrier actually has short pass options. Without this the
    # base formation spaces players ~14-22m apart and every pass becomes a
    # mid-to-long ball.
    if carrier and not carrier.charging_action:
        mates = [m for m in state.teammates(carrier)
                 if m.role != "GK" and not m.red_card and not m.charging_action]
        # Sort by current distance to carrier; closest 2 become support runners.
        mates.sort(key=lambda m: math.hypot(
            m.pos[0] - carrier.pos[0], m.pos[1] - carrier.pos[1]))
        for i, m in enumerate(mates[:2]):
            d = math.hypot(m.pos[0] - carrier.pos[0], m.pos[1] - carrier.pos[1])
            # Already in the sweet spot — leave alone.
            if 5.5 <= d <= 9.5:
                continue
            # Don't override an active shoot/pass intent.
            intent_action = (m.last_intent or {}).get("action", "")
            if intent_action in ("shoot", "pass", "through_pass", "cross", "long_ball"):
                continue
            # Place support spot ~8m from carrier, biased to the player's natural side
            # (above/below carrier in z), with a forward push for attackers.
            dir_x = 1 if carrier.team == "home" else -1
            offset_z = 4.5 if (i == 0) else -4.5  # one each side of carrier
            role_fwd = {"FW": 4.0, "LW": 3.5, "RW": 3.5, "AM": 2.5,
                        "CM": 0.5, "DM": -1.0, "MF": 1.0,
                        "LB": -1.5, "RB": -1.5, "CB": -2.5}.get(m.role, 0.5)
            tx = carrier.pos[0] + dir_x * role_fwd
            tz = carrier.pos[1] + offset_z
            # Clamp to pitch
            tx = max(-FIELD_W / 2 + 2, min(FIELD_W / 2 - 2, tx))
            tz = max(-FIELD_H / 2 + 2, min(FIELD_H / 2 - 2, tz))
            m.target = [tx, tz]
            m.reactive_override = "support"


def _check_possession(state: GameState) -> None:
    b = state.ball
    if b.carrier_id is not None or b.ignore_ms > 0:
        return
    if b.pos[1] > 1.8:      # ball too high
        return

    bx, bz = b.pos[0], b.pos[2]
    best, best_d = None, float("inf")
    for p in state.all_players:
        if p.red_card:
            continue   # off the field, can't pick up the ball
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
        b.intended_receiver_id = None   # pass landed (or got intercepted)
        best.has_ball = True
        state.possession = best.team

        # ── SHOT RESOLUTION ──
        # If pickup is by the opposing GK and an outcome is pending, log it.
        if b.shot_outcome and best.role == "GK" and best.team != (
            "home" if state.player_by_id(b.last_kicker_id) and
            state.player_by_id(b.last_kicker_id).team == "home" else "away"
        ):
            outcome_msg = {
                "saved": f"⚽ {b.shot_player_name or '?'} sees the keeper pull off a great save!",
                "blocked": f"⚽ {b.shot_player_name or '?'} sees the shot blocked!",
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
              target_xz: list[float], speed: float = 20.0,
              intended_receiver_id: int | None = None) -> None:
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
    b.intended_receiver_id = intended_receiver_id
    # Clear set-piece hint — once the ball has been kicked, the next phase is open play.
    state.restart_kind = None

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
    """Return goal event dict if ball entered a goal, else None.

    Goal window is the narrow band 0–2.5m past the goal line. A ball that flew
    over the bar then descended deeper than that must NOT count as a goal even
    if it momentarily satisfies all the post/bar conditions on the way down.
    """
    b = state.ball
    bx, by, bz = b.pos

    # Away goal — home team scores
    if (AWAY_GOAL_X < bx < AWAY_GOAL_X + 2.5
            and abs(bz) < GOAL_HALF_W and 0 < by < GOAL_H):
        scorer = state.player_by_id(b.last_kicker_id)
        state.score[0] += 1
        _reset_after_goal(state, "away")
        return {
            "type": "goal", "team": "home",
            "player": scorer.name if scorer else "?",
            "score": list(state.score),
        }

    # Home goal — away team scores
    if (HOME_GOAL_X - 2.5 < bx < HOME_GOAL_X
            and abs(bz) < GOAL_HALF_W and 0 < by < GOAL_H):
        scorer = state.player_by_id(b.last_kicker_id)
        state.score[1] += 1
        _reset_after_goal(state, "home")
        return {
            "type": "goal", "team": "away",
            "player": scorer.name if scorer else "?",
            "score": list(state.score),
        }

    return None


def _reset_after_goal(state: GameState, kickoff_team: str) -> None:
    state.phase = "kickoff"
    state.ball.pos = [0.0, 0.22, 0.0]
    state.ball.vel = [0.0, 0.0, 0.0]
    state.ball.carrier_id = None
    state.ball.carrier_pickup_ts = time.time()  # reset hold-timer
    state.ball.last_kicker_id = None
    state.ball.intended_receiver_id = None
    state.ball.shot_outcome = None
    state.ball.shot_player_name = None
    state.ball.ignore_ms = 0.0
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
