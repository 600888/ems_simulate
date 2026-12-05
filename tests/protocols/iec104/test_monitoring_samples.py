import asyncio

import c104
import pytest

from src.device.protocol.iec104_handler import IEC104ClientHandler
from src.enums.point_data import Yc


@pytest.mark.asyncio
async def test_monitoring_uses_received_iec104_samples(free_tcp_port):
    server = c104.Server(ip="127.0.0.1", port=free_tcp_port, tick_rate_ms=50)
    station = server.add_station(common_address=1)
    native = station.add_point(io_address=12, type=c104.Type.M_ME_NC_1, report_ms=200)
    native.value = 50.25
    point = Yc(rtu_addr="1", address="0xC", code="frequency", iec_type_id="M_ME_NC_1", decode="FLOAT32_ABCD")
    handler = IEC104ClientHandler()
    handler.initialize({"ip": "127.0.0.1", "port": free_tcp_port, "slave_id_list": [1]})
    handler.add_points([point])
    assert handler.received_monitoring_sample(point) is None
    server.start()
    try:
        assert await handler.start()
        async with asyncio.timeout(5):
            while handler.received_monitoring_sample(point) is None:
                await asyncio.sleep(0.05)
        first = handler.received_monitoring_sample(point)
        assert first[:2] == (50.25, 0)
        assert first[2] is not None
        async with asyncio.timeout(5):
            while handler.received_monitoring_sample(point)[2] <= first[2]:
                await asyncio.sleep(0.05)
        assert handler.received_monitoring_sample(point)[0] == 50.25
    finally:
        await handler.stop()
        server.stop()
