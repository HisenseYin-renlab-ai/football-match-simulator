"""LLM-powered per-agent decision engine.

Design:
- All 22 players get their OWN LLM call (no sampling/priority).
- Ball carrier refreshes intent every ~5s, others every ~15s.
- GKs use a fast rule-based strategy (no LLM — saves tokens, and GK behavior is simple).
- Each round fires due players concurrently, gather with generous 60s timeout.
- LLM failure does NOT fall back to dumb rules — we KEEP the last intent so behavior stays coherent.
- Short-term memory: the last 3 seconds of significant events are passed to every LLM.
- On goal: `run_celebration_round` fires 22 tailored celebration/dejection prompts at once.

Provider selection:
- Active provider is round-robin between the configured backends (Doubao + MiniMax).
- Each backend is a plug-in in `_PROVIDERS`. Add more by appending to the list.
"""
from __future__ import annotations
import asyncio
import itertools
import json
import math
import os
import random
import time
import httpx

from .state import (
    GameState, PlayerState, RecentEvent,
    FIELD_W, FIELD_H, AWAY_GOAL_X, HOME_GOAL_X, GOAL_HALF_W,
    attack_dir, goal_x_for,
)

import logging
log = logging.getLogger(__name__)

# ─────────────────────────── Providers ───────────────────────────────
#
# Volcano Ark Coding Plan — a proxy that fronts multiple LLMs behind one endpoint.
# Measured latency (single request, idle): DeepSeek-V3.2 ~1.6s, MiniMax-M2.7 ~2.3s,
# Doubao-Seed-Code ~2.8s, Kimi-K2.6 ~2.9s. All vastly faster than MiniMax native.
CODING_PLAN_URL = "https://ark.cn-beijing.volces.com/api/coding/v3/chat/completions"
CODING_PLAN_KEYS = [
    k.strip() for k in os.getenv(
        "CODING_PLAN_KEYS",
        "cc51dfb4-3ea1-450f-936e-36a36c4018bd,328dcb04-9ef3-45b4-936b-0021551d54d5",
    ).split(",") if k.strip()
]
# Round-robin index over available coding-plan keys (spreads load across keys).
_cp_key_iter = itertools.cycle(CODING_PLAN_KEYS) if CODING_PLAN_KEYS else None

# MiniMax native (legacy, slow ~12s; kept only as last-resort fallback).
MINIMAX_API_KEY = os.getenv("MINIMAX_API_KEY", "sk-cp-ndG56QLxC_7_AWz24iEBHFCmE8jm0KVY7YamhCl01XMm3hQz-PM35czZB28YMj1R6YsjYmCiVwpzaRx3ZfPQP6HMqxhUrWKWld1i1Zh2BAhDsuqhJW9pueA")
MINIMAX_URL = "https://api.minimaxi.com/v1/text/chatcompletion_v2"
MINIMAX_MODEL = "minimax-m2.7-highspeed"

# Active provider order. Each name maps to a callable in _PROVIDERS.
# Empirically DeepSeek alone is fastest for 22-concurrent bursts (~6.8s total),
# because adding slower providers (Doubao-Code especially, 10s+ under load) drags
# the p90. Others remain registered as fallbacks when DeepSeek fails.
LLM_PROVIDERS = [p.strip() for p in os.getenv(
    "LLM_PROVIDERS", "deepseek,minimax-cp"
).split(",") if p.strip()]

# Decision intervals (wall-clock seconds between LLM refreshes for each player).
BALL_CARRIER_INTERVAL = 1.0     # carrier rethinks every second — match real-game tempo
OTHER_PLAYER_INTERVAL = 2.0     # outfield players reassess every 2s — high LLM density
CONCURRENCY_LIMIT = 22          # fire all 22 players in parallel when needed

_http_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=60.0),
            limits=httpx.Limits(max_connections=30, max_keepalive_connections=12),
        )
    return _http_client


# Per-team style prefixes — prepended to SYSTEM_PROMPT based on team identity.
# Adds tactical character so Spain plays differently from the Netherlands.
TEAM_STYLES = {
    "Spain":       "Team style: tiki-taka short-passing, keep possession at all costs, avoid long balls. Recycle the ball through Iniesta/Xavi.",
    "Netherlands": "Team style: 4-3-3 counter-attacking, wing breaks (Robben cuts inside, Janmaat overlaps), quick vertical through-balls to van Persie.",
}


def _team_style_prefix(player: PlayerState, state: GameState) -> str:
    team = state.home_team if player.team == "home" else state.away_team
    name = team.get("name", "")
    return TEAM_STYLES.get(name, "")


SYSTEM_PROMPT = """You are the AI brain of a football player. Make tactical decisions based on the current state of the pitch.
Coordinates: x∈[-52.5,52.5] (length 105m); z∈[-34,34] (width 68m). Home goal at x=-52.5, attacks toward +x. Away goal at x=+52.5, attacks toward -x.
Return JSON only: {"action":"<action>","target_pos":[x,z],"target_player":"<name optional>","thought":"max 8 words"}

[Actions WITH the ball] (**default to pass / dribble** — most of the time you keep things simple; do NOT spam long_ball / through_pass / cross)
- pass: short/medium pass to a nearby open teammate (**ideal 6-14m, max 16m**, target_player required) — **default choice, at least 70% of passes should be `pass`**
- dribble: drive forward with the ball (target_pos is 5-15m ahead)
- shoot: shoot on goal (**only when distance to opponent goal < 20m and no defender directly in front**; from > 22m you almost never score, don't waste possession)
- through_pass: through-ball (**only when**: a teammate is making a forward run + space behind the defensive line; target distance ≤ 22m)
- cross: cross into the box (**only when**: you are wide near the byline (|z|>14m, past halfway) AND there are 2+ teammates in the box; otherwise forbidden)
- long_ball: switch of play (**only when**: GK goal kick / long free kick / counter-attack with an unmarked advanced teammate (≥25m); forbidden during normal possession or it will be forced down to a short pass)
- shield: shield the ball (under pressure, move slowly in place, target_pos = current position)

[Actions WITHOUT the ball]
- move: free run (to target_pos)
- position: hold tactical shape (to base position)
- make_run: off-ball forward run (15m+ toward the opponent goal, find space)
- press: high press (sprint toward the nearest opponent)
- tackle: tackle (target_player = opponent)
- mark: man-mark (target_player = opponent)
- recover: track back toward your own goal

[Key points]
- Use the spatial fields: many opponents in front → pass, don't dribble; few opponents → dribble/shoot
- Tactical state sets priority: in attack prefer make_run/dribble/shoot, in defense prefer press/recover/mark
- Don't push your stats: shooting < 70, no long shots; dribbling < 70, no forced 1v1s
- Stamina < 50: reduce sprint/press, prefer position/recover
- target_pos must be a meaningful point further away (don't stand still, don't go back to where you just came from)
- thought: max 8 words, must have some personality"""


CELEBRATION_PROMPT = """You just scored or conceded a goal. In one short line (max 12 words) describe your current action and emotion, plus a short shout.

Return JSON only:
{"action":"<action keyword>","shout":"<shout, max 12 words>","emotion":"<emotion keyword>"}

Action keywords (pick one or invent a closer one): run_to_corner, slide, kiss_badge, arms_up, hug_teammate, kneel, cover_face, hands_on_head, protest, walk_slow
Emotion keywords: joy / furious / stunned / proud / devastated / calm"""


# ─────────────────────────────── Context ────────────────────────────────

def _recent_events_summary(state: GameState, now: float) -> list[str]:
    """Last ~3s of significant events — trimmed to keep prompt small."""
    out: list[str] = []
    for ev in state.recent_events[-5:]:
        if now - ev.ts > 3.5:
            continue
        out.append(ev.text)
    return out[-3:]


def _build_context(player: PlayerState, state: GameState) -> str:
    bx, bz = state.ball.pos[0], state.ball.pos[2]
    px, pz = player.pos
    ball_dist = math.hypot(px - bx, pz - bz)
    carrier = state.player_by_id(state.ball.carrier_id)

    near_mates: list[tuple[float, dict]] = []
    near_opps: list[tuple[float, dict]] = []
    for p in state.all_players:
        if p.id == player.id or p.red_card:
            continue
        d = math.hypot(p.pos[0] - px, p.pos[1] - pz)
        if d > 38:
            continue
        item = {
            "name": p.name,
            "pos": [round(p.pos[0], 1), round(p.pos[1], 1)],
            "role": p.role,
            "has_ball": p.has_ball,
        }
        (near_mates if p.team == player.team else near_opps).append((d, item))

    near_mates.sort(key=lambda x: x[0])
    near_opps.sort(key=lambda x: x[0])

    # ── Spatial / tactical features ──
    dir_x = 1 if player.team == "home" else -1
    own_goal_x = HOME_GOAL_X if player.team == "home" else AWAY_GOAL_X
    opp_goal_x = goal_x_for(player.team)
    dist_to_opp_goal = math.hypot(opp_goal_x - px, pz)
    dist_to_own_goal = math.hypot(own_goal_x - px, pz)

    # Forward cone: opponents within 12m in front (toward attack direction)
    in_front_opps = sum(
        1 for q in state.opponents(player)
        if (q.pos[0] - px) * dir_x > 0
           and (q.pos[0] - px) * dir_x < 12
           and abs(q.pos[1] - pz) < 6
    )
    # Lateral space: any teammate within 4m laterally?
    has_lateral_mate = any(
        abs(q.pos[1] - pz) < 4 and abs(q.pos[0] - px) < 8
        for q in state.teammates(player)
    )

    # Tactical state: who has the ball + how many of MY team are advanced
    if carrier and carrier.team == player.team:
        team_phase = "we_attack"
    elif carrier and carrier.team != player.team:
        team_phase = "we_defend"
    else:
        team_phase = "loose_ball"
    advanced_mates = sum(
        1 for q in state.teammates(player)
        if q.role != "GK" and (q.pos[0] - 0) * dir_x > 15  # past midfield
    )

    ctx = {
        "me": {
            "name": player.name,
            "team": "home" if player.team == "home" else "away",
            "role": player.role,
            "stats": {
                "pace": player.stats.get("pace", 70),
                "shooting": player.stats.get("shooting", 70),
                "passing": player.stats.get("passing", 70),
                "dribbling": player.stats.get("dribbling", 70),
                "defending": player.stats.get("defending", 70),
            },
            "stamina": round(player.stamina),  # 0-100, <50 tired, <25 exhausted
            "pos": [round(px, 1), round(pz, 1)],
            "has_ball": player.has_ball,
            "dist_to_opp_goal": round(dist_to_opp_goal, 1),
            "dist_to_own_goal": round(dist_to_own_goal, 1),
        },
        "ball": {
            "pos": [round(bx, 1), round(bz, 1)],
            "dist_to_me": round(ball_dist, 1),
            "carrier": carrier.name if carrier else "none",
        },
        "nearby_teammates": [x[1] for x in near_mates[:5]],
        "nearby_opponents": [x[1] for x in near_opps[:5]],
        "space": {
            "opponents_in_front_12m": in_front_opps,
            "teammate_alongside": has_lateral_mate,
        },
        "tactics": {
            "phase": team_phase,
            "advanced_teammates": advanced_mates,
            "attack_direction": "+x" if player.team == "home" else "-x",
        },
        "match": {
            "score": f"{state.score[0]}:{state.score[1]}",
            "time": f"{int(state.game_time // 60)}:{int(state.game_time % 60):02d}",
        },
        "recent_events": _recent_events_summary(state, time.time()),
    }

    # ── Set-piece context: tell the taker (and only the taker) how to handle it ──
    if state.restart_kind and player.has_ball:
        ctx["set_piece"] = {
            "type": {
                "corner":    "corner — must use cross to deliver into the box for a header",
                "throwin":   "throw-in — short pass to the nearest teammate",
                "goalkick":  "goal kick — long_ball to an advanced midfielder or winger",
                "freekick":  "free kick — shoot if close, pass to switch play if far",
                "penalty":   "penalty — must shoot, aim target_pos at a goal corner",
            }.get(state.restart_kind, "set_piece"),
        }

    return json.dumps(ctx, ensure_ascii=False, separators=(",", ":"))


def _build_celebration_context(player: PlayerState, state: GameState,
                               scoring_team: str, scorer_name: str) -> str:
    is_scorer = (player.name == scorer_name)
    role = "you" if is_scorer else ("your teammate" if player.team == scoring_team else "your opponent")
    verb = "scored" if player.team == scoring_team else "conceded"
    ctx = {
        "me": {"name": player.name, "role": player.role,
               "team": "home" if player.team == "home" else "away"},
        "event": f"{role} ({scorer_name}) {verb}",
        "is_scorer": is_scorer,
        "score": f"{state.score[0]}:{state.score[1]}",
        "time": f"{int(state.game_time // 60)}min",
    }
    return json.dumps(ctx, ensure_ascii=False, separators=(",", ":"))


# ─────────────────────────────── Provider calls ─────────────────────────

def _parse_json_reply(raw: str) -> dict | None:
    """Forgiving JSON extraction from LLM text output."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()
    if not raw.startswith("{"):
        i = raw.find("{")
        if i >= 0:
            raw = raw[i:]
    try:
        return json.loads(raw)
    except Exception:
        return None


async def _call_coding_plan(model: str, system_prompt: str, user_content: str,
                             key_idx: int | None = None) -> dict | None:
    """Volcano Ark Coding Plan proxy — fast access to multiple LLMs behind one endpoint.
    If key_idx is given, use that specific key (for player→channel routing); otherwise round-robin.
    """
    if not CODING_PLAN_KEYS:
        return None
    if key_idx is not None and 0 <= key_idx < len(CODING_PLAN_KEYS):
        key = CODING_PLAN_KEYS[key_idx]
    elif _cp_key_iter:
        key = next(_cp_key_iter)
    else:
        return None
    try:
        client = _get_client()
        r = await client.post(
            CODING_PLAN_URL,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                "max_tokens": 150,   # JSON decision is ~40-80 tokens; headroom only
                "temperature": 0.8,
            },
        )
        if r.status_code != 200:
            log.warning("CodingPlan(%s) HTTP %s: %s", model, r.status_code, r.text[:180])
            return None
        choices = r.json().get("choices") or []
        if not choices:
            return None
        return _parse_json_reply(choices[0]["message"]["content"])
    except Exception as e:
        log.warning("CodingPlan(%s) failed: %s: %s", model, type(e).__name__, e)
        return None


async def _call_deepseek(sp: str, uc: str, key_idx: int | None = None) -> dict | None:
    return await _call_coding_plan("deepseek-v3.2", sp, uc, key_idx=key_idx)


async def _call_doubao_code(sp: str, uc: str, key_idx: int | None = None) -> dict | None:
    return await _call_coding_plan("doubao-seed-code", sp, uc, key_idx=key_idx)


async def _call_minimax_cp(sp: str, uc: str, key_idx: int | None = None) -> dict | None:
    return await _call_coding_plan("minimax-m2.7", sp, uc, key_idx=key_idx)


async def _call_kimi(sp: str, uc: str, key_idx: int | None = None) -> dict | None:
    return await _call_coding_plan("kimi-k2.6", sp, uc, key_idx=key_idx)


async def _call_glm(sp: str, uc: str, key_idx: int | None = None) -> dict | None:
    return await _call_coding_plan("glm-5.1", sp, uc, key_idx=key_idx)


async def _call_minimax_native(system_prompt: str, user_content: str,
                                 key_idx: int | None = None) -> dict | None:
    """Direct MiniMax API — variable latency (1.5-12s). Single key, key_idx ignored."""
    try:
        client = _get_client()
        r = await client.post(
            MINIMAX_URL,
            headers={"Authorization": f"Bearer {MINIMAX_API_KEY}"},
            json={
                "model": MINIMAX_MODEL,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                "max_tokens": 800,
                "temperature": 0.85,
            },
        )
        r.raise_for_status()
        resp = r.json()
        base = resp.get("base_resp", {})
        if base.get("status_code", 0) != 0:
            return None
        choices = resp.get("choices")
        if not choices:
            return None
        return _parse_json_reply(choices[0]["message"]["content"])
    except Exception as e:
        log.warning("Minimax native call failed: %s: %s", type(e).__name__, e)
        return None


_PROVIDERS = {
    "deepseek":       _call_deepseek,       # fastest ~1.6s via Coding Plan
    "doubao-code":    _call_doubao_code,    # ~2.8s via Coding Plan
    "minimax-cp":     _call_minimax_cp,     # ~2.3s via Coding Plan (vs 12s native)
    "kimi":           _call_kimi,           # ~2.9s via Coding Plan
    "glm":            _call_glm,            # ~8s via Coding Plan (slower; last)
    "minimax":        _call_minimax_native, # ~12s direct, last resort
}
# Round-robin counter across concurrent calls
_provider_rr = itertools.cycle([p for p in LLM_PROVIDERS if p in _PROVIDERS] or list(_PROVIDERS.keys())[:1])

# ── Player → Channel routing ──────────────────────────────────────────────
# Each player gets a fixed (provider, key_idx) channel. 22 players are spread
# across all available channels = providers × keys, so simultaneous decisions
# never queue up on the same key. Reset on game start.
PLAYER_CHANNEL: dict[int, tuple[str, int]] = {}

# Channels available for routing — order matters: we round-robin in this order.
# Adding MiniMax (native) gives 5 lanes total = 22/5 ≈ 4-5 players per lane.
# MiniMax has occasional slow spikes but most calls are 1.5-3s, so net positive.
ROUTING_PROVIDERS = [p.strip() for p in os.getenv(
    "ROUTING_PROVIDERS", "deepseek,doubao-code,minimax"
).split(",") if p.strip()]


def assign_player_channels(player_ids: list[int]) -> None:
    """Bind each player to a (provider, key_idx) channel for the entire match.
    Coding Plan providers get one channel per (provider, key) pair.
    Direct providers (minimax native) get a single channel — they have one key.
    """
    PLAYER_CHANNEL.clear()
    channels: list[tuple[str, int]] = []
    for prov in ROUTING_PROVIDERS:
        if prov not in _PROVIDERS:
            continue
        if prov == "minimax":
            # MiniMax native has a single key — one channel only
            channels.append((prov, 0))
        else:
            # Coding Plan providers — one channel per key
            for k_idx in range(len(CODING_PLAN_KEYS)):
                channels.append((prov, k_idx))
    if not channels:
        return
    for i, pid in enumerate(sorted(player_ids)):
        PLAYER_CHANNEL[pid] = channels[i % len(channels)]
    log.info("Player channels assigned: %d players → %d channels (%s)",
             len(player_ids), len(channels), ", ".join(f"{p}#{k}" for p, k in channels))


async def _call_llm(system_prompt: str, user_content: str,
                     player_id: int | None = None) -> dict | None:
    """If player_id has an assigned channel, use it (no contention).
    Otherwise round-robin across LLM_PROVIDERS as fallback.
    On primary failure, walks the LLM_PROVIDERS list as fallback chain.
    """
    # 1) Try assigned channel first
    if player_id is not None and player_id in PLAYER_CHANNEL:
        prov_name, key_idx = PLAYER_CHANNEL[player_id]
        if prov_name in _PROVIDERS:
            try:
                # Per-player channel calls always pass key_idx explicitly
                result = await _PROVIDERS[prov_name](system_prompt, user_content, key_idx=key_idx)
                if result is not None:
                    return result
            except TypeError:
                # Provider doesn't take key_idx (e.g. minimax native) — fall through
                pass

    # 2) Fallback: round-robin / provider chain
    providers = [p for p in LLM_PROVIDERS if p in _PROVIDERS]
    if not providers:
        return None
    start = next(_provider_rr)
    order = [start] + [p for p in providers if p != start]
    for name in order:
        try:
            result = await _PROVIDERS[name](system_prompt, user_content)
        except TypeError:
            result = await _PROVIDERS[name](system_prompt, user_content)
        if result is not None:
            return result
    return None


# ─────────────────────────────── Rule layer ─────────────────────────────

def _fallback(player: PlayerState, state: GameState) -> dict:
    """Sensible default intent when no LLM reply yet (first few seconds of match)."""
    bx, bz = state.ball.pos[0], state.ball.pos[2]
    if player.has_ball:
        gx = goal_x_for(player.team)
        # If close to goal → shoot; else dribble toward goal
        if abs(gx - player.pos[0]) < 22 and abs(player.pos[1]) < 18:
            return {"action": "shoot", "target_pos": [gx, player.pos[1] * 0.3], "thought": "I'll shoot"}
        tx = player.pos[0] + (gx - player.pos[0]) * 0.3
        tz = player.pos[1] * 0.85
        return {"action": "dribble", "target_pos": [round(tx, 1), round(tz, 1)], "thought": "drive forward"}

    # ── Support-runner: when our side has the ball and I'm a nearby outfield
    #    teammate, drift into the carrier's 8–10m short-pass radius so the
    #    carrier actually has a short option (rather than only 18m+ targets).
    if (state.possession == player.team
            and state.ball.carrier_id is not None
            and player.role != "GK"):
        carrier = state.player_by_id(state.ball.carrier_id)
        if carrier is not None and carrier.id != player.id:
            d_to_carrier = math.hypot(
                carrier.pos[0] - player.pos[0],
                carrier.pos[1] - player.pos[1],
            )
            # Only the 2–3 nearest non-GK teammates should fold in close;
            # otherwise everyone collapses into a knot. Threshold: <18m start
            # already qualifies as "in support range".
            if 4.0 < d_to_carrier < 18.0:
                # Aim for an 8–10m support spot offset to the player's natural side.
                offset_z = 4.5 if player.pos[1] >= carrier.pos[1] else -4.5
                # Forward / lateral mix based on role: forwards push ahead,
                # midfielders go beside, defenders drop slightly behind.
                dir_x = 1 if player.team == "home" else -1
                role_fwd = {"FW": 6.0, "LW": 5.0, "RW": 5.0, "AM": 4.0,
                            "CM": 1.0, "DM": -1.0, "MF": 2.0,
                            "LB": -2.0, "RB": -2.0, "CB": -3.0}.get(player.role, 1.0)
                tx = carrier.pos[0] + dir_x * role_fwd
                tz = carrier.pos[1] + offset_z
                tx, tz = _clamp_to_formation(player, tx, tz)
                return {"action": "position", "target_pos": [round(tx, 1), round(tz, 1)],
                        "thought": "support"}

    # Attacker: advance; defender: stay near base; all: lean toward ball
    tx = player.base_pos[0] + (bx - player.base_pos[0]) * 0.25
    tz = player.base_pos[1] + (bz - player.base_pos[1]) * 0.25
    return {"action": "position", "target_pos": [round(tx, 1), round(tz, 1)], "thought": "hold shape"}


def _gk_decision(player: PlayerState, state: GameState) -> dict:
    # GK has the ball — find an open teammate and pass to them (not random midfield)
    if player.has_ball and not player.charging_action:
        held_for = time.time() - getattr(state.ball, "carrier_pickup_ts", 0.0)
        if held_for > 1.5:
            from .physics import start_kick_charge
            d = attack_dir(player.team)

            # Score each teammate by openness, forward progress, AND distance.
            # Real GKs prefer to roll the ball to a CB 8-15m away rather than
            # punting 35m every time. Quadratic distance penalty enforces this.
            best = None
            best_score = -1e9
            for mate in state.teammates(player):
                if mate.role == "GK" or mate.red_card:
                    continue
                forward = (mate.pos[0] - player.pos[0]) * d
                if forward < 4:  # too close / behind GK
                    continue
                dist = math.hypot(mate.pos[0] - player.pos[0],
                                  mate.pos[1] - player.pos[1])
                # Min distance from any opponent (skip GK)
                min_opp_d = min(
                    (math.hypot(o.pos[0] - mate.pos[0], o.pos[1] - mate.pos[1])
                     for o in state.opponents(mate) if o.role != "GK"),
                    default=99.0,
                )
                # Distance preference centered around 12m (a CB roll-out).
                # Penalty grows quickly past 20m so 30m+ punts are rare.
                dist_pref = -((dist - 12.0) ** 2) / 30.0
                score = min_opp_d * 1.4 + min(forward, 25.0) * 0.3 + dist_pref
                if score > best_score:
                    best_score = score
                    best = mate

            if best:
                target_x = best.pos[0]
                target_z = best.pos[1]
                target_player_id = best.id
                thought = f"long ball to {best.name.split()[-1]}"
            else:
                # Fallback: kick to wing where it's usually emptier
                target_x = d * 22.0
                target_z = random.choice([-22.0, 22.0])
                target_player_id = None
                thought = "clear it long"

            # Pass distance affects speed; cap so it doesn't fly out of bounds
            pass_dist = math.hypot(target_x - player.pos[0], target_z - player.pos[1])
            speed = 18.0 + min(10.0, pass_dist * 0.3)
            start_kick_charge(state, player, "pass",
                              [target_x, target_z], speed=speed, duration_ms=400,
                              target_player_id=target_player_id)
            # GK kick counts as a long ball for cooldown purposes — keeps the rest
            # of the team from chaining "GK punt → midfielder long ball" loops.
            if pass_dist >= 25.0:
                _mark_long_ball(state, player.team)
            return {
                "action": "pass",
                "target_pos": [round(target_x, 1), round(target_z, 1)],
                "thought": thought,
            }

    bx, bz = state.ball.pos[0], state.ball.pos[2]
    gx = HOME_GOAL_X if player.team == "home" else AWAY_GOAL_X
    d = attack_dir(player.team)
    near_threat = abs(bx - gx) < 28 and state.possession != player.team
    offset = d * (3.2 if near_threat else 1.8)
    tz = max(-4.5, min(4.5, bz * 0.38))
    return {
        "action": "position",
        "target_pos": [round(gx + offset, 1), round(tz, 1)],
        "thought": "guard the goal" if near_threat else "ready",
    }


# ─────────────────────────────── Pretty print ───────────────────────────

_ACTION_LABEL = {
    "shoot": "shoot", "pass": "pass", "dribble": "dribble",
    "move": "move", "position": "position", "tackle": "tackle", "mark": "mark",
    "idle": "idle", "celebrate": "celebrate", "dejected": "dejected",
    # Extended action set
    "through_pass": "through", "cross": "cross", "long_ball": "long ball",
    "make_run": "run", "press": "press", "recover": "recover", "shield": "shield",
    "chase": "chase",
}


def _print_all_agents(state: GameState) -> None:
    mins = int(state.game_time // 60)
    secs = int(state.game_time % 60)
    ht = state.home_team.get("name", "Home")
    at = state.away_team.get("name", "Away")
    ball_owner = state.player_by_id(state.ball.carrier_id)
    owner_s = ball_owner.name if ball_owner else f"[{state.ball.pos[0]:.0f},{state.ball.pos[2]:.0f}]"

    W = 82
    lines = ["\033[2J\033[H", "─" * W]
    lines.append(
        f"  ⚽ {mins:02d}:{secs:02d}  \033[93m{ht}\033[0m  {state.score[0]} - {state.score[1]}  "
        f"\033[96m{at}\033[0m   [{state.phase}]   ball: {owner_s}"
    )
    lines.append("─" * W)

    def row(p: PlayerState) -> str:
        ball_s = "⚽" if p.has_ball else "  "
        pos_s = f"({p.pos[0]:+5.1f},{p.pos[1]:+5.1f})"
        act_lbl = _ACTION_LABEL.get(p.action, p.action)
        src_map = {"LLM": "\033[92m", "fallback": "\033[93m", "rule": "\033[96m", "?": "\033[90m"}
        src_c = src_map.get(p.decision_source, "\033[90m")
        src_s = f"{src_c}{p.decision_source:<8}\033[0m"
        thought = f'💭"{p.thought}"' if p.thought else ""
        return (f"  {ball_s}#{p.jersey_number:<2} {p.name:<22} [{p.role:<3}]"
                f"  {pos_s}  {src_s} \033[97m{act_lbl:<8}\033[0m  {thought}")

    lines.append(f"  \033[93m── {ht} ──\033[0m")
    for p in state.home_players:
        lines.append(row(p))
    lines.append(f"  \033[96m── {at} ──\033[0m")
    for p in state.away_players:
        lines.append(row(p))
    lines.append("─" * W)
    print("\n".join(lines), flush=True)


# ─────────────────────────────── Decision application ──────────────────

def _clamp_to_formation(player: PlayerState, tx: float, tz: float) -> tuple[float, float]:
    """Don't let LLM pull a player too far from their formation base position.
    Pulls target back to a circle of radius `deviation_limit` around base_pos.
    """
    bx, bz = player.base_pos
    dx = tx - bx
    dz = tz - bz
    dist = math.hypot(dx, dz)
    limit = player.deviation_limit
    if dist > limit:
        scale = limit / dist
        return bx + dx * scale, bz + dz * scale
    return tx, tz


def _mark_long_ball(state: GameState, team: str) -> None:
    """Record that `team` just executed a long ball — used by the cooldown check."""
    if not hasattr(state, "_long_ball_log"):
        state._long_ball_log = {"home": [], "away": []}
    state._long_ball_log[team].append(time.time())


def _count_recent_long_balls(state: GameState, team: str, window_s: float = 6.0) -> int:
    """How many long balls the team played in the last `window_s` wall-clock seconds.
    Wall-clock is fine here — speed_mult only stretches game time, but LLM cadence
    is wall-clock too, so the bias loop we're breaking lives in wall-clock space."""
    log = getattr(state, "_long_ball_log", None)
    if not log:
        return 0
    now = time.time()
    fresh = [t for t in log.get(team, []) if now - t <= window_s]
    log[team] = fresh  # prune
    return len(fresh)


def _apply_decision(player: PlayerState, decision: dict, state: GameState, source: str = "LLM") -> None:
    from .physics import start_kick_charge, resolve_shot

    # Red-carded players are off the field. Do not let them act.
    if player.red_card:
        return

    action = decision.get("action", "position")
    thought = (decision.get("thought") or "").strip()[:16]

    player.action = action
    player.thought = thought or None
    player.thought_ts = time.time()
    player.decision_source = source
    player.last_intent = decision

    if action == "shoot" and player.has_ball and not player.charging_action:
        # LLM may suggest where in the goal to aim — feed that into resolve_shot.
        pos = decision.get("target_pos") or []
        preferred_z = float(pos[1]) if len(pos) >= 2 else None
        outcome, target, speed, dur_ms = resolve_shot(
            state, player, aim_z=preferred_z, snap=False
        )
        start_kick_charge(state, player, "shoot", target, speed, dur_ms)
        state.ball.shot_outcome = outcome
        state.ball.shot_player_name = player.name
        state.add_event(f"{player.name} shoots!")

    elif action == "pass" and player.has_ball and not player.charging_action:
        target_name = decision.get("target_player", "")
        target = state.player_by_name(target_name, player.team)
        # Reject the LLM's pick if it's too far for a normal pass — long-distance
        # balls should go through the dedicated long_ball action so we can tune
        # speed/wind-up separately.
        if target:
            tdist = math.hypot(target.pos[0] - player.pos[0], target.pos[1] - player.pos[1])
            if tdist > 16.0:
                target = None
        if not target:
            # Sensible default: short forward pass to nearest open teammate
            target = _pick_pass_target(player, state, max_distance=16.0)
        if target:
            passing = player.stats.get("passing", 70) / 100.0
            lead_factor = 0.25 + passing * 0.15
            lead = [
                target.pos[0] + (target.target[0] - target.pos[0]) * lead_factor,
                target.pos[1] + (target.target[1] - target.pos[1]) * lead_factor,
            ]
            jitter = (1.0 - passing) * 2.5
            lead[0] += random.uniform(-jitter, jitter)
            lead[1] += random.uniform(-jitter, jitter)
            pass_dist = math.hypot(lead[0] - player.pos[0], lead[1] - player.pos[1])
            speed = 15.0 + passing * 6.0 + random.uniform(-2, 2)
            # Short passes snap fast; long passes need a bit more wind-up
            dur_ms = 220.0 + min(280.0, pass_dist * 5.0)
            start_kick_charge(state, player, "pass", lead, speed, dur_ms,
                              target_player_id=target.id)
            state.add_event(f"{player.name} passes to {target.name}")

    elif action in ("move", "dribble", "position"):
        pos = decision.get("target_pos")
        if pos and len(pos) >= 2:
            tx, tz = _clamp_to_formation(player, float(pos[0]), float(pos[1]))
            tx = max(-FIELD_W / 2 + 2, min(FIELD_W / 2 - 2, tx))
            tz = max(-FIELD_H / 2 + 2, min(FIELD_H / 2 - 2, tz))
            player.target = [tx, tz]

    elif action == "tackle" and not player.has_ball:
        target_name = decision.get("target_player", "")
        tackle_target = None
        for opp in state.opponents(player):
            if opp.name == target_name or opp.name == target_name:
                tackle_target = opp
                break
        if not tackle_target:
            # Target the ball carrier if named target missing
            carrier = state.player_by_id(state.ball.carrier_id)
            if carrier and carrier.team != player.team:
                tackle_target = carrier
        if tackle_target:
            player.target = list(tackle_target.pos)
            d = math.hypot(player.pos[0] - tackle_target.pos[0], player.pos[1] - tackle_target.pos[1])
            if d < 1.8 and tackle_target.has_ball:
                # Success probability: defender vs attacker
                def_skill = player.stats.get("defending", 70) / 100.0
                drib_skill = tackle_target.stats.get("dribbling", 70) / 100.0
                prob = 0.15 + (def_skill - drib_skill) * 0.5
                if random.random() < max(0.05, min(0.75, prob)):
                    state.ball.carrier_id = None
                    tackle_target.has_ball = False
                    state.ball.pos = [tackle_target.pos[0], 0.22, tackle_target.pos[1]]
                    state.ball.vel = [0.0, 0.0, 0.0]
                    state.ball.ignore_ms = 200
                    state.add_event(f"{player.name} wins the tackle!")

    elif action == "mark":
        target_name = decision.get("target_player", "")
        opp = None
        for o in state.opponents(player):
            if o.name == target_name or o.name == target_name:
                opp = o
                break
        if not opp:
            # Mark the nearest attacking opponent
            opps = [o for o in state.opponents(player) if o.role != "GK"]
            if opps:
                opp = min(opps, key=lambda o: math.hypot(o.pos[0] - player.pos[0], o.pos[1] - player.pos[1]))
        if opp:
            # Stand between opp and our goal
            gx = HOME_GOAL_X if player.team == "home" else AWAY_GOAL_X
            player.target = [opp.pos[0] * 0.7 + gx * 0.3, opp.pos[1]]

    # ── Extended action set ──
    elif action == "through_pass" and player.has_ball and not player.charging_action:
        # Direct pass through the defensive line — fast, low arc, lead pass.
        target_name = decision.get("target_player", "")
        target = state.player_by_name(target_name, player.team) or _pick_advanced_mate(player, state)
        # Distance gate: through-balls should still be ≤22m (deep through-ball, not a hopeful 40m punt).
        if target:
            tdist = math.hypot(target.pos[0] - player.pos[0], target.pos[1] - player.pos[1])
            if tdist > 22.0:
                # Too far for a through-ball — fall back to a short forward pass instead.
                target = _pick_pass_target(player, state, max_distance=16.0)
                if target:
                    player.action = "pass"  # reflect actual execution to frontend
        if target:
            passing = player.stats.get("passing", 70) / 100.0
            dir_x = 1 if player.team == "home" else -1
            lead = [target.pos[0] + dir_x * 6.0, target.pos[1] + (target.target[1] - target.pos[1]) * 0.5]
            jitter = (1.0 - passing) * 3.0
            lead[0] += random.uniform(-jitter, jitter); lead[1] += random.uniform(-jitter, jitter)
            speed = 18.0 + passing * 7.0
            start_kick_charge(state, player, "pass", lead, speed, duration_ms=320,
                              target_player_id=target.id)
            state.add_event(f"{player.name} passes to {target.name}")

    elif action == "cross" and player.has_ball and not player.charging_action:
        # Cross from a wing into the box — high arc, central target.
        # Only legitimate from wide attacking positions; otherwise demote to short pass.
        gx = AWAY_GOAL_X if player.team == "home" else HOME_GOAL_X
        dir_x = 1 if player.team == "home" else -1
        # "Wide & advanced" = past halfway in own attacking direction AND outside the central channel
        is_wide = abs(player.pos[1]) > 14.0
        is_advanced = (player.pos[0] * dir_x) > 0  # past halfway
        if not (is_wide and is_advanced) and state.restart_kind != "corner":
            # Not a real cross situation — degrade to short pass so we don't spam 25m balls.
            short_target = _pick_pass_target(player, state, max_distance=16.0)
            if short_target:
                passing = player.stats.get("passing", 70) / 100.0
                lead = [short_target.pos[0] + (short_target.target[0] - short_target.pos[0]) * 0.3,
                        short_target.pos[1] + (short_target.target[1] - short_target.pos[1]) * 0.3]
                speed = 15.0 + passing * 6.0
                start_kick_charge(state, player, "pass", lead, speed, duration_ms=260,
                                  target_player_id=short_target.id)
                state.add_event(f"{player.name} passes to {short_target.name}")
                player.action = "pass"  # reflect actual execution to frontend
        else:
            passing = player.stats.get("passing", 70) / 100.0
            target_x = gx - dir_x * 11.0
            target_z = random.uniform(-6.0, 6.0)
            speed = 16.0 + passing * 4.0
            start_kick_charge(state, player, "pass", [target_x, target_z], speed,
                              duration_ms=400)
            state.add_event(f"{player.name} crosses")

    elif action == "long_ball" and player.has_ball and not player.charging_action:
        target_name = decision.get("target_player", "")
        target = state.player_by_name(target_name, player.team) or _pick_advanced_mate(player, state)
        is_set_piece = state.restart_kind in ("goalkick", "freekick")
        is_keeper = player.role == "GK"
        # Long-ball anti-spam: if this team already played a long ball within 6s, demote to short pass
        recent_long_in_team = _count_recent_long_balls(state, player.team, window_s=6.0)
        cooldown_active = recent_long_in_team >= 1 and not is_set_piece and not is_keeper
        if target:
            tdist = math.hypot(target.pos[0] - player.pos[0], target.pos[1] - player.pos[1])
            qualifies_as_long = (tdist >= 25.0) or is_set_piece or is_keeper
            if cooldown_active or not qualifies_as_long:
                # Distance too short or team is over-using long balls → fall back to short pass
                short_target = _pick_pass_target(player, state, max_distance=16.0)
                if short_target:
                    passing = player.stats.get("passing", 70) / 100.0
                    lead = [short_target.pos[0], short_target.pos[1]]
                    speed = 15.0 + passing * 6.0
                    start_kick_charge(state, player, "pass", lead, speed, duration_ms=260,
                                      target_player_id=short_target.id)
                    state.add_event(f"{player.name} passes to {short_target.name}")
                    player.action = "pass"
                target = None
            else:
                passing = player.stats.get("passing", 70) / 100.0
                if tdist > 45.0:
                    ratio = 45.0 / tdist
                    lead = [player.pos[0] + (target.pos[0] - player.pos[0]) * ratio,
                            player.pos[1] + (target.pos[1] - player.pos[1]) * ratio]
                else:
                    lead = [target.pos[0], target.pos[1]]
                speed = 22.0 + passing * 6.0
                start_kick_charge(state, player, "pass", lead, speed, duration_ms=500,
                                  target_player_id=target.id)
                state.add_event(f"{player.name} passes to {target.name}")
                _mark_long_ball(state, player.team)

    elif action == "shield":
        # Hold the ball, face the nearest opponent. Don't move much.
        if player.has_ball:
            opps = sorted(state.opponents(player),
                          key=lambda o: math.hypot(o.pos[0]-player.pos[0], o.pos[1]-player.pos[1]))
            if opps:
                # Move slightly away from nearest defender
                away = opps[0]
                dx = player.pos[0] - away.pos[0]
                dz = player.pos[1] - away.pos[1]
                d = max(0.5, math.hypot(dx, dz))
                player.target = [player.pos[0] + dx/d * 1.5, player.pos[1] + dz/d * 1.5]
            else:
                player.target = list(player.pos)

    elif action == "make_run":
        # Off-ball forward run — toward attacking goal with vertical bias
        dir_x = 1 if player.team == "home" else -1
        # If LLM gave a target use it (with attacking bias correction)
        pos = decision.get("target_pos")
        if pos and len(pos) >= 2 and (float(pos[0]) - player.pos[0]) * dir_x > 0:
            tx, tz = float(pos[0]), float(pos[1])
        else:
            tx = player.pos[0] + dir_x * 18.0
            tz = player.pos[1] + random.uniform(-6, 6)
        tx, tz = _clamp_to_formation(player, tx, tz)
        tx = max(-FIELD_W/2 + 2, min(FIELD_W/2 - 2, tx))
        tz = max(-FIELD_H/2 + 2, min(FIELD_H/2 - 2, tz))
        player.target = [tx, tz]

    elif action == "press":
        # High press toward the ball carrier (or named opponent)
        target_name = decision.get("target_player", "")
        opp = None
        for o in state.opponents(player):
            if o.name == target_name or o.name == target_name:
                opp = o; break
        if not opp:
            carrier = state.player_by_id(state.ball.carrier_id)
            if carrier and carrier.team != player.team:
                opp = carrier
        if opp:
            # Aim a bit beyond the opponent so we apply pressure rather than overshooting
            dir_x = 1 if player.team == "home" else -1
            player.target = [opp.pos[0] - dir_x * 0.5, opp.pos[1]]

    elif action == "recover":
        # Retreat toward own half — go close to base position
        bx, bz = player.base_pos[0], player.base_pos[1]
        tx = player.pos[0] + (bx - player.pos[0]) * 0.7
        tz = player.pos[1] + (bz - player.pos[1]) * 0.5
        # No formation clamping needed — recover already pulls toward base
        player.target = [tx, tz]

    # Fallback: any action with target_pos that we haven't handled — apply target
    HANDLED_ACTIONS = {
        "shoot", "pass", "tackle", "mark",
        "through_pass", "cross", "long_ball",
        "shield", "make_run", "press", "recover",
    }
    if action not in HANDLED_ACTIONS and not player.has_ball:
        pos = decision.get("target_pos")
        if pos and len(pos) >= 2:
            tx = max(-FIELD_W / 2 + 2, min(FIELD_W / 2 - 2, float(pos[0])))
            tz = max(-FIELD_H / 2 + 2, min(FIELD_H / 2 - 2, float(pos[1])))
            player.target = [tx, tz]


def _pick_advanced_mate(player: PlayerState, state: GameState) -> PlayerState | None:
    """Pick the most advanced outfield teammate within a sensible long-ball range.
    Caps at 30m so we don't see 38m+ punt-balls every possession; falls back to
    the nearest forward teammate if everyone is out of range."""
    dir_x = 1 if player.team == "home" else -1
    in_range: list[PlayerState] = []
    fallbacks: list[PlayerState] = []
    for m in state.teammates(player):
        if m.role == "GK" or m.red_card:
            continue
        forward = (m.pos[0] - player.pos[0]) * dir_x
        if forward < 5.0:
            continue
        d = math.hypot(m.pos[0] - player.pos[0], m.pos[1] - player.pos[1])
        if 18.0 <= d <= 30.0:
            in_range.append(m)
        elif d < 18.0:
            fallbacks.append(m)
    pool = in_range or fallbacks
    if not pool:
        return None
    pool.sort(key=lambda m: m.pos[0] * dir_x, reverse=True)
    return pool[0]


def _pick_pass_target(player: PlayerState, state: GameState,
                       max_distance: float = 22.0,
                       min_forward: float = -3.0) -> PlayerState | None:
    """Pick a SENSIBLE pass target with a strong short-pass preference.

    Real football: most completed passes are 5-15m. We score by openness and
    forward progress, but apply a *bell-shaped* distance preference centered
    around 8m — a 7-10m pass scores MUCH higher than a 20m pass to a
    similarly-open mate. Also allows small lateral / drop-back passes.
    """
    dir_x = 1 if player.team == "home" else -1
    candidates: list[tuple[float, PlayerState]] = []
    for mate in state.teammates(player):
        if mate.role == "GK" or mate.red_card or mate.charging_action:
            continue
        forward = (mate.pos[0] - player.pos[0]) * dir_x
        d = math.hypot(mate.pos[0] - player.pos[0], mate.pos[1] - player.pos[1])
        if d > max_distance or d < 1.5:
            continue
        if forward < min_forward:
            continue
        opp_d = min(
            (math.hypot(o.pos[0] - mate.pos[0], o.pos[1] - mate.pos[1])
             for o in state.opponents(mate) if o.role != "GK"),
            default=99.0,
        )
        # Bell-shaped distance preference: peaks at 8m, drops fast outside [5,14]m.
        # At d=8  → 0; at d=4 or 12 → -1.6; at d=18 → -10; at d=22 → -19.6.
        # Forward progress and open space still matter, but distance dominates.
        dist_pref = -((d - 8.0) ** 2) / 10.0
        score = opp_d * 1.2 + min(forward, 12) * 0.35 + dist_pref
        candidates.append((score, mate))
    if not candidates:
        # No mate within range at all — fall back to nearest non-GK teammate.
        # (very rare; only when ball-carrier is fully isolated)
        for mate in state.teammates(player):
            if mate.role == "GK" or mate.red_card:
                continue
            d = math.hypot(mate.pos[0] - player.pos[0], mate.pos[1] - player.pos[1])
            if 2 < d < 30:
                candidates.append((-d, mate))
        if not candidates:
            return None
    candidates.sort(reverse=True)
    return candidates[0][1]


def _apply_celebration(player: PlayerState, decision: dict, is_scorer: bool) -> None:
    action = (decision.get("action") or "").strip()[:20]
    shout = (decision.get("shout") or "").strip()[:20]
    emotion = (decision.get("emotion") or "").strip()[:12]
    player.action = "celebrate" if is_scorer or emotion in ("joy", "proud") else "dejected"
    player.thought = shout or None
    player.thought_ts = time.time()
    player.celebration_action = action or None
    player.celebration_shout = shout or None
    player.celebration_emotion = emotion or None
    player.decision_source = "LLM"


# ─────────────────────────────── Main round ────────────────────────────

async def run_decision_round(state: GameState) -> None:
    """Every ~0.5s this is called. We:
       - Run GK rules for all GKs.
       - Bootstrap fresh players with a rule-based fallback intent.
       - For any player whose LLM decision is due, fire a detached async task.
         That task updates the player's state when the reply comes in — this round
         does NOT wait for responses, so slow LLM replies never block the scheduler.
       - Use `_inflight` set to prevent duplicate tasks for the same player.
    """
    now = time.time()

    # 1) Goalkeepers — rule-based, every round
    for p in state.all_players:
        if p.red_card:
            continue
        if p.role == "GK":
            dec = _gk_decision(p, state)
            _apply_decision(p, dec, state, source="rule")
            p.last_decision_ts = now

    # 2) Bootstrap: anyone who never had a decision gets an immediate rule default,
    #    so players don't freeze waiting for their first LLM reply.
    for p in state.all_players:
        if p.role == "GK" or p.red_card:
            continue
        if p.last_decision_ts == 0.0:
            dec = _fallback(p, state)
            _apply_decision(p, dec, state, source="rule")
            # Do NOT set last_decision_ts=now — we want LLM to fire ASAP below.

    # 3) Pick due players for LLM refresh
    due: list[PlayerState] = []
    for p in state.all_players:
        if p.role == "GK" or p.red_card:
            continue
        if _inflight.get(p.id):
            continue  # already has a call in flight
        interval = BALL_CARRIER_INTERVAL if p.has_ball else OTHER_PLAYER_INTERVAL
        if now - p.last_decision_ts >= interval:
            due.append(p)

    if not due:
        _print_all_agents(state)
        return

    # 4) Fire each LLM call as its own detached task — the scheduler returns immediately.
    for player in due:
        asyncio.create_task(_refresh_one(player, state))

    _print_all_agents(state)


# Per-player inflight flag — prevents the scheduler from re-firing a call for a
# player whose previous call hasn't returned yet.
_inflight: dict[int, bool] = {}


async def _refresh_one(player: PlayerState, state: GameState) -> None:
    """Acquire LLM decision for one player, update state when done. Never raises."""
    if _inflight.get(player.id):
        return
    _inflight[player.id] = True
    # Reserve the slot by bumping last_decision_ts before the call — avoids re-firing
    # during the wait. We overwrite it again with the real completion time below.
    pre_call_ts = time.time()
    player.last_decision_ts = pre_call_ts
    try:
        ctx_str = _build_context(player, state)
        try:
            ctx_obj = json.loads(ctx_str)
        except Exception:
            ctx_obj = None
        # Prepend team style if available — gives each team a distinct tactical voice
        team_style = _team_style_prefix(player, state)
        sys_prompt = (team_style + "\n" + SYSTEM_PROMPT) if team_style else SYSTEM_PROMPT
        t0 = time.time()
        result = await _call_llm(sys_prompt, ctx_str, player_id=player.id)
        latency_ms = (time.time() - t0) * 1000
        if ctx_obj is not None:
            player.last_observation = ctx_obj
            player.last_observation_ts = t0
        player.last_llm_latency_ms = latency_ms
        if result:
            player.last_llm_response = result
            _apply_decision(player, result, state, source="LLM")
        player.last_decision_ts = time.time()
    except Exception as e:
        log.warning("_refresh_one(%s) error: %s: %s", player.name, type(e).__name__, e)
    finally:
        _inflight[player.id] = False


async def run_celebration_round(state: GameState, scoring_team: str, scorer_name: str) -> None:
    """Fire 22 tailored LLM calls after a goal, each player gets their own reaction."""
    sem = asyncio.Semaphore(CONCURRENCY_LIMIT)

    async def _call_for(player: PlayerState) -> tuple[PlayerState, dict | None]:
        async with sem:
            ctx = _build_celebration_context(player, state, scoring_team, scorer_name)
            result = await _call_llm(CELEBRATION_PROMPT, ctx)
            return (player, result)

    players = list(state.all_players)
    try:
        results = await asyncio.gather(*[_call_for(p) for p in players], return_exceptions=True)
    except Exception as e:
        log.warning("Celebration gather error: %s", e)
        return

    for item in results:
        if isinstance(item, Exception):
            continue
        player, result = item
        if result:
            is_scorer = (player.name == scorer_name)
            _apply_celebration(player, result, is_scorer)


# ─────────────────────────── Commentary ────────────────────────────────

COMMENTARY_PROMPT = """You are an English-language football commentator with the energy of Peter Drury or Martin Tyler. Bring the moment to life.
Task: produce ONE line of live commentary (max 20 words) for the current scene.
Requirements:
- Match the tone to the scene: passionate on goals, tense on chances, measured on build-up; comment on tactics during quiet stretches
- Use the actual player and team names provided (no "that player", no "the home side")
- Don't repeat an event that was just called (avoid "again", "once more" unless it really just happened)
- Don't describe anything off-camera
Return JSON only: {"text":"<your line>"}"""


def _build_commentary_context(state: GameState, kind: str, hint: str | None) -> str:
    mins = int(state.game_time // 60)
    secs = int(state.game_time % 60)
    carrier = state.player_by_id(state.ball.carrier_id)
    home_name = state.home_team.get("name", "Home")
    away_name = state.away_team.get("name", "Away")
    recent = [ev.text for ev in state.recent_events[-4:]]
    ctx = {
        "time": f"{mins:02d}:{secs:02d}",
        "score": f"{home_name} {state.score[0]} - {state.score[1]} {away_name}",
        "scene": kind,
        "hint": hint or "",
        "carrier": (carrier.name + " (" + ("home" if carrier.team == "home" else "away") + ")") if carrier else "none",
        "possession": ("home" if state.possession == "home" else "away") if state.possession else "contested",
        "recent_events": recent,
        "shots": [state.home_shots, state.away_shots],
        "corners": [state.home_corners, state.away_corners],
    }
    return json.dumps(ctx, ensure_ascii=False, separators=(",", ":"))


async def run_commentary(state: GameState, kind: str = "observe", hint: str | None = None) -> str | None:
    """One-shot commentary generation. Returns the commentary text or None on failure.

    kind: 'goal' | 'shot' | 'corner' | 'freekick' | 'foul' | 'card' | 'observe' | 'kickoff' | 'fulltime'
    hint: optional one-line scenario detail (e.g. scorer name, foul type)
    """
    try:
        ctx = _build_commentary_context(state, kind, hint)
        result = await asyncio.wait_for(
            _call_llm(COMMENTARY_PROMPT, ctx), timeout=8.0
        )
        if not result:
            return None
        text = (result.get("text") or "").strip()
        if not text or len(text) > 200:
            return None
        return text
    except (asyncio.TimeoutError, Exception) as e:
        log.warning("Commentary error: %s", e)
        return None
