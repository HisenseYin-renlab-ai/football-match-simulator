"""Top-level prediction service glue."""
from __future__ import annotations

import numpy as np

from ..db import db
from .dixon_coles import TeamStrength, score_matrix, sample_score, win_probabilities, expected_goals
from .events import build_timeline
from .lineups import pick_lineup, load_coach_formation, load_sub_minutes


def _team_row(conn, team_id: int) -> dict:
    row = conn.execute(
        "SELECT id, name, name_zh, country_code, primary_color, secondary_color, attack, defense, elo_rating FROM teams WHERE id = ?",
        (team_id,),
    ).fetchone()
    if not row:
        raise ValueError(f"team id {team_id} not found")
    return dict(row)


def _players(conn, team_id: int) -> list[dict]:
    rows = conn.execute(
        """SELECT id, full_name, name_zh, position, jersey_number,
                  overall, pace, shooting, passing, dribbling, defending, physical,
                  xg_share, assist_share, aggression, is_starter, photo_url
             FROM players WHERE team_id = ?""",
        (team_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def predict_match(home_team_id: int, away_team_id: int, seed: int | None = None) -> dict:
    rng = np.random.default_rng(seed)
    with db() as conn:
        home = _team_row(conn, home_team_id)
        away = _team_row(conn, away_team_id)
        home_players = _players(conn, home_team_id)
        away_players = _players(conn, away_team_id)
        home_form = load_coach_formation(conn, home_team_id)
        away_form = load_coach_formation(conn, away_team_id)
        home_subs = load_sub_minutes(conn, home_team_id)
        away_subs = load_sub_minutes(conn, away_team_id)

    home_strength = TeamStrength(attack=home["attack"] or 1.0, defense=home["defense"] or 1.0)
    away_strength = TeamStrength(attack=away["attack"] or 1.0, defense=away["defense"] or 1.0)

    matrix = score_matrix(home_strength, away_strength)
    home_score, away_score = sample_score(matrix, rng)
    p_home_win, p_draw, p_away_win = win_probabilities(matrix)
    home_xg, away_xg = expected_goals(home_strength, away_strength)
    score_prob = float(matrix[home_score, away_score])

    home_starters, home_bench = pick_lineup(home_players, home_form)
    away_starters, away_bench = pick_lineup(away_players, away_form)

    timeline = build_timeline(
        home_score, away_score,
        home_starters, away_starters,
        home_bench, away_bench,
        home_subs, away_subs,
        rng,
    )

    def _player_dto(p: dict) -> dict:
        return {
            "id": p["id"],
            "name": p["full_name"],
            "name_zh": p.get("name_zh"),
            "position": p["position"],
            "jersey_number": p.get("jersey_number"),
            "overall": p.get("overall"),
            "photo_url": p.get("photo_url"),
        }

    return {
        "final_score": {"home": home_score, "away": away_score},
        "probability": score_prob,
        "win_probabilities": {"home": p_home_win, "draw": p_draw, "away": p_away_win},
        "home_team": {"id": home["id"], "name": home["name"], "name_zh": home["name_zh"],
                      "country_code": home["country_code"], "primary_color": home["primary_color"],
                      "secondary_color": home["secondary_color"]},
        "away_team": {"id": away["id"], "name": away["name"], "name_zh": away["name_zh"],
                      "country_code": away["country_code"], "primary_color": away["primary_color"],
                      "secondary_color": away["secondary_color"]},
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
        "timeline": timeline,
        "meta": {
            "home_xG": round(home_xg, 3),
            "away_xG": round(away_xg, 3),
            "most_likely_score": [int(x) for x in np.unravel_index(int(matrix.argmax()), matrix.shape)],
        },
    }
