"""Realistic action-outcome probability model.

This module is the **single source of truth** for "what's the chance X happens"
in the simulator. It maps a player's stats to realistic per-action probabilities.

Today: derives from FIFA-style attributes (pace/shooting/passing/dribbling/defending).
Tomorrow: drop in real scraped data (FBref / Transfermarkt) by setting
`stats_real` on PlayerState directly — the rest of the engine reads it via
`get_prob(player, key)` and never touches FIFA stats again.

Data sources we'd ideally scrape (per player):
  - shot_conversion   — goals / shots from last season
  - shots_on_target_pct
  - pass_accuracy     — completed passes / attempted
  - key_passes_per_90
  - dribble_success   — successful dribbles / attempted
  - tackle_success
  - aerial_duels_won_pct
  - save_pct          — for GKs only

Until we have that, derive_stats_real() approximates them from FIFA attributes
using the empirical relationships from public datasets.
"""
from __future__ import annotations


def derive_stats_real(stats: dict, role: str = "MF") -> dict:
    """Approximate real-world probability profile from FIFA-style stats.

    All values are probabilities in [0, 1] unless otherwise noted.
    """
    pace      = stats.get("pace", 70) / 100.0
    shooting  = stats.get("shooting", 70) / 100.0
    passing   = stats.get("passing", 70) / 100.0
    dribbling = stats.get("dribbling", 70) / 100.0
    defending = stats.get("defending", 70) / 100.0
    physical  = stats.get("physical", 70) / 100.0

    profile = {
        # Shooting — empirically a 90-rated FIFA shooter has ~25% shot→goal in good positions
        "shot_conversion":      0.04 + shooting * 0.22,
        "shot_on_target_pct":   0.30 + shooting * 0.45,
        "shot_long_range_factor": 0.4 + shooting * 0.3,   # multiplier for shots > 25m

        # Passing — short pass success high, long pass scales with skill
        "short_pass_accuracy":  0.78 + passing * 0.18,
        "long_pass_accuracy":   0.40 + passing * 0.45,
        "through_pass_accuracy": 0.30 + passing * 0.50,
        "cross_accuracy":       0.25 + passing * 0.35,

        # Dribbling — duel success against an "average" defender (def=0.7)
        "dribble_vs_avg_def":   0.30 + dribbling * 0.45,
        # Skill differential bias used in 1v1 challenges (caller supplies opponent skill)
        "duel_skill_weight":    dribbling,

        # Defending
        "tackle_clean_pct":     0.20 + defending * 0.45,
        "tackle_foul_pct":      0.40 - defending * 0.20,  # bad defenders foul more
        "interception_radius_m": 1.2 + defending * 0.8,
        "duel_def_weight":      defending,

        # GK-specific
        "save_rate_easy":       0.85 + defending * 0.10 if role == "GK" else 0.0,
        "save_rate_corner":     0.30 + defending * 0.45 if role == "GK" else 0.0,
        "save_rate_penalty":    0.18 + defending * 0.15 if role == "GK" else 0.0,
        "claim_cross_pct":      0.45 + defending * 0.35 if role == "GK" else 0.0,

        # Physical
        "stamina_decay_rate":   1.0 - physical * 0.40,    # higher physical = slower decay
        "aerial_win_pct":       0.30 + physical * 0.45,

        # Pace
        "max_speed_mps":        7.0 * (0.7 + pace * 0.5),
        "acceleration":         5.0 + pace * 5.0,         # m/s^2 burst

        # Composite — used for choosing penalty taker, etc.
        "composite_attack":     (shooting * 0.4 + dribbling * 0.4 + pace * 0.2),
        "composite_defense":    (defending * 0.6 + physical * 0.3 + pace * 0.1),
    }
    return profile


def get_prob(player, key: str, default: float = 0.5) -> float:
    """Fetch a probability for a player. Lazy-derives if missing."""
    if not player.stats_real:
        player.stats_real = derive_stats_real(player.stats, getattr(player, "role", "MF"))
    return player.stats_real.get(key, default)


# ─────────────────────── Outcome roll helpers ──────────────────────────

def roll_shot_outcome(shooter, distance_m: float, angle_factor: float,
                      gk_save_rate: float) -> str:
    """Decide one of: goal | saved | off | post | blocked.
    Returns the outcome label; caller translates to physics behaviour.
    """
    import random
    base_goal = get_prob(shooter, "shot_conversion") * 1.5
    if distance_m > 25:
        base_goal *= get_prob(shooter, "shot_long_range_factor")
    elif distance_m < 8:
        base_goal *= 1.4
    base_goal *= (1 - angle_factor * 0.4)
    base_goal *= (1 - gk_save_rate * 0.6)
    p_goal = max(0.04, min(0.55, base_goal))

    r = random.random()
    if r < p_goal:                                      return "goal"
    if r < p_goal + (1 - p_goal) * 0.35:                return "saved"
    if r < p_goal + (1 - p_goal) * 0.80:                return "off"
    if r < p_goal + (1 - p_goal) * 0.88:                return "post"
    return "blocked"


def roll_pass_outcome(kicker, pass_type: str = "short", distance_m: float = 10.0) -> bool:
    """True if pass reaches the receiver cleanly. Caller still does offside check etc."""
    import random
    if pass_type == "short":     base = get_prob(kicker, "short_pass_accuracy")
    elif pass_type == "long":    base = get_prob(kicker, "long_pass_accuracy")
    elif pass_type == "through": base = get_prob(kicker, "through_pass_accuracy")
    elif pass_type == "cross":   base = get_prob(kicker, "cross_accuracy")
    else:                        base = get_prob(kicker, "short_pass_accuracy")
    # Falls off with distance
    base *= max(0.5, 1 - max(0, distance_m - 15) / 60)
    return random.random() < base


def roll_duel(attacker, defender) -> bool:
    """True = attacker wins (keeps ball / completes dribble)."""
    import random
    a = get_prob(attacker, "duel_skill_weight")
    d = get_prob(defender, "duel_def_weight")
    p = max(0.15, min(0.85, 0.5 + (a - d) * 0.6))
    return random.random() < p
