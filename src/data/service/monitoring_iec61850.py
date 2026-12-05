"""Match registered IEC 61850 model points by their data attribute and FC."""

from src.enums.points.base_point import BasePoint
from src.proto.iec61850.defs.address import infer_fc_from_address, parse_ref
from src.proto.iec61850.plugins.datasets.catalog import normalize_point_ref, strip_fc_suffix


def point_key(address: str, fc: str | None) -> str | None:
    address, embedded_fc = strip_fc_suffix(address)
    address = normalize_point_ref(address)
    parts = parse_ref(address)
    if not parts or not parts[3]:
        return None
    constraint = (fc or embedded_fc or infer_fc_from_address(address)).upper()
    if constraint not in ("MX", "ST") or parts[3].split(".", 1)[0] in ("q", "t", "dU"):
        return None
    return f"{constraint}:{address}"


def model_points(device) -> dict[str, BasePoint]:
    if device is None or not getattr(device, "iec61850_model_loaded", False):
        return {}
    points = {}
    for point in device.point_manager.get_all_points():
        key = point_key(str(point.address), point.fc)
        if key is not None:
            points.setdefault(key, point)
    return points
