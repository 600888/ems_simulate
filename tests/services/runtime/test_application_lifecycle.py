import asyncio
from importlib import import_module
import json
import threading
from types import SimpleNamespace

from fastapi import FastAPI

import src.device_controller as controller_module


def test_concurrent_controller_requests_share_one_initialization(monkeypatch):
    calls = 0

    async def fake_import_device(self):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)

    monkeypatch.setattr(controller_module.DeviceController, "import_device", fake_import_device)
    monkeypatch.setattr(controller_module, "device_controller", None)
    monkeypatch.setattr(controller_module, "_device_controller_init_task", None)

    async def scenario():
        controllers = await asyncio.gather(*(controller_module.get_device_controller() for _ in range(12)))
        assert len({id(controller) for controller in controllers}) == 1
        assert calls == 1
        await controller_module.shutdown_device_controller()

    asyncio.run(scenario())


def test_database_device_import_does_not_block_event_loop(monkeypatch):
    controller = controller_module.DeviceController()
    worker_started = threading.Event()
    release_worker = threading.Event()

    def blocking_import():
        worker_started.set()
        assert release_worker.wait(timeout=2)

    monkeypatch.setattr(controller, "_import_device_from_db", blocking_import)

    async def scenario():
        import_task = asyncio.create_task(controller.import_device_from_db())
        await asyncio.to_thread(worker_started.wait, 1)

        # If import runs on the event loop, this coroutine cannot make progress.
        await asyncio.sleep(0)
        assert not import_task.done()

        release_worker.set()
        await import_task
        await controller.shutdown()

    asyncio.run(scenario())


def test_failed_background_initialization_keeps_web_online(monkeypatch):
    app_module = import_module("src.web.app")
    application = FastAPI()
    application.state.initialized = False
    application.state.initialization_error = None

    async def failing_controller(_application):
        raise RuntimeError("broken startup")

    monkeypatch.setattr(app_module, "_init_device_controller", failing_controller)

    async def scenario():
        await app_module._background_init(application)
        health = await app_module.health_check(SimpleNamespace(app=application))
        assert health["data"]["status"] == "failed"

    asyncio.run(scenario())

    assert application.state.initialized is False
    assert isinstance(application.state.initialization_error, RuntimeError)


def test_health_reports_current_device_while_database_import_is_running(monkeypatch):
    app_module = import_module("src.web.app")
    application = FastAPI()
    building_second_device = threading.Event()
    release_worker = threading.Event()
    channels = [
        {"id": 1, "name": "First device", "code": "first", "protocol_type": 1, "conn_type": 1},
        {"id": 2, "name": "Second device", "code": "second", "protocol_type": 1, "conn_type": 1},
    ]

    def build_device(builder, device_id, **_kwargs):
        if device_id == 2:
            building_second_device.set()
            assert release_worker.wait(timeout=5)
            raise RuntimeError("Device configuration is invalid")
        return builder.general_device

    monkeypatch.setattr(controller_module.ChannelService, "get_all_channels", lambda: channels)
    monkeypatch.setattr(controller_module.ChannelConfigurationService, "get_protocol_params", lambda *_: {"values": {}})
    monkeypatch.setattr(controller_module.ChannelConfigurationService, "get_runtime_security", lambda *_: {})
    monkeypatch.setattr(controller_module.GeneralDeviceBuilder, "makeGeneralDevice", build_device)
    monkeypatch.setattr(controller_module.Config, "data_source", controller_module.DataSource.Db)
    monkeypatch.setattr(controller_module, "device_controller", None)
    monkeypatch.setattr(controller_module, "_device_controller_init_task", None)

    async def scenario():
        request = SimpleNamespace(app=application)
        init_task = asyncio.create_task(app_module._init_device_controller(application))
        try:
            assert await asyncio.to_thread(building_second_device.wait, 3)
            assert not init_task.done()
            health = await app_module.health_check(request)
            assert health["data"]["status"] == "initializing"
            assert health["data"]["device_initialization"] == {
                "completed": 1,
                "total": 2,
                "current_device": "Second device",
                "failed": 0,
            }
        finally:
            release_worker.set()
            controller = await init_task
            loaded_devices = controller.get_device_name_list()
            await controller_module.shutdown_device_controller()

        health = await app_module.health_check(request)
        assert health["data"]["device_initialization"] == {
            "completed": 2,
            "total": 2,
            "current_device": None,
            "failed": 1,
        }
        assert loaded_devices == ["First device"]

    asyncio.run(scenario())


def test_lifespan_tracks_initialization_and_always_shuts_down(monkeypatch):
    app_module = import_module("src.web.app")
    application = FastAPI()
    events = []

    async def fake_background_init(app):
        events.append("initialized")
        app.state.initialized = True

    async def fake_shutdown(app):
        events.append("shutdown")
        app.state.initialized = False

    monkeypatch.setattr(app_module, "_background_init", fake_background_init)
    monkeypatch.setattr(app_module, "_shutdown_application", fake_shutdown)

    async def scenario():
        async with app_module.lifespan(application):
            await asyncio.sleep(0)
            assert application.state.initialized is True
        assert application.state.initialized is False

    asyncio.run(scenario())
    assert events == ["initialized", "shutdown"]


def test_api_request_waits_for_background_initialization():
    app_module = import_module("src.web.app")
    application = FastAPI()
    application.state.device_controller = None
    application.state.initialization_error = None
    request = SimpleNamespace(
        method="POST",
        url=SimpleNamespace(path="/api/devices/slave-id-list"),
        app=application,
    )

    async def scenario():
        async def initialize():
            await asyncio.sleep(0)
            application.state.device_controller = object()

        application.state.init_task = asyncio.create_task(initialize())

        async def call_next(_request):
            return "served"

        response = await app_module.initialization_guard(request, call_next)
        assert response == "served"

    asyncio.run(scenario())


def test_api_request_returns_503_after_initialization_failure():
    app_module = import_module("src.web.app")
    application = FastAPI()
    application.state.device_controller = None
    application.state.init_task = None
    application.state.initialization_error = RuntimeError("broken startup")
    request = SimpleNamespace(
        method="POST",
        url=SimpleNamespace(path="/api/devices/slave-id-list"),
        app=application,
    )

    async def scenario():
        async def call_next(_request):
            raise AssertionError("uninitialized API must not reach the route")

        response = await app_module.initialization_guard(request, call_next)
        assert response.status_code == 503
        assert json.loads(response.body)["code"] == 503

    asyncio.run(scenario())
