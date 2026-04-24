"""Minimax-powered per-agent decision engine.

Design:
- All 22 players get their OWN LLM call (no sampling/priority).
- Ball carrier refreshes intent every ~5s, others every ~15s.
- GKs use a fast rule-based strategy (no LLM — saves tokens, and GK behavior is simple).
- Each round fires due players concurrently (up to 8 at once), gather with generous 60s timeout.
- LLM failure does NOT fall back to dumb rules — we KEEP the last intent so behavior stays coherent.
- Short-term memory: the last 3 seconds of significant events are passed to every LLM.
- On goal: `run_celebration_round` fires 22 tailored celebration/dejection prompts at once.
"""
from __future__ import annotations
import asyncio
import json
import math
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

MINIMAX_API_KEY = "sk-cp-ndG56QLxC_7_AWz24iEBHFCmE8jm0KVY7YamhCl01XMm3hQz-PM35czZB28YMj1R6YsjYmCiVwpzaRx3ZfPQP6HMqxhUrWKWld1i1Zh2BAhDsuqhJW9pueA"
MINIMAX_URL = "https://api.minimaxi.com/v1/text/chatcompletion_v2"
MODEL = "minimax-m2.7-highspeed"

# Decision intervals (game-clock seconds between LLM refreshes for each player).
BALL_CARRIER_INTERVAL = 5.0
OTHER_PLAYER_INTERVAL = 15.0
CONCURRENCY_LIMIT = 8

_http_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=60.0),
            limits=httpx.Limits(max_connections=30, max_keepalive_connections=12),
        )
    return _http_client


SYSTEM_PROMPT = """你是一名职业足球运动员的AI大脑。以第一视角、根据自己能看到的场上态势做判断，每15秒左右做一次战术决策。

坐标系：x轴[-52.5,52.5]共105米；z轴[-34,34]共68米。主队球门x=-52.5，客队球门x=+52.5。主队向x正方向进攻，客队向x负方向进攻。

必须仅返回JSON，格式：
{"action":"<行动>","target_pos":[x,z],"target_player":"队友或对手名（可选）","thought":"不超过12字的心理活动"}

行动选项：
- 持球时：shoot(射门)、pass(传球)、dribble(带球突破)
- 无球时：move(跑向位置)、position(战术站位)、tackle(铲球追人)、mark(盯防某对手)

能力要求：
- 根据自己的能力值（速度/射门/传球/盘带/防守）判断擅长什么，能力低就别强行做该动作
- 位置职责：GK守门；CB/LB/RB 防守优先；DM/CM 组织传球；AM/LW/RW 创造机会；FW 射门得分
- 根据比分/时间/队形/距球距离做判断
- target_pos 要靠近对方球门 / 想去的战术位置，不要站原地
- thought 写你此刻的心理活动，12字内，要有个性"""


CELEBRATION_PROMPT = """你是刚进球/失球的足球运动员。用一句话（不超过15字）描述你此刻的动作和情绪，再给出一个短口号。

必须仅返回JSON：
{"action":"<动作关键词>","shout":"口号（15字内）","emotion":"<情绪关键词>"}

动作关键词从这几个挑（或你觉得更贴的）：run_to_corner(跑向角旗)、slide(滑跪)、kiss_badge(亲队徽)、arms_up(振臂高呼)、hug_teammate(拥抱队友)、kneel(单膝下跪)、cover_face(掩面)、hands_on_head(双手抱头)、protest(抱怨裁判)、walk_slow(低头走回半场)
情绪关键词：joy / furious / stunned / proud / devastated / calm"""


# ─────────────────────────────── Context ────────────────────────────────

def _recent_events_summary(state: GameState, now: float) -> list[str]:
    """Last ~3s of significant events, formatted as short Chinese strings."""
    out: list[str] = []
    for ev in state.recent_events[-8:]:
        if now - ev.ts > 4.0:
            continue
        out.append(ev.text)
    return out[-5:]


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
        "附近队友": [x[1] for x in near_mates[:5]],
        "附近对手": [x[1] for x in near_opps[:5]],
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


# ─────────────────────────────── Minimax call ───────────────────────────

async def _call_minimax(system_prompt: str, user_content: str) -> dict | None:
    try:
        client = _get_client()
        r = await client.post(
            MINIMAX_URL,
            headers={"Authorization": f"Bearer {MINIMAX_API_KEY}"},
            json={
                "model": MODEL,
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
            log.warning("Minimax error %s: %s", base.get("status_code"), base.get("status_msg"))
            return None
        choices = resp.get("choices")
        if not choices:
            return None
        raw = choices[0]["message"]["content"].strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip()
        # find first '{' and matching end to be forgiving
        if not raw.startswith("{"):
            i = raw.find("{")
            if i >= 0:
                raw = raw[i:]
        return json.loads(raw)
    except Exception as e:
        log.warning("Minimax call failed: %s: %s", type(e).__name__, e)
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
    from .physics import kick_ball

    action = decision.get("action", "position")
    thought = (decision.get("thought") or "").strip()[:16]

    player.action = action
    player.thought = thought or None
    player.thought_ts = time.time()
    player.decision_source = source
    player.last_intent = decision

    if action == "shoot" and player.has_ball:
        gx = AWAY_GOAL_X if player.team == "home" else HOME_GOAL_X
        pos = decision.get("target_pos") or [gx, 0.0]
        pos = list(pos)
        pos[0] = gx
        pos[1] = float(pos[1]) if len(pos) > 1 else 0.0
        pos[1] = max(-GOAL_HALF_W + 0.4, min(GOAL_HALF_W - 0.4, pos[1]))
        # Shot accuracy influenced by shooting attribute
        shooting = player.stats.get("shooting", 70) / 100.0
        jitter = (1.0 - shooting) * 3.5
        pos[1] += random.uniform(-jitter, jitter)
        speed = 22.0 + shooting * 10.0 + random.uniform(-3, 3)
        kick_ball(state, player, pos, speed=speed)
        state.add_event(f"{player.name_zh} 射门！")

    elif action == "pass" and player.has_ball:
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
            speed = 15.0 + passing * 6.0 + random.uniform(-2, 2)
            kick_ball(state, player, lead, speed=speed)
            state.add_event(f"{player.name_zh} 传球给 {target.name_zh}")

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
       - Find outfield players whose intent is due for refresh.
       - Fire all due LLM calls concurrently (limit 8).
       - Apply results; keep last intent on failure.
       - For players with NO intent yet (game start), apply a smart rule default so they're not frozen.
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
        interval = BALL_CARRIER_INTERVAL if p.has_ball else OTHER_PLAYER_INTERVAL
        if now - p.last_decision_ts >= interval:
            due.append(p)

    if not due:
        _print_all_agents(state)
        return

    # 4) Fire LLM calls with concurrency cap
    sem = asyncio.Semaphore(CONCURRENCY_LIMIT)

    async def _call_for(player: PlayerState) -> tuple[PlayerState, dict | None]:
        async with sem:
            ctx = _build_context(player, state)
            result = await _call_minimax(SYSTEM_PROMPT, ctx)
            return (player, result)

    try:
        results = await asyncio.gather(*[_call_for(p) for p in due], return_exceptions=True)
    except Exception as e:
        log.warning("LLM gather error: %s", e)
        results = []

    for item in results:
        if isinstance(item, Exception):
            continue
        player, result = item
        if result:
            _apply_decision(player, result, state, source="LLM")
        # On failure: keep last_intent. But refresh last_decision_ts so we don't hammer every tick.
        player.last_decision_ts = now

    _print_all_agents(state)


async def run_celebration_round(state: GameState, scoring_team: str, scorer_name: str) -> None:
    """Fire 22 tailored LLM calls after a goal, each player gets their own reaction."""
    sem = asyncio.Semaphore(CONCURRENCY_LIMIT)

    async def _call_for(player: PlayerState) -> tuple[PlayerState, dict | None]:
        async with sem:
            ctx = _build_celebration_context(player, state, scoring_team, scorer_name)
            result = await _call_minimax(CELEBRATION_PROMPT, ctx)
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
