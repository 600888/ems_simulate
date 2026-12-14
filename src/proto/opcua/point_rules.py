"""Translate point workbook methods to native OPC UA simulation rules."""

import math

from src.enums.point_data import SimulateMethod
from src.proto.opcua.core.feature_config import Rule
from src.proto.opcua.core.values import INTEGER_RANGES

_KINDS = {
    SimulateMethod.Random: "random",
    SimulateMethod.FixedValue: "fixed",
    SimulateMethod.SineWave: "sine",
    SimulateMethod.Ramp: "ramp",
    SimulateMethod.Pulse: "pulse",
    SimulateMethod.AutoIncrement: "step",
    SimulateMethod.AutoDecrement: "step",
}
_METHODS = {kind: method for method, kind in _KINDS.items() if kind != "step"}


def rule_method(rule: dict | None) -> str:
    if not rule or not rule.get("enabled", True):
        return SimulateMethod.NoSimulation.value
    if rule["kind"] == "step":
        return (SimulateMethod.AutoDecrement if rule.get("step", 1) < 0 else SimulateMethod.AutoIncrement).value
    return _METHODS[rule["kind"]].value


def point_rule(point: dict, previous: dict | None = None) -> dict | None:
    method = SimulateMethod(point["simulate_method"])
    if method == SimulateMethod.NoSimulation:
        return None
    kind = _KINDS[method]
    interval = max(50, point["sampling_interval_ms"])
    if point["data_type"] == "Boolean":
        lower, upper = 0, 1
    else:
        lower, upper = point["lower_limit"], point["upper_limit"]
        if point["data_type"] in INTEGER_RANGES:
            # The validated initial value guarantees a nonempty integer range.
            lo, hi = INTEGER_RANGES[point["data_type"]]
            lower, upper = max(lo, math.ceil(lower)), min(hi, math.floor(upper))

    previous = previous or {}
    same_kind = previous.get("kind") == kind
    step = abs(previous.get("step", 1)) if same_kind else 1
    return Rule(
        node_id=point["node_id"],
        kind=kind,
        minimum=lower,
        maximum=upper,
        value=point["initial_value"],
        interval_ms=interval,
        step=-(step or 1) if method == SimulateMethod.AutoDecrement else (step or 1),
        period_s=previous["period_s"] if same_kind and "period_s" in previous else max(10, 4 * interval / 1000),
        offset_s=previous.get("offset_s", 0) if same_kind else 0,
        write_policy=previous.get("write_policy", "pause"),
    ).model_dump()
