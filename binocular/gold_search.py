"""Validated search manifests shared by preview, execution, and result application."""
from bisect import bisect_right
from itertools import accumulate, product
from math import prod
from random import Random
from typing import Literal

from pydantic import BaseModel, Field, model_validator

FILTERS = ("enforce_min_net_rr", "enforce_session_risk_limit", "require_positive_net_reward")
PARAMETERS = (
    "min_reward_risk", "target_r", "confirmation_minutes", "atr_buffer", "value_area",
    "trailing_atr", "break_even_r", "atr_period", "bins", "max_trades",
    "loss_cooldown_minutes", "partial_fraction", "signal_family", "session_filter", "pivot_strength",
)
ADVANCED_BUDGET_LIMIT = 512
CONFIRM_AT = 200


class SearchOptions(BaseModel):
    mode: Literal["quick", "advanced", "grid"] = "quick"
    axes: dict[str, list[float | str]] = Field(default_factory=dict, max_length=len(PARAMETERS))
    include_filters: bool = True
    budget: int = Field(200, ge=1)
    seed: int = Field(0, ge=0, le=2**32-1)
    robust: bool = False
    walk_forward: bool = False
    minimum_trades: int = Field(10, ge=1, le=1000)
    confirmed_large_job: bool = False

    @model_validator(mode="after")
    def advanced_budget(self):
        if self.mode == "advanced" and self.budget > ADVANCED_BUDGET_LIMIT:
            raise ValueError(f"Advanced sampling budget must not exceed {ADVANCED_BUDGET_LIMIT}")
        return self


def search_plan(config, options):
    base = config.model_dump(mode="json")
    axes = {}
    if options.mode != "quick":
        for key, values in options.axes.items():
            if key not in PARAMETERS or not 1 <= len(values) <= 20:
                raise ValueError(f"Invalid search axis: {key}")
            canonical = [type(config).model_validate(base | {key: value}).model_dump()[key] for value in values]
            axes[key] = tuple(dict.fromkeys(canonical))
    flags = tuple(dict(zip(FILTERS, row)) for row in product((False, True), repeat=3))
    if options.mode != "quick" and not options.include_filters:
        flags = ({key: base[key] for key in FILTERS},)
    raw = len(flags) * (prod(map(len, options.axes.values())) if options.mode != "quick" else 1)
    blocks = []
    for flag in flags:
        block = {key: axes[key] for key in PARAMETERS if key in axes}
        # Record the configured baseline value for metrics even when the gate is off.
        # The threshold cannot change admission, but warnings can still reflect it.
        if not flag["enforce_min_net_rr"]:
            block.pop("min_reward_risk", None)
        if options.mode != "quick" and not flag["enforce_session_risk_limit"]:
            block.pop("max_trades", None)
        blocks.append((flag, block, prod(map(len, block.values()))))
    effective = sum(size for _, _, size in blocks)
    total = min(effective, options.budget) if options.mode == "advanced" else effective
    return raw, effective, total, blocks


def search_candidates(config, options, blocks, effective, offset_index=0):
    indexes = range(offset_index, effective)
    if options.mode == "advanced" and effective > options.budget:
        random = Random(options.seed)
        sampled = {}
        while len(sampled) < options.budget:
            sampled[random.randrange(effective)] = None
        indexes = sampled
    boundaries = tuple(accumulate(block[2] for block in blocks))
    base = config.model_dump(mode="json")
    for index in indexes:
        block_index = bisect_right(boundaries, index)
        offset = boundaries[block_index-1] if block_index else 0
        flags, axes, _ = blocks[block_index]
        value_index = index - offset
        settings = dict(flags)
        for key, values in reversed(tuple(axes.items())):
            value_index, digit = divmod(value_index, len(values))
            settings[key] = values[digit]
        yield type(config).model_validate(base | settings), settings


def refine_candidates(config, blocks, leaders):
    """Try adjacent axis values around training leaders, keeping their filter policies."""
    base = config.model_dump(mode="json")
    for settings in leaders:
        for flags, axes, _ in blocks:
            if any(settings[key] != value for key, value in flags.items()):
                continue
            for key, values in axes.items():
                index = values.index(settings[key])
                for neighbor in (index-1, index+1):
                    if 0 <= neighbor < len(values):
                        updated = settings | {key: values[neighbor]}
                        yield type(config).model_validate(base | updated), updated
