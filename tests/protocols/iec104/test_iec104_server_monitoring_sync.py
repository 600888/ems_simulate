"""Regression tests for IEC104ServerHandler monitoring point initialization and read sync (Issue #12)."""

from __future__ import annotations

import inspect
import sys
import types


def _ensure_c104():
    try:
        import c104  # type: ignore[import-not-found]

        return c104
    except ModuleNotFoundError:
        fake = types.ModuleType("c104")

        class FakePoint:
            pass

        class FakeQuality:
            def __init__(self, value: int = 0):
                self.value = value

            def __eq__(self, other: object) -> bool:
                return isinstance(other, FakeQuality) and self.value == other.value

        class FakeType:
            M_SP_NA_1 = "M_SP_NA_1"
            M_ME_NC_1 = "M_ME_NC_1"
            M_ME_ND_1 = "M_ME_ND_1"

        class FakeCommandMode:
            DIRECT = "DIRECT"
            SELECT_AND_EXECUTE = "SELECT_AND_EXECUTE"

        class FakeDouble(int):
            pass

        class FakeStep(int):
            pass

        fake.Point = FakePoint
        fake.Quality = FakeQuality
        fake.Type = FakeType
        fake.CommandMode = FakeCommandMode
        fake.Double = FakeDouble
        fake.Step = FakeStep
        fake.Server = object
        fake.Connection = object
        fake.Information = object
        fake.IncomingMessage = object
        fake.ResponseState = types.SimpleNamespace(SUCCESS=0)
        fake.ServerConnection = object
        fake.ServerConnectionState = types.SimpleNamespace(
            ESTABLISHED=1, ACTIVE=2, INACTIVE=3, CLOSED=4, FAILED=5
        )
        sys.modules["c104"] = fake
        return fake


def _ensure_protocol_pkg():
    import importlib.util
    import os

    if importlib.util.find_spec("dlt645") is None and "src.device.protocol" not in sys.modules:
        pkg = types.ModuleType("src.device.protocol")
        pkg.__path__ = [os.path.abspath("src/device/protocol")]
        sys.modules["src.device.protocol"] = pkg


c104 = _ensure_c104()
_ensure_protocol_pkg()

from src.device.protocol.iec104_handler import IEC104ServerHandler
from src.enums.point_data import Yc, Yx
from src.enums.points.iec104_quality import IEC104QualityDescriptor, encode_quality_for_c104


class FakeNativePoint:
    def __init__(self, io_address: int, point_type: object):
        self.io_address = io_address
        self.type = point_type
        self.value: object = False
        self.quality: object = c104.Quality(value=0)
        self.before_read_cb = None
        self.before_auto_transmit_cb = None

    def _validate_cb(self, cb):
        sig = inspect.signature(cb)
        params = list(sig.parameters.values())
        assert len(params) == 1 and params[0].name == "point", f"Invalid callback params: {params}"
        assert cb.__annotations__.get("point") is c104.Point, f"Unevaluated or wrong annotation: {cb.__annotations__}"
        assert cb.__annotations__.get("return") in (None, type(None)), f"Wrong return annotation: {cb.__annotations__}"

    def on_before_read(self, *, callable):
        self._validate_cb(callable)
        self.before_read_cb = callable

    def on_before_auto_transmit(self, *, callable):
        self._validate_cb(callable)
        self.before_auto_transmit_cb = callable


class FakeIEC104Server:
    def __init__(self, fail_ioas: set[int] | None = None):
        self.fail_ioas = fail_ioas or set()
        self.added: dict[tuple[int, int], FakeNativePoint] = {}
        self.command_callback = None

    def add_monitoring_point(self, io_address: int, point_type, report_ms: int = 1000, common_address: int = 1):
        if int(io_address) in self.fail_ioas:
            return None
        native = FakeNativePoint(int(io_address), point_type)
        self.added[(common_address, int(io_address))] = native
        return native

    def set_on_command_callback(self, callback):
        self.command_callback = callback


class DummyLog:
    def __init__(self):
        self.warnings: list[str] = []

    def warning(self, msg: str):
        self.warnings.append(msg)


def test_add_points_initializes_monitoring_point_value_and_quality():
    handler = IEC104ServerHandler(log=DummyLog())
    fake_server = FakeIEC104Server()
    handler._server = fake_server

    yx = Yx(rtu_addr="1", address="1", code="YX_1", name="YX1", value=1)
    yx.iec_quality = IEC104QualityDescriptor(substituted=True)

    handler.add_points([yx])

    native = fake_server.added[(1, 1)]
    assert native.value is True
    expected_quality = encode_quality_for_c104(yx.iec_quality, yx.frame_type)
    assert native.quality == c104.Quality(value=expected_quality)
    assert native.before_read_cb is not None
    assert native.before_auto_transmit_cb is not None


def test_before_read_and_auto_transmit_sync_updated_value_and_quality():
    handler = IEC104ServerHandler(log=DummyLog())
    fake_server = FakeIEC104Server()
    handler._server = fake_server

    yx = Yx(rtu_addr="1", address="1", code="YX_1", name="YX1", value=0)
    yc = Yc(rtu_addr="1", address="2", code="YC_1", name="YC1", value=42)
    handler.add_points([yx, yc])

    native_yx = fake_server.added[(1, 1)]
    native_yc = fake_server.added[(1, 2)]

    # Simulate application-side value/quality mutation without calling write_value()
    yx.value = 1
    yx.iec_quality = IEC104QualityDescriptor(blocked=True)
    native_yx.before_read_cb(native_yx)
    assert native_yx.value is True
    assert native_yx.quality == c104.Quality(value=encode_quality_for_c104(yx.iec_quality, yx.frame_type))

    yc.value = 99
    native_yc.before_auto_transmit_cb(native_yc)
    assert float(native_yc.value) == 99.0


def test_add_points_logs_warning_when_monitoring_point_registration_fails():
    log = DummyLog()
    handler = IEC104ServerHandler(log=log)
    handler._server = FakeIEC104Server(fail_ioas={5})

    yx = Yx(rtu_addr="1", address="5", code="YX_5", name="YX5", value=1)
    handler.add_points([yx])

    assert len(log.warnings) == 1
    assert "YX_5" in log.warnings[0]
