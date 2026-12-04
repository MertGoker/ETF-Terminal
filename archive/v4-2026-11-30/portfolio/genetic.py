"""
Parameter search by genetic algorithm — the fourth component we write
ourselves, and the one that most needs guarding against itself.

A genetic algorithm turned loose on two years of weekly data is an
overfitting machine. It will find the lookback window that happened to
catch one rally and present it as a discovery. Four constraints keep it
honest, and all four are design decisions rather than implementation
details:

  * **A small, discrete space.** Nine parameters, each with three to five
    sensible values, all of them defensible before seeing any result. No
    continuous knobs to grind into the noise.
  * **In-sample only.** The search sees one window and is frozen before the
    evaluation window begins. The frozen parameters are written to disk with
    a timestamp so the separation can be audited rather than asserted.
  * **A fitness that charges for complexity.** Information ratio against
    cash, penalised for turnover. A parameter set that wins by trading more
    does not win.
  * **The baseline competes.** The hand-chosen defaults are seeded into the
    initial population. If the search cannot beat the parameters a person
    would have picked, that is the finding, and it is reported rather than
    hidden.

Complexity: O(G · P · B) for G generations, P population and B the cost of
one backtest. B itself is O(W · (n·d + n² + k·m²)) over W decision weeks —
the signal scan, the covariance, and the weight solve. Measured timings are
in `bench_runtime.py`.
"""
from __future__ import annotations

import json
import os
import random
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .backtest import run_backtest
from .metrics import information_ratio, summarise
from .optimizer import WeightParams
from .signals import SignalParams
from .trading import TradeParams

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = os.path.join(HERE, "_cache", "frozen_params.json")

# The search space. Every value here is one a person could argue for before
# running anything, which is the point — the algorithm picks among
# defensible options, it does not invent them.
SPACE: dict[str, list] = {
    "mom_lookback":  [126, 189, 252],
    "mom_skip":      [0, 10, 21],
    "vol_lookback":  [42, 63, 126],
    "vol_penalty":   [0.0, 0.25, 0.5, 0.75, 1.0],
    "trend_lookback": [100, 150, 200],
    "n_hold":        [10, 15, 20, 30],
    "max_weight":    [0.06, 0.08, 0.10, 0.15],
    "band":          [0.01, 0.02, 0.04],
    "min_exposure":  [0.2, 0.4, 0.6, 1.0],
}


def space_size() -> int:
    n = 1
    for v in SPACE.values():
        n *= len(v)
    return n


@dataclass
class Genome:
    genes: dict
    fitness: float = float("-inf")
    detail: dict = field(default_factory=dict)

    def split(self) -> tuple[SignalParams, WeightParams, TradeParams, float]:
        g = self.genes
        sig = SignalParams(mom_lookback=g["mom_lookback"], mom_skip=g["mom_skip"],
                           vol_lookback=g["vol_lookback"], vol_penalty=g["vol_penalty"],
                           trend_lookback=g["trend_lookback"])
        wts = WeightParams(n_hold=g["n_hold"], max_weight=g["max_weight"],
                           risk_budget="erc")
        trd = TradeParams(band=g["band"])
        return sig, wts, trd, g["min_exposure"]

    def as_dict(self) -> dict:
        return {"genes": self.genes, "fitness": round(self.fitness, 5), **self.detail}


def random_genome(rng: random.Random) -> Genome:
    return Genome({k: rng.choice(v) for k, v in SPACE.items()})


def baseline_genome() -> Genome:
    """The hand-chosen defaults, entered as a competitor."""
    return Genome({"mom_lookback": 252, "mom_skip": 21, "vol_lookback": 63,
                   "vol_penalty": 0.5, "trend_lookback": 200, "n_hold": 20,
                   "max_weight": 0.10, "band": 0.02, "min_exposure": 0.4})


def crossover(a: Genome, b: Genome, rng: random.Random) -> Genome:
    return Genome({k: (a.genes[k] if rng.random() < 0.5 else b.genes[k]) for k in SPACE})


def mutate(g: Genome, rng: random.Random, rate: float = 0.2) -> Genome:
    genes = dict(g.genes)
    for k, choices in SPACE.items():
        if rng.random() < rate:
            genes[k] = rng.choice(choices)
    return Genome(genes)


# --------------------------------------------------------------------------
def evaluate(genome: Genome, book, strategy_cls, universe, cash_index,
             cash_returns, start, end, turnover_penalty: float = 0.015) -> float:
    """
    Fitness: information ratio against cash, less a charge for turnover.

    Using the ratio rather than the return is deliberate — a parameter set
    that doubles both return and volatility has discovered leverage, not
    skill, and should not out-rank one that did neither.
    """
    sig, wts, trd, min_exp = genome.split()
    try:
        st = strategy_cls(universe=universe, signal=sig, weights=wts,
                          cash_index=cash_index)
        if hasattr(st, "min_exposure"):
            st.min_exposure = min_exp
        res = run_backtest(book, st, start, end, trade_params=trd,
                           execution_lag=1, cash_returns=cash_returns)
    except Exception as exc:
        genome.detail = {"error": str(exc)[:80]}
        return float("-inf")

    if len(res.returns) < 10:
        return float("-inf")

    cash_periodic = cash_index.reindex(res.equity.index).ffill().pct_change().dropna()
    ir = information_ratio(res.returns, cash_periodic)
    if not np.isfinite(ir):
        return float("-inf")

    turns = float(res.turnover.sum())
    score = ir - turnover_penalty * turns
    rep = summarise(res)
    genome.detail = {"ir": round(float(ir), 4), "turnover": round(turns, 2),
                     "cagr": round(rep["cagr"], 4),
                     "maxDrawdown": round(rep["maxDrawdown"], 4),
                     "periods": rep["periods"]}
    return float(score)


def search(book, strategy_cls, universe, cash_index, cash_returns,
           start, end, population: int = 16, generations: int = 8,
           elite: int = 3, seed: int = 7, verbose: bool = True) -> dict:
    """
    Run the search over one window and return the frozen result.

    Nothing here looks past `end`. The caller is responsible for making sure
    `end` precedes whatever period the winner will later be judged on.
    """
    rng = random.Random(seed)
    t0 = time.time()

    pop = [baseline_genome()] + [random_genome(rng) for _ in range(population - 1)]
    history, evaluations = [], 0

    for gen in range(1, generations + 1):
        for g in pop:
            if g.fitness == float("-inf") or not g.detail:
                g.fitness = evaluate(g, book, strategy_cls, universe,
                                     cash_index, cash_returns, start, end)
                evaluations += 1
        pop.sort(key=lambda x: x.fitness, reverse=True)
        best = pop[0]
        history.append({"generation": gen, "best": round(best.fitness, 5),
                        "median": round(float(np.median([g.fitness for g in pop
                                                         if np.isfinite(g.fitness)] or [np.nan])), 5),
                        **best.detail})
        if verbose:
            print(f"   gen {gen:>2}  best {best.fitness:+.4f}  "
                  f"IR {best.detail.get('ir', float('nan')):+.3f}  "
                  f"turnover {best.detail.get('turnover', float('nan')):.1f}")

        if gen == generations:
            break
        survivors = pop[:elite]
        children = []
        while len(children) < population - elite:
            a, b = rng.sample(pop[:max(elite + 1, population // 2)], 2)
            children.append(mutate(crossover(a, b, rng), rng))
        pop = survivors + children

    pop.sort(key=lambda x: x.fitness, reverse=True)
    winner, base = pop[0], None
    for g in pop:
        if g.genes == baseline_genome().genes:
            base = g
            break
    if base is None:
        base = baseline_genome()
        base.fitness = evaluate(base, book, strategy_cls, universe,
                                cash_index, cash_returns, start, end)
        evaluations += 1

    out = {
        "frozenAt": pd.Timestamp.utcnow().isoformat(timespec="seconds"),
        "window": {"start": str(start), "end": str(end)},
        "spaceSize": space_size(),
        "evaluations": evaluations,
        "seconds": round(time.time() - t0, 1),
        "population": population,
        "generations": generations,
        "winner": winner.as_dict(),
        "baseline": base.as_dict(),
        "beatBaseline": bool(winner.fitness > base.fitness),
        "history": history,
    }
    os.makedirs(os.path.dirname(FROZEN), exist_ok=True)
    with open(FROZEN, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1, ensure_ascii=False)
    return out


def load_frozen() -> dict | None:
    if not os.path.exists(FROZEN):
        return None
    with open(FROZEN, encoding="utf-8") as fh:
        return json.load(fh)
