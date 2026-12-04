"""
The run configuration, in one file.

`portfolio/config.json` holds every parameter the reported results depend on:
the evaluation and search windows, the budget, execution lag, universe
filters, signal, weighting, regime, trading band and cost model. This module
turns it into the dataclasses the code uses.

    from portfolio.config import CONFIG
    CONFIG.start, CONFIG.end, CONFIG.signal, CONFIG.costs, ...

`verify_portfolio.py` checks that the file agrees with the dataclass
defaults, so a value changed in one place and not the other fails loudly.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass

from .optimizer import WeightParams
from .signals import SignalParams
from .trading import CostModel, TradeParams

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")


@dataclass(frozen=True)
class Config:
    raw: dict
    digest: str

    @property
    def version(self) -> str:
        return self.raw["version"]

    @property
    def start(self) -> str:
        return self.raw["window"]["backtest_start"]

    @property
    def end(self) -> str:
        return self.raw["window"]["backtest_end"]

    @property
    def search_start(self) -> str:
        return self.raw["window"]["search_start"]

    @property
    def search_end(self) -> str:
        return self.raw["window"]["search_end"]

    @property
    def budget(self) -> float:
        return float(self.raw["portfolio"]["budget"])

    @property
    def execution_lag(self) -> int:
        return int(self.raw["portfolio"]["execution_lag_days"])

    @property
    def signal(self) -> SignalParams:
        return SignalParams(**self.raw["signal"])

    @property
    def weights(self) -> WeightParams:
        return WeightParams(**self.raw["weights"])

    @property
    def trade(self) -> TradeParams:
        return TradeParams(**self.raw["trading"])

    @property
    def costs(self) -> CostModel:
        return CostModel(**self.raw["costs_bps"])

    @property
    def min_exposure(self) -> float:
        return float(self.raw["regime"]["min_exposure"])

    def universe(self, markets: tuple[str, ...] | None = None):
        from .strategies import UniverseParams
        u = dict(self.raw["universe"])
        u["markets"] = tuple(markets or u["markets"])
        return UniverseParams(**u)


def load(path: str = PATH) -> Config:
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    return Config(raw=json.loads(text),
                  digest=hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])


CONFIG = load()
