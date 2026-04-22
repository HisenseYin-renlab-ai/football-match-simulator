"""Event timeline generator — goals, shots, cards, subs, corners.

Produces a DESIGN.md-compliant 90-minute timeline JSON from a final score
plus team rosters, FIFA attributes, and coach tactics.
"""
from __future__ import annotations

import numpy as np

# Goal-minute distribution (per 15-min bucket) — approximated from FIFA/UEFA stats.
GOAL_BUCKETS = [(0, 15, 0.11), (15, 30, 0.13), (30, 45, 0.15),
                (45, 60, 0.14), (60, 75, 0.17), (75, 90, 0.30)]

SHOT_METHODS = [
    ("header", 0.20),
    ("right_foot", 0.45),
    ("left_foot", 0.27),
    ("free_kick", 0.04),
    ("penalty", 0.04),
]


def sample_goal_minutes(n_goals: int, rng: np.random.Generator) -> list[int]:
    if n_goals == 0:
        return []
    probs = np.array([b[2] for b in GOAL_BUCKETS])
    probs = probs / probs.sum()
    minutes: list[int] = []
    for _ in range(n_goals):
        bucket_idx = rng.choice(len(GOAL_BUCKETS), p=probs)
        lo, hi, _ = GOAL_BUCKETS[bucket_idx]
        minutes.append(int(rng.integers(lo, hi)))
    minutes.sort()
    return minutes


def weighted_pick(items: list[dict], key: str, rng: np.random.Generator) -> dict:
    weights = np.array([max(float(p.get(key) or 0), 1e-6) for p in items])
    weights = weights / weights.sum()
    idx = rng.choice(len(items), p=weights)
    return items[idx]


def pick_scorer(starters: list[dict], rng: np.random.Generator) -> dict:
    outfielders = [p for p in starters if p["position"] != "GK"]
    return weighted_pick(outfielders, "xg_share", rng)


def pick_assist(starters: list[dict], scorer_id: int, method: str, rng: np.random.Generator) -> dict | None:
    if method in ("penalty", "free_kick"):
        return None
    candidates = [p for p in starters if p["id"] != scorer_id and p["position"] != "GK"]
    if not candidates or all((p.get("assist_share") or 0) == 0 for p in candidates):
        return None
    if rng.random() < 0.18:
        return None
    return weighted_pick(candidates, "assist_share", rng)


def pick_method(rng: np.random.Generator) -> str:
    methods = [m[0] for m in SHOT_METHODS]
    probs = np.array([m[1] for m in SHOT_METHODS])
    probs = probs / probs.sum()
    return methods[rng.choice(len(methods), p=probs)]


def generate_goals(
    n_home: int, n_away: int,
    home_starters: list[dict], away_starters: list[dict],
    rng: np.random.Generator,
) -> list[dict]:
    events: list[dict] = []
    for minute in sample_goal_minutes(n_home, rng):
        scorer = pick_scorer(home_starters, rng)
        method = pick_method(rng)
        assist = pick_assist(home_starters, scorer["id"], method, rng)
        events.append({
            "t": minute * 60 + int(rng.integers(0, 60)),
            "type": "goal", "team": "home",
            "scorer_id": scorer["id"], "scorer_name": scorer.get("name_zh") or scorer["full_name"],
            "assist_id": assist["id"] if assist else None,
            "assist_name": (assist.get("name_zh") or assist["full_name"]) if assist else None,
            "method": method,
        })
    for minute in sample_goal_minutes(n_away, rng):
        scorer = pick_scorer(away_starters, rng)
        method = pick_method(rng)
        assist = pick_assist(away_starters, scorer["id"], method, rng)
        events.append({
            "t": minute * 60 + int(rng.integers(0, 60)),
            "type": "goal", "team": "away",
            "scorer_id": scorer["id"], "scorer_name": scorer.get("name_zh") or scorer["full_name"],
            "assist_id": assist["id"] if assist else None,
            "assist_name": (assist.get("name_zh") or assist["full_name"]) if assist else None,
            "method": method,
        })
    return events


def generate_shots(
    n_goals: int, team: str, starters: list[dict], rng: np.random.Generator,
) -> list[dict]:
    total_shots = int(rng.poisson(max(n_goals * 4, 8)))
    events = []
    for _ in range(total_shots - n_goals):
        t = int(rng.integers(60, 90 * 60))
        shooter = pick_scorer(starters, rng)
        on_target = bool(rng.random() < 0.38)
        events.append({
            "t": t, "type": "shot_on" if on_target else "shot_off",
            "team": team,
            "player_id": shooter["id"],
            "player_name": shooter.get("name_zh") or shooter["full_name"],
        })
    return events


def generate_corners(team: str, rng: np.random.Generator) -> list[dict]:
    n = int(rng.poisson(5))
    return [
        {"t": int(rng.integers(60, 90 * 60)), "type": "corner", "team": team}
        for _ in range(n)
    ]


def generate_cards(starters: list[dict], team: str, rng: np.random.Generator) -> list[dict]:
    events: list[dict] = []
    for p in starters:
        agg = float(p.get("aggression") or 0.5)
        if rng.random() < agg * 0.08:
            events.append({
                "t": int(rng.integers(10 * 60, 90 * 60)),
                "type": "yellow_card", "team": team,
                "player_id": p["id"],
                "player_name": p.get("name_zh") or p["full_name"],
            })
    return events


def generate_substitutions(
    starters: list[dict], bench: list[dict], team: str,
    sub_minutes: list[int], rng: np.random.Generator,
) -> list[dict]:
    events: list[dict] = []
    if not bench:
        return events
    n_subs = min(3, len(bench))
    eligible_out = sorted(
        [p for p in starters if p["position"] != "GK"],
        key=lambda p: int(p.get("overall") or 0),
    )[:6]
    used_out: set[int] = set()
    used_in: set[int] = set()
    for i in range(n_subs):
        minute = int(sub_minutes[i % len(sub_minutes)] + rng.integers(-3, 4))
        minute = max(46, min(89, minute))
        out_candidates = [p for p in eligible_out if p["id"] not in used_out]
        in_candidates = [p for p in bench if p["id"] not in used_in and p["position"] != "GK"]
        if not out_candidates or not in_candidates:
            break
        out_p = out_candidates[0]
        in_p = max(in_candidates, key=lambda p: int(p.get("overall") or 0))
        used_out.add(out_p["id"])
        used_in.add(in_p["id"])
        events.append({
            "t": minute * 60,
            "type": "substitution", "team": team,
            "out_id": out_p["id"], "out_name": out_p.get("name_zh") or out_p["full_name"],
            "in_id": in_p["id"], "in_name": in_p.get("name_zh") or in_p["full_name"],
        })
    return events


def build_timeline(
    home_score: int, away_score: int,
    home_starters: list[dict], away_starters: list[dict],
    home_bench: list[dict], away_bench: list[dict],
    home_sub_minutes: list[int], away_sub_minutes: list[int],
    rng: np.random.Generator,
) -> list[dict]:
    events: list[dict] = []
    events += generate_goals(home_score, away_score, home_starters, away_starters, rng)
    events += generate_shots(home_score, "home", home_starters, rng)
    events += generate_shots(away_score, "away", away_starters, rng)
    events += generate_corners("home", rng)
    events += generate_corners("away", rng)
    events += generate_cards(home_starters, "home", rng)
    events += generate_cards(away_starters, "away", rng)
    events += generate_substitutions(home_starters, home_bench, "home", home_sub_minutes, rng)
    events += generate_substitutions(away_starters, away_bench, "away", away_sub_minutes, rng)
    events.sort(key=lambda e: e["t"])
    events.insert(0, {"t": 0, "type": "kickoff", "team": "home"})
    events.append({"t": 90 * 60 + 1, "type": "full_time"})
    return events
