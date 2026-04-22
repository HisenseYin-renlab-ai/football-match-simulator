import os
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .db import init_db, db
from .predict.service import predict_match

app = FastAPI(title="Football Match Simulator", version="0.1.0")

# Serve player GLB models
_static_dir = os.path.join(os.path.dirname(__file__), "..", "static")
app.mount("/static", StaticFiles(directory=_static_dir), name="static")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class PredictContext(BaseModel):
    competition: str | None = None
    venue: str | None = None
    date: str | None = None


class PredictRequest(BaseModel):
    home_team_id: int
    away_team_id: int
    seed: int | None = None
    context: PredictContext | None = None


@app.on_event("startup")
def _startup() -> None:
    init_db()


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/teams")
def list_teams() -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT id, name, name_zh, country_code, primary_color, secondary_color, elo_rating FROM teams ORDER BY elo_rating DESC"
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
