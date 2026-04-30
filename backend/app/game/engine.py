"""Game loop: physics + LLM decisions + WebSocket broadcast."""
from __future__ import annotations
import asyncio
import logging
import time
from .state import GameState, PlayerState, BallState, FIELD_W, FIELD_H, attack_dir
from .physics import update_physics, check_goal, _reset_after_goal
from .llm_agent import run_decision_round, run_celebration_round, run_commentary
from .ws_manager import manager

log = logging.getLogger(__name__)

TICK_S = 0.05          # 20 Hz physics tick — smoother movement, finer collisions
BROADCAST_EVERY = 2    # broadcast every 2 ticks → 10 Hz to frontend
LLM_CHECK_EVERY = 10   # run LLM scheduler every 10 ticks → every 0.5s (unchanged wall-clock)
CELEBRATION_SECONDS = 9.0
COMMENTARY_OBSERVE_EVERY = 7.0   # wall-clock seconds between idle "observation" lines


async def _fire_commentary(match_id: str, state: GameState, kind: str, hint: str | None = None) -> None:
    """Fire-and-forget: generate one commentary line and broadcast it."""
    try:
        text = await run_commentary(state, kind=kind, hint=hint)
    except Exception as e:
        log.warning("Commentary fire failed: %s", e)
        return
    if not text:
        return
    state.last_commentary_ts = time.time()
    await manager.broadcast(match_id, {
        "type": "commentary",
        "text": text,
        "kind": kind,
        "game_time": round(state.game_time, 1),
        "ts": time.time(),
    })

games: dict[str, GameState] = {}
running_tasks: dict[str, asyncio.Task] = {}


async def stop_game(match_id: str) -> bool:
    """Cancel a running game loop and clean up its state. Idempotent."""
    state = games.get(match_id)
    if state is not None:
        state.phase = "finished"  # makes the loop exit on its next tick
    task = running_tasks.pop(match_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
    games.pop(match_id, None)
    try:
        await manager.close_all(match_id)
    except Exception:
        pass
    return True


async def stop_all_games() -> None:
    """Stop every game currently tracked. Used when a new match starts."""
    for mid in list(running_tasks.keys()) + list(games.keys()):
        await stop_game(mid)

_FORMATIONS: dict[str, list[list[float]]] = {
    "4-3-3": [
        [-47, 0], [-32, -22], [-30, -7], [-30, 7], [-32, 22],
        [-12, -14], [-10, 0], [-12, 14],
        [10, -18], [16, 0], [10, 18],
    ],
    "4-4-2": [
        [-47, 0], [-32, -22], [-30, -7], [-30, 7], [-32, 22],
        [-14, -22], [-12, -7], [-12, 7], [-14, 22],
        [14, -7], [14, 7],
    ],
    "5-3-2": [
        [-47, 0], [-34, -24], [-32, -12], [-30, 0], [-32, 12], [-34, 24],
        [-12, -14], [-10, 0], [-12, 14],
        [12, -7], [12, 7],
    ],
    "4-2-3-1": [
        [-47, 0], [-32, -22], [-30, -7], [-30, 7], [-32, 22],
        [-18, -9], [-18, 9],
        [-4, -20], [0, 0], [-4, 20],
        [18, 0],
    ],
}
_ROLES = ["GK", "CB", "CB", "LB", "RB", "DM", "CM", "CM", "LW", "RW", "FW"]

# How far each role can roam from base_pos (formation discipline).
# Forwards roam most; CBs least (must hold defensive shape).
_ROLE_DEVIATION = {
    "GK":  6.0,
    "CB": 16.0, "LB": 22.0, "RB": 22.0,
    "DM": 22.0, "CM": 26.0, "AM": 30.0,
    "LW": 32.0, "RW": 32.0, "FW": 35.0, "MF": 26.0,
}


def _formation_positions(name: str, is_home: bool) -> list[list[float]]:
    base = _FORMATIONS.get(name, _FORMATIONS["4-3-3"])
    if is_home:
        return [list(p) for p in base]
    return [[-p[0], p[1]] for p in base]


def build_game(
    match_id: str,
    home_team: dict,
    away_team: dict,
    home_players: list[dict],
    away_players: list[dict],
    home_formation: str = "4-3-3",
    away_formation: str = "4-4-2",
) -> GameState:
    home_pos = _formation_positions(home_formation, True)
    away_pos = _formation_positions(away_formation, False)

    def make(p: dict, i: int, team: str, positions: list[list[float]]) -> PlayerState:
        role = _ROLES[i] if i < len(_ROLES) else "MF"
        pos = positions[i] if i < len(positions) else [0.0, 0.0]
        return PlayerState(
            id=p["id"],
            name=p["full_name"],
            name_zh=p.get("name_zh") or p["full_name"],
            team=team,
            position=p.get("position", "MF"),
            jersey_number=int(p.get("jersey_number") or i + 1),
            stats={
                "pace": int(p.get("pace") or 70),
                "shooting": int(p.get("shooting") or 70),
                "passing": int(p.get("passing") or 70),
                "dribbling": int(p.get("dribbling") or 70),
                "defending": int(p.get("defending") or 70),
                "physical": int(p.get("physical") or 70),
            },
            role=role,
            pos=[float(pos[0]), float(pos[1])],
            target=[float(pos[0]), float(pos[1])],
            base_pos=[float(pos[0]), float(pos[1])],
            deviation_limit=_ROLE_DEVIATION.get(role, 25.0),
        )

    home_ps = [make(p, i, "home", home_pos) for i, p in enumerate(home_players[:11])]
    away_ps = [make(p, i, "away", away_pos) for i, p in enumerate(away_players[:11])]

    # Populate the realistic-probability profile for every player up-front.
    # Once we have a scraper, this is the only place we'd swap in real data.
    from .probability import derive_stats_real
    for ps in home_ps + away_ps:
        ps.stats_real = derive_stats_real(ps.stats, ps.role)

    ball = BallState()
    kickoff_player = next(
        (p for p in home_ps if p.role in ("CM", "FW", "AM")), home_ps[6] if len(home_ps) > 6 else home_ps[0]
    )
    ball.carrier_id = kickoff_player.id
    ball.carrier_pickup_ts = time.time()  # initialize hold-timer
    kickoff_player.has_ball = True

    # Stagger first-decision times so 22 players don't all hit LLM at once.
    # Each player's last_decision_ts is back-dated by a random fraction of their
    # interval, so they become "due" at different moments in the first cycle.
    import random as _r
    from .llm_agent import (
        BALL_CARRIER_INTERVAL, OTHER_PLAYER_INTERVAL, assign_player_channels,
    )
    now = time.time()
    for p in home_ps + away_ps:
        if p.role == "GK":
            continue
        interval = BALL_CARRIER_INTERVAL if p.has_ball else OTHER_PLAYER_INTERVAL
        # Map id-based hash to a deterministic but spread-out offset in [0, interval)
        offset = (p.id * 0.6180339887) % 1.0  # golden-ratio scrambling for even spread
        p.last_decision_ts = now - offset * interval

    # Bind each player to a fixed (provider, key) channel so concurrent decisions
    # never queue on the same key. Stable for the rest of the match.
    assign_player_channels([p.id for p in home_ps + away_ps])

    return GameState(
        match_id=match_id,
        home_team=home_team,
        away_team=away_team,
        home_players=home_ps,
        away_players=away_ps,
        ball=ball,
        possession="home",
    )


def _state_snapshot(state: GameState) -> dict:
    """Build a state frame. Heavy per-LLM-call fields (observation, llm_response,
    stats) are only included when they've changed since the last snapshot —
    saves ~90% of WebSocket bandwidth. Frontend keeps previous values when null.
    """
    now = time.time()
    players_out = []
    # Lazy-init per-match broadcast tracking
    if not hasattr(state, "_broadcast_obs_ts"):
        state._broadcast_obs_ts = {}   # player_id -> last-broadcast observation_ts
    for p in state.all_players:
        # Only include LLM observation/response when they've been refreshed
        # since we last sent them to clients.
        last_sent_ts = state._broadcast_obs_ts.get(p.id, 0.0)
        obs_changed = p.last_observation_ts > last_sent_ts
        observation = p.last_observation if obs_changed else None
        llm_response = p.last_llm_response if obs_changed else None
        llm_latency_ms = round(p.last_llm_latency_ms, 0) if (obs_changed and p.last_llm_latency_ms) else None
        if obs_changed:
            state._broadcast_obs_ts[p.id] = p.last_observation_ts

        players_out.append({
            "id": p.id,
            "pos": [round(p.pos[0], 2), round(p.pos[1], 2)],
            "target": [round(p.target[0], 2), round(p.target[1], 2)],
            "has_ball": p.has_ball,
            "action": p.action,
            "team": p.team,
            "role": p.role,
            "name": p.name,
            "jersey_number": p.jersey_number,
            "decision_source": p.decision_source,
            "thought": p.thought if (now - p.thought_ts) < 6.0 else None,
            "celebration_action": p.celebration_action,
            "celebration_shout": p.celebration_shout,
            "celebration_emotion": p.celebration_emotion,
            "intent": p.last_intent,
            "observation": observation,
            "observation_age_s": round(now - p.last_observation_ts, 1) if p.last_observation_ts else None,
            "llm_response": llm_response,
            "llm_latency_ms": llm_latency_ms,
            "charging_action": p.charging_action,
            "charging_progress": (
                min(1.0, (now * 1000 - p.charging_start_ts * 1000) / p.charging_duration_ms)
                if p.charging_action else 0.0
            ),
            "reactive_override": p.reactive_override,
            # stats don't change during a match — send only on first snapshot
            "stats": p.stats if obs_changed else None,
            "position": p.position,
            "stamina": round(p.stamina, 0),
            "yellow_cards": p.yellow_cards,
            "red_card": p.red_card,
            "fouls": p.fouls,
        })
    return {
        "type": "state",
        "match_id": state.match_id,
        "game_time": round(state.game_time, 1),
        "score": list(state.score),
        "phase": state.phase,
        "possession": state.possession,
        "is_second_half": state.is_second_half,
        "stoppage_first_half": round(state.stoppage_first_half, 1),
        "stoppage_second_half": round(state.stoppage_second_half, 1),
        "restart_kind": state.restart_kind if state.phase == "restart" else None,
        "ball": {
            "pos": [round(v, 3) for v in state.ball.pos],
            "vel": [round(v, 2) for v in state.ball.vel],
            "carrier_id": state.ball.carrier_id,
        },
        "players": players_out,
        "recent_events": [
            {"ts": ev.ts, "text": ev.text} for ev in state.recent_events[-12:]
        ],
        # Show offside line for ~3s after an offside is called
        "offside_line": (
            state.last_offside if state.last_offside
            and (time.time() - state.last_offside["ts"]) < 3.0
            else None
        ),
        "stats": {
            "shots":   [state.home_shots, state.away_shots],
            "corners": [state.home_corners, state.away_corners],
            "fouls":   [state.home_fouls, state.away_fouls],
            "pass_count": [state.home_pass_count, state.away_pass_count],
        },
    }


def _maybe_substitute(state: GameState, team: str) -> None:
    """Swap the most-tired outfield player with a fresh bench player."""
    bench = state.home_bench if team == "home" else state.away_bench
    used = state.home_subs_used if team == "home" else state.away_subs_used
    if not bench or used >= 3:
        return
    on_field = state.home_players if team == "home" else state.away_players
    # Tired candidate: lowest stamina among non-GK, non-red-card players
    candidates = [p for p in on_field if p.role != "GK" and not p.red_card]
    if not candidates:
        return
    out = min(candidates, key=lambda p: p.stamina)
    if out.stamina > 60:
        return  # nobody tired enough — skip

    # Pick bench player with similar role
    bench_candidates = sorted(bench, key=lambda b: abs(
        (b.get("overall") or 70) - 70
    ))
    if not bench_candidates:
        return
    new_data = bench_candidates[0]
    bench.remove(new_data)

    # Build new PlayerState, take over the slot
    from .llm_agent import PLAYER_CHANNEL
    new_p = PlayerState(
        id=new_data["id"],
        name=new_data["full_name"],
        name_zh=new_data.get("name_zh") or new_data["full_name"],
        team=team,
        position=new_data.get("position", "MF"),
        jersey_number=int(new_data.get("jersey_number") or out.jersey_number),
        stats={k: int(new_data.get(k) or 75) for k in
               ("pace", "shooting", "passing", "dribbling", "defending", "physical")},
        role=out.role,
        pos=list(out.pos),
        target=list(out.target),
        base_pos=list(out.base_pos),
        deviation_limit=out.deviation_limit,
    )
    new_p.last_decision_ts = 0.0  # immediately think
    # Replace in roster list
    if team == "home":
        idx = state.home_players.index(out)
        state.home_players[idx] = new_p
        state.home_subs_used += 1
    else:
        idx = state.away_players.index(out)
        state.away_players[idx] = new_p
        state.away_subs_used += 1
    # Inherit channel
    if out.id in PLAYER_CHANNEL:
        PLAYER_CHANNEL[new_p.id] = PLAYER_CHANNEL.pop(out.id)
    # Add stoppage time for the sub
    if state.is_second_half:
        state.stoppage_second_half += 30.0
    else:
        state.stoppage_first_half += 30.0
    state.add_event(f"⇄ Substitution: {new_p.name} ← {out.name} (stamina {int(out.stamina)})")


async def _handle_goal(state: GameState, match_id: str, goal_ev: dict) -> None:
    """Pause the game, broadcast, fire 22 celebration LLM calls, wait, then restart."""
    state.phase = "celebration"
    # ── STOPPAGE TIME ── 60s added per goal (in-game)
    if state.is_second_half:
        state.stoppage_second_half += 60.0
    else:
        state.stoppage_first_half += 60.0
    await manager.broadcast(match_id, {"type": "event", "event": goal_ev})
    # Broadcast the paused state so frontend can start the replay / camera work
    await manager.broadcast(match_id, _state_snapshot(state))

    scorer = goal_ev.get("player", "?")
    team = goal_ev.get("team", "home")

    # Fire celebration round as a background task so we can keep broadcasting state
    # while LLM responses trickle in.
    async def _celebrate() -> None:
        try:
            await run_celebration_round(state, team, scorer)
        except Exception as e:
            log.warning("Celebration round error: %s", e)

    celeb_task = asyncio.create_task(_celebrate())

    # During the celebration window, keep broadcasting state so frontend stays live
    waited = 0.0
    while waited < CELEBRATION_SECONDS:
        await asyncio.sleep(0.4)
        await manager.broadcast(match_id, _state_snapshot(state))
        waited += 0.4

    # Make sure celebration task finishes (or give it a chance to)
    if not celeb_task.done():
        try:
            await asyncio.wait_for(celeb_task, timeout=3.0)
        except asyncio.TimeoutError:
            pass

    state.clear_celebrations()
    state.phase = "playing"


async def run_game(match_id: str) -> None:
    state = games.get(match_id)
    if state is None:
        return

    state.phase = "playing"
    tick_n = 0

    log.info("Game %s started", match_id)

    try:
        while state.phase != "finished":
            t0 = time.monotonic()

            if state.phase == "celebration":
                # Celebration is driven by _handle_goal; just wait.
                await asyncio.sleep(TICK_S)
                continue
            if state.phase == "restart":
                # Set-piece pause — players can move but no charges fire.
                if time.time() >= state.restart_until_ts:
                    state.phase = "playing"
                    # NOTE: don't clear restart_kind here — let kick_ball() clear it
                    # when the taker actually kicks. Otherwise the LLM context loses
                    # the set-piece hint exactly as the taker is about to decide.
                else:
                    # Still broadcast state so frontend sees players moving toward set-piece spots
                    if tick_n % BROADCAST_EVERY == 0:
                        await manager.broadcast(match_id, _state_snapshot(state))
                    tick_n += 1
                    await asyncio.sleep(TICK_S)
                    continue
            if state.phase not in ("playing", "kickoff"):
                await asyncio.sleep(TICK_S)
                continue

            state.game_time += TICK_S * state.speed_mult

            update_physics(state, TICK_S)

            goal_ev = check_goal(state)
            if goal_ev:
                state.add_event(
                    f"⚽ {goal_ev.get('player','?')} scores! {goal_ev['score'][0]}:{goal_ev['score'][1]}"
                )
                # Fire goal commentary (won't block the goal-handling pipeline)
                asyncio.create_task(_fire_commentary(
                    match_id, state, "goal",
                    hint=f"{goal_ev.get('player','?')} scores, {goal_ev['score'][0]}:{goal_ev['score'][1]}"
                ))
                await _handle_goal(state, match_id, goal_ev)
                tick_n += 1
                continue

            # Periodic observation commentary — every ~7s wall clock when nothing
            # else has triggered one recently.
            now_wall = time.time()
            if (state.phase == "playing"
                    and now_wall - state.last_commentary_ts > COMMENTARY_OBSERVE_EVERY):
                state.last_commentary_ts = now_wall  # claim the slot before fire to dedupe
                asyncio.create_task(_fire_commentary(match_id, state, "observe"))

            # Set-piece commentary — fire once when phase enters restart
            if state.phase == "restart" and state.restart_kind:
                last_kind = getattr(state, "_last_announced_kind", None)
                if last_kind != state.restart_kind:
                    state._last_announced_kind = state.restart_kind
                    kind_map = {"corner": "corner", "freekick": "freekick",
                                "throwin": "throwin", "goalkick": "goalkick"}
                    asyncio.create_task(_fire_commentary(
                        match_id, state, kind_map.get(state.restart_kind, "observe"),
                    ))
            elif state.phase != "restart":
                state._last_announced_kind = None

            # ── Substitutions: from minute 60, every 10 min, swap most tired
            #    outfield player on each team with a bench player, max 3 per team
            cur_minute = int(state.game_time // 60)
            if (cur_minute >= 60 and cur_minute > state.last_sub_check_minute
                    and (cur_minute - state.last_sub_check_minute) >= 10):
                state.last_sub_check_minute = cur_minute
                _maybe_substitute(state, "home")
                _maybe_substitute(state, "away")

            # Halftime — fires once at 45 min + first-half stoppage
            half_end_at = 45 * 60 + state.stoppage_first_half
            if (not state.is_second_half
                    and state.game_time >= half_end_at
                    and state.game_time < half_end_at + TICK_S * state.speed_mult + 1):
                state.phase = "halftime"
                stoppage_min = round(state.stoppage_first_half / 60, 1)
                await manager.broadcast(match_id, {
                    "type": "event",
                    "event": {"type": "halftime",
                              "detail": f"Half time (+{stoppage_min} min stoppage)"},
                })
                state.add_event(f"📋 Half time (+{stoppage_min} min stoppage)")
                await asyncio.sleep(3.0)
                _reset_after_goal(state, "away")
                state.is_second_half = True
                # Restore stamina partially over halftime break
                for p in state.all_players:
                    p.stamina = min(100.0, p.stamina + 30.0)
                state.phase = "playing"

            # Full time — fires at 90 + total stoppage
            full_end_at = 90 * 60 + state.stoppage_first_half + state.stoppage_second_half
            if state.game_time >= full_end_at:
                state.phase = "finished"
                stoppage_min = round((state.stoppage_first_half + state.stoppage_second_half) / 60, 1)
                await manager.broadcast(match_id, {
                    "type": "event",
                    "event": {
                        "type": "fulltime",
                        "detail": f"Full time {state.score[0]}:{state.score[1]} (+{stoppage_min} min stoppage)",
                        "score": list(state.score),
                    },
                })
                break

            # LLM decisions — non-blocking; run_decision_round fires per-player tasks
            # that update state when each resolves. Rounds do NOT serialize.
            if tick_n % LLM_CHECK_EVERY == 0:
                async def _llm_round():
                    try:
                        await run_decision_round(state)
                    except Exception as e:
                        log.warning("LLM round error: %s", e)
                asyncio.create_task(_llm_round())

            if tick_n % BROADCAST_EVERY == 0:
                await manager.broadcast(match_id, _state_snapshot(state))

            tick_n += 1
            elapsed = time.monotonic() - t0
            sleep_t = max(0.0, TICK_S - elapsed)
            await asyncio.sleep(sleep_t)

    except asyncio.CancelledError:
        log.info("Game %s cancelled", match_id)
        raise
    except Exception as e:
        log.error("Game %s loop error: %s", match_id, e, exc_info=True)
    finally:
        log.info("Game %s finished. Score %s:%s", match_id, state.score[0], state.score[1])
        running_tasks.pop(match_id, None)
