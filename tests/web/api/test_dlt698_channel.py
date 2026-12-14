"""DL/T 698 channel creation through the managed API."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from dlt698 import transport
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.data.model.base import Base
from src.data.service.dlt698_service import Dlt698Service
from src.enums.modbus_def import ProtocolType
from src.proto.dlt698.schema import Dlt698Config
from src.web.api.channel.router import create_channel, update_channel
from src.web.api.dlt698.router import save_config
from src.web.api.exceptions import ValidationError
from src.web.api.schemas.channel import ChannelCreateRequest, ChannelUpdateRequest


@pytest.fixture
def channel_request(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    for module in (
        "dao.channel_dao",
        "service.channel_service",
        "service.channel_configuration_service",
        "service.dlt698_service",
    ):
        monkeypatch.setattr(f"src.data.{module}.local_session", sessions)
    monkeypatch.setattr("src.device.core.device.Device.initLog", lambda self: None)
    monkeypatch.setattr("src.device.core.device.Device.set_device_provider", lambda *args: None)
    monkeypatch.setattr("src.data.service.point_mapping_service.PointMappingService.get_all_mappings", lambda: [])
    controller = SimpleNamespace(device_list=[], device_map={})
    try:
        yield SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(device_controller=controller)))
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("config", [{"role": "server"}, {}])
async def test_serial_slave_creates_meter_and_listens(monkeypatch, channel_request, config):
    serial_server = AsyncMock()
    monkeypatch.setattr("src.proto.dlt698.runtime.AsyncServer", lambda *args, **kwargs: serial_server)
    req = ChannelCreateRequest(
        code="meter",
        name="meter",
        protocol_type=8,
        conn_type=3,
        com_port="COM5",
        baud_rate=9600,
        data_bits=8,
        stop_bits=1,
        parity="E",
        dlt698_config={**config, "server_address": "010147804870"},
    )
    result = await create_channel(req, channel_request)
    saved = Dlt698Service.config(result.data["channel_id"])
    assert saved.role == "server"
    assert saved.server_address == "010147804870"
    device = channel_request.app.state.device_controller.device_map["meter"]
    assert device.protocol_type == ProtocolType.Dlt698Server
    handler = device.protocol_handler
    try:
        assert await handler.start()
        assert handler.runtime.state == "listening"
        serial_server.start_serial_configured.assert_awaited_once()
        port, options, *_ = serial_server.start_serial_configured.await_args.args
        assert port == "COM5"
        assert (options.baud_rate, options.data_bits) == (9600, 8)
        assert options.parity == transport.SerialParity.even
        assert options.stop_bits == transport.SerialStopBits.one
    finally:
        await handler.stop()


@pytest.mark.asyncio
async def test_edit_uses_new_connection_mode_and_rejects_explicit_conflicts(channel_request):
    req = ChannelCreateRequest(code="meter", name="meter", protocol_type=8, conn_type=0, com_port="COM5")
    result = await create_channel(req, channel_request)
    channel_id = result.data["channel_id"]
    assert Dlt698Service.config(channel_id).role == "client"
    await update_channel(
        ChannelUpdateRequest(channel_id=channel_id, conn_type=3, dlt698_config={}, defer_runtime_reload=True),
        channel_request,
    )
    assert Dlt698Service.config(channel_id).role == "server"
    with patch("src.web.api.dlt698.router.refresh", new=AsyncMock()):
        await save_config(channel_id, Dlt698Config(client_address=22), channel_request)
    saved = Dlt698Service.config(channel_id)
    assert (saved.role, saved.client_address) == ("server", 22)
    with pytest.raises(ValidationError, match="协议角色"):
        await update_channel(
            ChannelUpdateRequest(channel_id=channel_id, dlt698_config={"role": "client"}), channel_request
        )
    assert Dlt698Service.config(channel_id) == saved
