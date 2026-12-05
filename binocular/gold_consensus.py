"""Joint and marginal analysis of training/validation leaderboard candidates."""
from collections import Counter, defaultdict
import json
from statistics import mean
from typing import Literal

from pydantic import BaseModel, Field

from .gold_unified import GoldSignalFamily
from .gold_search import FILTERS, PARAMETERS
from .gold_presets import effective_config

RANK_KEYS = ("net", "profit_factor", "drawdown", "expectancy", "risk_adjusted")


class ConsensusQuery(BaseModel):
    period: Literal["train", "validation"] = "validation"
    metric: Literal["net", "profit_factor", "drawdown", "expectancy", "risk_adjusted"] = "net"
    top: int = Field(20, ge=1, le=1000)
    session: Literal["all", "Sydney", "Tokyo", "London", "New York"] | None = None
    family: GoldSignalFamily | None = None
    minimum_closed: int = Field(0, ge=0)
    maximum_drawdown: float | None = Field(None, ge=0)
    positive_validation: bool = False


class LeaderboardQuery(ConsensusQuery):
    period: Literal["train", "validation", "test"] = "train"
    metric: Literal["net","drawdown","drawdown_pct","risk_adjusted","return_pct","candidates","confirmed",
                    "rejected","expired","entries","longs","shorts","tp","sl","early","closed","win_rate",
                    "gross","fees","spread","slippage","funding","profit_factor","expectancy","losses",
                    "ending_equity"] = "net"
    descending: bool = True


def active_parameters(config, keys):
    ignored = set()
    if not config.enforce_min_net_rr:
        ignored.add("min_reward_risk")
    if not config.enforce_session_risk_limit:
        ignored.add("max_trades")
    return {key: getattr(config, key) for key in keys if key not in ignored}


def analyze(manifest, rows, query):
    keys = (*FILTERS, *(key for key in PARAMETERS if key in (manifest.get("search") or {}).get("axes", {})))
    accepted, seen = [], set()
    for row in rows:
        config = effective_config(manifest, row)
        signature = dict(config.model_dump(mode="json"))
        signature.pop("sessions", None)  # All candidates share the same session calendars.
        signature.update({key: None for key in PARAMETERS if key not in active_parameters(config, PARAMETERS)})
        token = json.dumps(signature, sort_keys=True)
        if token not in seen:
            seen.add(token)
            accepted.append((row, config, active_parameters(config, keys)))
        if len(accepted) >= query.top:
            break
    frequencies = defaultdict(lambda: defaultdict(list))
    pairs = defaultdict(list)
    filters = Counter()
    for row, config, active in accepted:
        net = row[query.period]["net"]
        for key, value in active.items():
            frequencies[key][value].append(net)
        pair = tuple((key, value) for key, value in active.items() if key not in FILTERS)
        pairs[pair].append(net)
        filters[tuple(getattr(config, key) for key in FILTERS)] += 1
    interactions = defaultdict(list)
    neighborhoods = defaultdict(lambda: defaultdict(dict))
    for row, _, active in accepted:
        items = tuple(active.items())
        net = row[query.period]["net"]
        for index, (name, value) in enumerate(items):
            for other, alternative in items[index+1:]:
                interactions[(name, value, other, alternative)].append(net)
            if type(value) in (int,float):
                signature = tuple(item for item in items if item[0] != name)
                neighborhoods[name][signature][value] = net
    neighboring_values = []
    for name, contexts in neighborhoods.items():
        for context in contexts.values():
            ordered = sorted(context)
            for left,right in zip(ordered,ordered[1:]):
                neighboring_values.append(dict(key=name,left=left,right=right,net_change=context[right]-context[left],
                                                positive_at_both=context[left]>0 and context[right]>0))
    pair_stats = [dict(left=name,left_value=value,right=other,right_value=alternative,count=len(nets),
                       net_mean=mean(nets)) for (name,value,other,alternative),nets in interactions.items() if len(nets)>1]
    parameters = []
    for key in keys:
        values = frequencies[key]
        eligible = sum(map(len, values.values()))
        alternatives = [dict(value=value, count=len(nets), percent=100*len(nets)/eligible,
                             net_min=min(nets), net_max=max(nets), net_mean=mean(nets))
                        for value, nets in sorted(values.items(), key=lambda item: -len(item[1]))]
        parameters.append(dict(key=key, eligible=eligible, values=alternatives))
    joint = [dict(settings=dict(values), count=len(nets), net_mean=mean(nets))
             for values, nets in pairs.items() if values]
    proposals = {}
    if accepted:
        original, base, _ = accepted[0]
        proposals["Highest-ranked original"] = dict(settings=active_parameters(base, keys), tested_result=original["id"])
        common = dict(zip(FILTERS, filters.most_common(1)[0][0]))
        marginal = {item["key"]: item["values"][0]["value"] for item in parameters
                    if item["values"] and item["key"] not in FILTERS}
        scored = [item for item in accepted if item[0][query.period].get("risk_adjusted") is not None]
        if scored:
            risk = max(scored,key=lambda item:item[0][query.period]["risk_adjusted"])
            proposals["Risk-adjusted original"] = dict(settings=risk[2], tested_result=risk[0]["id"])
        for name, settings in [("Most common filters", common), ("Consensus", marginal | common)]:
            candidate = type(base).model_validate(manifest["config"] | settings)
            settings = active_parameters(candidate, keys)
            existing = next((row["id"] for row, _, params in accepted if params == settings), None)
            proposals[name] = dict(settings=settings, tested_result=existing)
        if query.session and query.session != "all":
            proposals["Session-specific consensus"] = dict(settings=proposals["Consensus"]["settings"] |
                                                           {"session_filter": query.session})
    return dict(eligible=len(accepted), original_result=accepted[0][0]["id"] if accepted else None,
                parameters=parameters, proposals=proposals,
                interactions=sorted(pair_stats,key=lambda item:-item["count"])[:40],
                neighbors=sorted(neighboring_values,key=lambda item:(not item["positive_at_both"],abs(item["net_change"])))[:40],
                filters=[dict(settings=dict(zip(FILTERS, values)), count=count) for values, count in filters.most_common()],
                joint=sorted(joint, key=lambda value: (-value["count"], -value["net_mean"]))[:20],
                profitable_recurring=sorted((item for item in joint if item["count"]>1),
                                            key=lambda value: -value["net_mean"])[:20])
