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
BALL_CARRIER_INTERVAL = 3.0     # was 5.0 — ball carrier reassess more often
OTHER_PLAYER_INTERVAL = 8.0     # was 15.0 — outfield players react faster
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


SYSTEM_PROMPT = """你是足球运动员的AI大脑。根据场上态势做战术判断。
坐标：x∈[-52.5,52.5] 长105m；z∈[-34,34] 宽68m。主队球门x=-52.5，攻x正方向；客队球门x=+52.5，攻x负方向。
仅返回JSON：{"action":"<行动>","target_pos":[x,z],"target_player":"<名字可选>","thought":"12字内"}
行动：持球时 shoot/pass/dribble；无球时 move/position/tackle/mark。
要点：能力值低的动作别硬做；target_pos 别站原地，向前推进；thought 要有个性。"""


CELEBRATION_PROMPT = """你是刚进球/失球的足球运动员。用一句话（不超过15字）描述你此刻的动作和情绪，再给出一个短口号。

必须仅返回JSON：
{"action":"<动作关键词>","shout":"口号（15字内）","emotion":"<情绪关键词>"}

动作关键词从这几个挑（或你觉得更贴的）：run_to_corner(跑向角旗)、slide(滑跪)、kiss_badge(亲队徽)、arms_up(振臂高呼)、hug_teammate(拥抱队友)、kneel(单膝下跪)、cover_face(掩面)、hands_on_head(双手抱头)、protest(抱怨裁判)、walk_slow(低头走回半场)
情绪关键词：joy / furious / stunned / proud / devastated / calm"""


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
        if p.id == player.id:
            continue
        d = math.hypot(p.pos[0] - px, p.pos[1] - pz)
        if d > 38:
            continue
        item = {
            "名": p.name_zh,
            "位": [round(p.pos[0], 1), round(p.pos[1], 1)],
            "职": p.role,
            "持球": p.has_ball,
        }
        (near_mates if p.team == player.team else near_opps).append((d, item))

    near_mates.sort(key=lambda x: x[0])
    near_opps.sort(key=lambda x: x[0])

    ctx = {
        "我": {
            "名": player.name_zh,
            "队": "主队" if player.team == "home" else "客队",
            "职": player.role,
            "能力": {
                "速": player.stats.get("pace", 70),
                "射": player.stats.get("shooting", 70),
                "传": player.stats.get("passing", 70),
                "盘": player.stats.get("dribbling", 70),
                "防": player.stats.get("defending", 70),
            },
            "位置": [round(px, 1), round(pz, 1)],
            "持球": player.has_ball,
        },
        "球": {
            "位置": [round(bx, 1), round(bz, 1)],
            "距我": round(ball_dist, 1),
            "持球者": carrier.name_zh if carrier else "无",
        },
        "附近队友": [x[1] for x in near_mates[:3]],
        "附近对手": [x[1] for x in near_opps[:3]],
        "赛况": {
            "比分": f"{state.score[0]}:{state.score[1]}",
            "时间": f"{int(state.game_time // 60)}:{int(state.game_time % 60):02d}",
            "我方进攻方向": "x正(→)" if player.team == "home" else "x负(←)",
        },
        "最近发生": _recent_events_summary(state, time.time()),
    }
    return json.dumps(ctx, ensure_ascii=False, separators=(",", ":"))


def _build_celebration_context(player: PlayerState, state: GameState,
                               scoring_team: str, scorer_name: str) -> str:
    is_scorer = (player.name_zh == scorer_name)
    role = "你" if is_scorer else ("你方队友" if player.team == scoring_team else "你方对手")
    verb = "进球了" if player.team == scoring_team else "丢球了"
    ctx = {
        "我": {"名": player.name_zh, "职": player.role,
               "队": "主队" if player.team == "home" else "客队"},
        "事件": f"{role}({scorer_name}){verb}",
        "是进球者": is_scorer,
        "比分": f"{state.score[0]}:{state.score[1]}",
        "时间": f"{int(state.game_time // 60)}分",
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


async def _call_minimax_native(system_prompt: str, user_content: str) -> dict | None:
    """Direct MiniMax API — slow (~12s). Last-resort fallback."""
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

# Channels available for routing — only the fast providers, since speed > diversity
# when 22 players need decisions concurrently. Order matters: we round-robin in this order.
ROUTING_PROVIDERS = [p.strip() for p in os.getenv(
    "ROUTING_PROVIDERS", "deepseek,doubao-code"
).split(",") if p.strip()]


def assign_player_channels(player_ids: list[int]) -> None:
    """Bind each player to a (provider, key_idx) channel for the entire match.
    Cartesian product of providers × keys gives the channel set; players are
    spread evenly across them. Stable order (sorted by id) makes assignments
    reproducible.
    """
    PLAYER_CHANNEL.clear()
    if not CODING_PLAN_KEYS:
        return
    channels: list[tuple[str, int]] = []
    for prov in ROUTING_PROVIDERS:
        if prov not in _PROVIDERS:
            continue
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
            return {"action": "shoot", "target_pos": [gx, player.pos[1] * 0.3], "thought": "我要射门"}
        tx = player.pos[0] + (gx - player.pos[0]) * 0.3
        tz = player.pos[1] * 0.85
        return {"action": "dribble", "target_pos": [round(tx, 1), round(tz, 1)], "thought": "向前推进"}

    # Attacker: advance; defender: stay near base; all: lean toward ball
    tx = player.base_pos[0] + (bx - player.base_pos[0]) * 0.25
    tz = player.base_pos[1] + (bz - player.base_pos[1]) * 0.25
    return {"action": "position", "target_pos": [round(tx, 1), round(tz, 1)], "thought": "保持阵型"}


def _gk_decision(player: PlayerState, state: GameState) -> dict:
    # GK has the ball — clear it forward after a brief hold (don't sit on it forever)
    if player.has_ball and not player.charging_action:
        held_for = time.time() - getattr(state.ball, "carrier_pickup_ts", 0.0)
        if held_for > 1.5:
            from .physics import start_kick_charge
            d = attack_dir(player.team)
            # Long clearance toward attacking half, slight lateral randomization
            target_x = d * 25.0
            target_z = random.uniform(-12.0, 12.0)
            start_kick_charge(state, player, "pass",
                              [target_x, target_z], speed=26.0, duration_ms=400)
            return {
                "action": "pass",
                "target_pos": [round(target_x, 1), round(target_z, 1)],
                "thought": "大脚开球",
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
        "thought": "守住球门" if near_threat else "备战",
    }


# ─────────────────────────────── Pretty print ───────────────────────────

_ACTION_ZH = {
    "shoot": "射门", "pass": "传球", "dribble": "带球",
    "move": "跑位", "position": "站位", "tackle": "抢断", "mark": "盯防",
    "idle": "待机", "celebrate": "庆祝", "dejected": "沮丧",
}


def _print_all_agents(state: GameState) -> None:
    mins = int(state.game_time // 60)
    secs = int(state.game_time % 60)
    ht = state.home_team.get("name_zh") or state.home_team.get("name", "主队")
    at = state.away_team.get("name_zh") or state.away_team.get("name", "客队")
    ball_owner = state.player_by_id(state.ball.carrier_id)
    owner_s = ball_owner.name_zh if ball_owner else f"[{state.ball.pos[0]:.0f},{state.ball.pos[2]:.0f}]"

    W = 82
    lines = ["\033[2J\033[H", "─" * W]
    lines.append(
        f"  ⚽ {mins:02d}:{secs:02d}  \033[93m{ht}\033[0m  {state.score[0]} - {state.score[1]}  "
        f"\033[96m{at}\033[0m   [{state.phase}]   球在: {owner_s}"
    )
    lines.append("─" * W)

    def row(p: PlayerState) -> str:
        ball_s = "⚽" if p.has_ball else "  "
        pos_s = f"({p.pos[0]:+5.1f},{p.pos[1]:+5.1f})"
        act_zh = _ACTION_ZH.get(p.action, p.action)
        src_map = {"LLM": "\033[92m", "回退": "\033[93m", "规则": "\033[96m", "?": "\033[90m"}
        src_c = src_map.get(p.decision_source, "\033[90m")
        src_s = f"{src_c}{p.decision_source:<3}\033[0m"
        thought = f'💭"{p.thought}"' if p.thought else ""
        return (f"  {ball_s}#{p.jersey_number:<2} {p.name_zh:<8} [{p.role:<3}]"
                f"  {pos_s}  {src_s} \033[97m{act_zh:<4}\033[0m  {thought}")

    lines.append(f"  \033[93m── {ht} ──\033[0m")
    for p in state.home_players:
        lines.append(row(p))
    lines.append(f"  \033[96m── {at} ──\033[0m")
    for p in state.away_players:
        lines.append(row(p))
    lines.append("─" * W)
    print("\n".join(lines), flush=True)


# ─────────────────────────────── Decision application ──────────────────

def _apply_decision(player: PlayerState, decision: dict, state: GameState, source: str = "LLM") -> None:
    from .physics import start_kick_charge

    action = decision.get("action", "position")
    thought = (decision.get("thought") or "").strip()[:16]

    player.action = action
    player.thought = thought or None
    player.thought_ts = time.time()
    player.decision_source = source
    player.last_intent = decision

    if action == "shoot" and player.has_ball and not player.charging_action:
        gx = AWAY_GOAL_X if player.team == "home" else HOME_GOAL_X
        pos = decision.get("target_pos") or [gx, 0.0]
        pos = list(pos)
        pos[0] = gx
        pos[1] = float(pos[1]) if len(pos) > 1 else 0.0
        pos[1] = max(-GOAL_HALF_W + 0.4, min(GOAL_HALF_W - 0.4, pos[1]))
        shooting = player.stats.get("shooting", 70) / 100.0
        jitter = (1.0 - shooting) * 3.5
        pos[1] += random.uniform(-jitter, jitter)
        speed = 22.0 + shooting * 10.0 + random.uniform(-3, 3)
        # Longer wind-up for farther shots
        dist_to_goal = math.hypot(gx - player.pos[0], player.pos[1])
        dur_ms = 380.0 + min(220.0, max(0, dist_to_goal - 6.0) * 8.0)
        start_kick_charge(state, player, "shoot", pos, speed, dur_ms)
        state.add_event(f"{player.name_zh} 起脚射门！")

    elif action == "pass" and player.has_ball and not player.charging_action:
        target_name = decision.get("target_player", "")
        target = state.player_by_name(target_name, player.team)
        if not target:
            mates = [p for p in state.teammates(player) if p.role != "GK"]
            dir_x = 1 if player.team == "home" else -1
            mates.sort(key=lambda m: m.pos[0] * dir_x, reverse=True)
            target = mates[0] if mates else None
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
            state.add_event(f"{player.name_zh} 准备传球 → {target.name_zh}")

    elif action in ("move", "dribble", "position"):
        pos = decision.get("target_pos")
        if pos and len(pos) >= 2:
            tx = max(-FIELD_W / 2 + 2, min(FIELD_W / 2 - 2, float(pos[0])))
            tz = max(-FIELD_H / 2 + 2, min(FIELD_H / 2 - 2, float(pos[1])))
            player.target = [tx, tz]

    elif action == "tackle" and not player.has_ball:
        target_name = decision.get("target_player", "")
        tackle_target = None
        for opp in state.opponents(player):
            if opp.name_zh == target_name or opp.name == target_name:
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
                    state.add_event(f"{player.name_zh} 抢断成功！")

    elif action == "mark":
        target_name = decision.get("target_player", "")
        opp = None
        for o in state.opponents(player):
            if o.name_zh == target_name or o.name == target_name:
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

    # Fallback: update target from target_pos for any action with one
    if action not in ("shoot", "pass", "tackle", "mark") and not player.has_ball:
        pos = decision.get("target_pos")
        if pos and len(pos) >= 2:
            tx = max(-FIELD_W / 2 + 2, min(FIELD_W / 2 - 2, float(pos[0])))
            tz = max(-FIELD_H / 2 + 2, min(FIELD_H / 2 - 2, float(pos[1])))
            player.target = [tx, tz]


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
        if p.role == "GK":
            dec = _gk_decision(p, state)
            _apply_decision(p, dec, state, source="规则")
            p.last_decision_ts = now

    # 2) Bootstrap: anyone who never had a decision gets an immediate rule default,
    #    so players don't freeze waiting for their first LLM reply.
    for p in state.all_players:
        if p.role == "GK":
            continue
        if p.last_decision_ts == 0.0:
            dec = _fallback(p, state)
            _apply_decision(p, dec, state, source="规则")
            # Do NOT set last_decision_ts=now — we want LLM to fire ASAP below.

    # 3) Pick due players for LLM refresh
    due: list[PlayerState] = []
    for p in state.all_players:
        if p.role == "GK":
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
        t0 = time.time()
        result = await _call_llm(SYSTEM_PROMPT, ctx_str, player_id=player.id)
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
        log.warning("_refresh_one(%s) error: %s: %s", player.name_zh, type(e).__name__, e)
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
            is_scorer = (player.name_zh == scorer_name)
            _apply_celebration(player, result, is_scorer)
