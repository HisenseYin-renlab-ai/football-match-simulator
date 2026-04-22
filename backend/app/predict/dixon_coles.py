"""Dixon-Coles score distribution.

λ_home = exp(α_home - β_away + γ)
λ_away = exp(α_away - β_home)
P(x, y) = Poisson(x; λ_h) * Poisson(y; λ_a) * τ(x, y)

τ is the Dixon-Coles low-score correction (x, y ∈ {0, 1}).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

RHO = -0.12
HOME_ADV = 0.25
MAX_GOALS = 8


def _tau(x: int, y: int, lam_h: float, lam_a: float, rho: float = RHO) -> float:
    if x == 0 and y == 0:
        return 1 - lam_h * lam_a * rho
    if x == 0 and y == 1:
        return 1 + lam_h * rho
    if x == 1 and y == 0:
        return 1 + lam_a * rho
    if x == 1 and y == 1:
        return 1 - rho
    return 1.0


def _poisson_pmf(k: int, lam: float) -> float:
    return math.exp(-lam) * lam**k / math.factorial(k)


@dataclass
class TeamStrength:
    attack: float
    defense: float


def score_matrix(
    home: TeamStrength,
    away: TeamStrength,
    home_advantage: float = HOME_ADV,
    max_goals: int = MAX_GOALS,
) -> np.ndarray:
    lam_h = math.exp(math.log(home.attack) - math.log(away.defense) + home_advantage)
    lam_a = math.exp(math.log(away.attack) - math.log(home.defense))
    mat = np.zeros((max_goals + 1, max_goals + 1))
    for x in range(max_goals + 1):
        for y in range(max_goals + 1):
            mat[x, y] = _poisson_pmf(x, lam_h) * _poisson_pmf(y, lam_a) * _tau(x, y, lam_h, lam_a)
    mat = np.clip(mat, 1e-12, None)
    mat /= mat.sum()
    return mat


def expected_goals(home: TeamStrength, away: TeamStrength, home_advantage: float = HOME_ADV) -> tuple[float, float]:
    lam_h = math.exp(math.log(home.attack) - math.log(away.defense) + home_advantage)
    lam_a = math.exp(math.log(away.attack) - math.log(home.defense))
    return lam_h, lam_a


def sample_score(matrix: np.ndarray, rng: np.random.Generator) -> tuple[int, int]:
    flat = matrix.flatten()
    idx = rng.choice(len(flat), p=flat)
    x, y = divmod(idx, matrix.shape[1])
    return int(x), int(y)


def most_likely_score(matrix: np.ndarray) -> tuple[int, int]:
    idx = int(np.argmax(matrix))
    return divmod(idx, matrix.shape[1])


def win_probabilities(matrix: np.ndarray) -> tuple[float, float, float]:
    home_win = float(np.tril(matrix, -1).sum())
    draw = float(np.trace(matrix))
    away_win = float(np.triu(matrix, 1).sum())
    return home_win, draw, away_win
