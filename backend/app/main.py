import os
import uuid
import asyncio
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .db import init_db, db
from .predict.service import predict_match
from .predict.lineups import pick_lineup, load_coach_formation
from .game.engine import build_game, run_game, games, running_tasks, stop_all_games, stop_game
from .game.ws_manager import manager

app = FastAPI(title="Football Match Simulator", version="0.2.0")

_static_dir = os.path.join(os.path.dirname(__file__), "..", "static")
app.mount("/static", StaticFiles(directory=_static_dir), name="static")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── request/response models ────────────────────────────────────────────────

class PredictContext(BaseModel):
    competition: str | None = None
    venue: str | None = None
    date: str | None = None


class PredictRequest(BaseModel):
    home_team_id: int
    away_team_id: int
    seed: int | None = None
    context: PredictContext | None = None


class GameStartRequest(BaseModel):
    home_team_id: int
    away_team_id: int


class GameSpeedRequest(BaseModel):
    speed_mult: float


# ─── startup ────────────────────────────────────────────────────────────────

@app.on_event("startup")
def _startup() -> None:
    init_db()


# ─── original endpoints (kept for compatibility) ────────────────────────────

@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/teams")
def list_teams() -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT id, name, name_zh, country_code, primary_color, secondary_color, elo_rating "
            "FROM teams ORDER BY elo_rating DESC"
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/teams/{team_id}/players")
def team_players(team_id: int) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            """SELECT id, full_name, name_zh, position, jersey_number, overall,
                      pace, shooting, passing, dribbling, defending, physical,
                      photo_url, is_starter
                 FROM players WHERE team_id = ? ORDER BY is_starter DESC, overall DESC""",
            (team_id,),
        ).fetchall()
    if not rows:
        raise HTTPException(404, f"no players for team {team_id}")
    return [dict(r) for r in rows]


@app.post("/predict")
def predict(req: PredictRequest) -> dict:
    try:
        return predict_match(req.home_team_id, req.away_team_id, seed=req.seed)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


# ─── LLM game endpoints ─────────────────────────────────────────────────────

def _fetch_team_and_players(conn, team_id: int) -> tuple[dict, list[dict], list[dict], str]:
    team_row = conn.execute(
        "SELECT id, name, name_zh, country_code, primary_color, secondary_color, elo_rating, "
        "attack, defense FROM teams WHERE id = ?",
        (team_id,),
    ).fetchone()
    if not team_row:
        raise ValueError(f"team {team_id} not found")
    team = dict(team_row)

    player_rows = conn.execute(
        """SELECT id, full_name, name_zh, position, jersey_number,
                  overall, pace, shooting, passing, dribbling, defending, physical,
                  is_starter, photo_url
             FROM players WHERE team_id = ? ORDER BY is_starter DESC, overall DESC""",
        (team_id,),
    ).fetchall()
    players = [dict(r) for r in player_rows]

    formation = load_coach_formation(conn, team_id)
    starters, bench = pick_lineup(players, formation)
    return team, starters, bench, formation


@app.post("/game/start")
async def game_start(req: GameStartRequest) -> dict:
    if req.home_team_id == req.away_team_id:
        raise HTTPException(400, "home and away teams must be different")

    # Cancel any in-flight matches before starting a new one so the LLM agents,
    # physics tick, and WS broadcasters from the previous game stop burning resources.
    await stop_all_games()

    match_id = str(uuid.uuid4())[:8]

    with db() as conn:
        home_team, home_starters, home_bench, home_form = _fetch_team_and_players(conn, req.home_team_id)
        away_team, away_starters, away_bench, away_form = _fetch_team_and_players(conn, req.away_team_id)

    state = build_game(
        match_id=match_id,
        home_team=home_team,
        away_team=away_team,
        home_players=home_starters,
        away_players=away_starters,
        home_formation=home_form,
        away_formation=away_form,
    )
    # Stash bench rosters on game state for substitution logic
    state.home_bench = home_bench
    state.away_bench = away_bench
    games[match_id] = state

    # Start game loop as background task; track so we can cancel it later
    running_tasks[match_id] = asyncio.create_task(run_game(match_id))

    def _player_dto(p: dict) -> dict:
        return {
            "id": p["id"],
            "name": p["full_name"],
            "name_zh": p.get("name_zh"),
            "position": p["position"],
            "jersey_number": p.get("jersey_number"),
            "overall": p.get("overall"),
            "pace": p.get("pace"),
            "shooting": p.get("shooting"),
            "passing": p.get("passing"),
            "dribbling": p.get("dribbling"),
            "defending": p.get("defending"),
            "physical": p.get("physical"),
            "photo_url": p.get("photo_url"),
        }

    return {
        "match_id": match_id,
        "home_team": home_team,
        "away_team": away_team,
        "lineups": {
            "home": {
                "formation": home_form,
                "starters": [_player_dto(p) for p in home_starters],
                "bench": [_player_dto(p) for p in home_bench],
            },
            "away": {
                "formation": away_form,
                "starters": [_player_dto(p) for p in away_starters],
                "bench": [_player_dto(p) for p in away_bench],
            },
        },
        "meta": {"home_xG": 0, "away_xG": 0},
        "timeline": [],
    }


@app.post("/game/{match_id}/stop")
async def game_stop(match_id: str) -> dict:
    await stop_game(match_id)
    return {"match_id": match_id, "stopped": True}


@app.post("/game/{match_id}/speed")
async def game_speed(match_id: str, req: GameSpeedRequest) -> dict:
    state = games.get(match_id)
    if state is None:
        raise HTTPException(404, f"match {match_id} not running")
    # Clamp: below 1× is pointless (server tick is 50ms wall-clock anyway);
    # above 8× the LLM decision cadence (0.5s wall) can't keep up.
    s = max(0.5, min(8.0, float(req.speed_mult)))
    state.speed_mult = s
    return {"match_id": match_id, "speed_mult": s}


@app.websocket("/ws/game/{match_id}")
async def ws_game(match_id: str, ws: WebSocket) -> None:
    if match_id not in games:
        await ws.close(code=4004)
        return

    await manager.connect(match_id, ws)
    try:
        while True:
            # receive() handles text, bytes, disconnect — more robust than receive_text()
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
    except Exception:
        pass
    finally:
        manager.disconnect(match_id, ws)
