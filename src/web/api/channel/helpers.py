"""通道模块 - 公共辅助函数"""

import asyncio
import os
from typing import Any

from src.config.config import Config
from src.data.service.channel_configuration_service import ChannelConfigurationService
from src.data.service.channel_service import ChannelService
from src.data.service.point_mapping_service import PointMappingService
from src.device.factory.general_device_builder import GeneralDeviceBuilder
from src.device.types.circuit_breaker import CircuitBreaker
from src.device.types.general_device import GeneralDevice
from src.device.types.pcs import Pcs
from src.enums.modbus_def import ProtocolType
from src.web.api.exceptions import NotFoundError
from src.web.log import log


def get_device_builder(channel_id: int, channel_code: str) -> GeneralDeviceBuilder:
    """根据通道编码选择设备构建器"""
    code_upper = channel_code.upper()
    if "PCS" in code_upper:
        return GeneralDeviceBuilder(channel_id=channel_id, device=Pcs())
    elif "BREAKER" in code_upper:
        return GeneralDeviceBuilder(channel_id=channel_id, device=CircuitBreaker())
    else:
        return GeneralDeviceBuilder(channel_id=channel_id, device=GeneralDevice())


def configure_builder_network(builder, conn_type, protocol_type, ip, port, channel_data):
    """配置构建器的网络/串口参数"""
    if conn_type in [0, 3]:  # 串口
        builder.setDeviceSerialConfig(
            serial_port=channel_data.get("com_port", ""),
            baudrate=channel_data.get("baud_rate", 9600),
            databits=channel_data.get("data_bits", 8),
            stopbits=channel_data.get("stop_bits", 1),
            parity=channel_data.get("parity", "E"),
        )
    elif protocol_type in [
        ProtocolType.Iec104Client,
        ProtocolType.Iec101Client,
        ProtocolType.ModbusTcpClient,
        ProtocolType.Dlt645Client,
        ProtocolType.Iec61850Client,
        ProtocolType.Dnp3Client,
        ProtocolType.OpcUaClient,
        ProtocolType.Dlt698Client,
        ProtocolType.Dlt698Server,
    ]:
        builder.setDeviceNetConfig(port=port, ip=ip)
    else:
        builder.setDeviceNetConfig(
            port=port,
            ip=ip or Config.DEFAULT_IP,
        )

    # IEC 61850: 传递 IED 模型名称 (从通道配置的 model_name 字段获取，对应 ICD 文件中的 IED name)
    if protocol_type in (ProtocolType.Iec61850Server, ProtocolType.Iec61850Client):
        model_name = channel_data.get("model_name")
        if model_name:
            builder.setDeviceModelName(model_name)
        # v2.0: 传递 ICD 文件路径
        icd_path = channel_data.get("icd_path")
        if icd_path:
            builder.setDeviceIcdPath(icd_path)

    channel_id = channel_data.get("id")
    if channel_id:
        builder.setDeviceRuntimeConfig(
            ChannelConfigurationService.get_protocol_params(
                channel_id,
                channel_data.get("protocol_type", 1),
                conn_type,
            )["values"]
        )
        builder.setDeviceSecurityConfig(ChannelConfigurationService.get_runtime_security(channel_id))


def is_client_protocol(protocol_type) -> bool:
    """判断是否为客户端协议"""
    return protocol_type in [
        ProtocolType.ModbusTcpClient,
        ProtocolType.Iec104Client,
        ProtocolType.Iec101Client,
        ProtocolType.Dlt645Client,
        ProtocolType.Iec61850Client,
        ProtocolType.Dnp3Client,
        ProtocolType.OpcUaClient,
        ProtocolType.Dlt698Client,
    ]


async def reload_device_instance(
    device_controller,
    channel_id: int,
    is_start: bool = True,
    scl_result: Any = None,
    *,
    use_point_table_methods: bool = False,
):
    """重载/重启设备实例

    Args:
        device_controller: 设备控制器
        channel_id: 通道 ID
        is_start: 是否启动设备
        scl_result: 可选，预先解析的 SclImportResult。提供时跳过 ICD 文件重新解析。
        use_point_table_methods: Excel 全量替换时采用导入的模拟方法，其他设置照常恢复。
    """
    get_device_by_id = getattr(device_controller, "get_device_by_id", None)
    old_device = get_device_by_id(channel_id) if callable(get_device_by_id) else None
    old_auto_read_status = old_device.get_auto_read_status() if old_device is not None else {}
    previous_auto_read_config = (
        old_device.auto_read_manager.current_config()
        if old_device is not None and old_auto_read_status.get("state") == "running"
        else None
    )
    previous_simulation_config = (
        old_device.simulation_controller.snapshot_configuration() if old_device is not None else None
    )
    was_simulating = old_device.isSimulationRunning() if old_device is not None else False
    channel = await asyncio.to_thread(ChannelService.get_channel_by_id, channel_id)
    if not channel:
        raise NotFoundError(f"通道 {channel_id} 不存在")

    device_name = channel["name"]
    channel_code = channel["code"]
    channel_protocol_type = ChannelService.get_protocol_type(channel)
    port = channel.get("port", Config.DEFAULT_PORT)
    ip = channel.get("ip", Config.DEFAULT_IP)

    conn_type = channel.get("conn_type", 1)

    log.info(
        f"Preparing to reload device {device_name}. "
        f"Protocol: {channel_protocol_type}, ConnType: {conn_type}, "
        f"IP: {ip}, Port: {port}"
    )

    def build_device():
        """Build and hydrate a device away from the ASGI event loop."""
        builder = get_device_builder(channel_id, channel_code)
        configure_builder_network(builder, conn_type, channel_protocol_type, ip, port, channel)

        device = builder.makeGeneralDevice(
            device_id=channel_id,
            device_name=device_name,
            protocol_type=channel_protocol_type,
            is_start=is_start,
        )
        if device is None:
            raise RuntimeError(f"无法为协议 {channel_protocol_type} 创建设备 {device_name}")
        device.name = device_name

        # 普通重载/程序启动只恢复设备与 ICD 路径，不自动加载模型。
        # scl_result 仅在用户主动执行 ICD 导入时传入，属于显式加载操作。
        if scl_result is not None and channel_protocol_type in (
            ProtocolType.Iec61850Server,
            ProtocolType.Iec61850Client,
        ):
            icd_path = channel.get("icd_path")
            if icd_path and os.path.exists(icd_path):
                try:
                    device.load_iec61850_model(icd_path, scl_result=scl_result)
                    log.info(f"用户导入 ICD 时显式加载模型: {icd_path}")
                except Exception as load_err:
                    log.warning(f"用户导入 ICD 时加载模型失败: {load_err}")
        return device

    new_device = await asyncio.to_thread(build_device)

    same_protocol = old_device is not None and old_device.protocol_type == channel_protocol_type
    if same_protocol and previous_simulation_config is not None:
        if use_point_table_methods:
            for settings in previous_simulation_config.values():
                settings.pop("simulate_method", None)
        await asyncio.to_thread(
            new_device.simulation_controller.restore_configuration,
            previous_simulation_config,
            defer_missing=channel_protocol_type in (ProtocolType.Iec61850Server, ProtocolType.Iec61850Client),
        )

    # 需要在新实例启动前停止旧实例（释放端口/连接）的场景
    needs_stop_before_start = is_start and (
        is_client_protocol(channel_protocol_type)
        or channel_protocol_type == ProtocolType.Iec61850Server
        or channel_protocol_type == ProtocolType.Dnp3Server
        or channel_protocol_type == ProtocolType.Iec101Server
        or channel_protocol_type == ProtocolType.OpcUaServer
        or channel_protocol_type == ProtocolType.Dlt698Server
    )
    if needs_stop_before_start:
        await device_controller.remove_device_by_id(channel_id)

    if is_start and is_client_protocol(channel_protocol_type):
        if channel_protocol_type == ProtocolType.Iec61850Client:
            # IEC61850 客户端: 使用 start() 后台线程连接，而非仅启动数据更新线程
            started = await new_device.start()
            if channel_protocol_type in (ProtocolType.OpcUaClient, ProtocolType.Dlt698Client) and not started:
                raise RuntimeError(f"客户端启动失败: {new_device.protocol_handler.last_error}")
        else:
            # Modbus/其他客户端：先连接服务器，再启动数据更新线程
            started = await new_device.start()
            if channel_protocol_type in (ProtocolType.OpcUaClient, ProtocolType.Dlt698Client) and not started:
                raise RuntimeError(f"客户端启动失败: {new_device.protocol_handler.last_error}")
    elif is_start and channel_protocol_type == ProtocolType.Iec61850Server:
        # IEC61850 服务端: 需要显式启动 MMS 服务器
        # 注意: IEC61850 服务器不在 is_client_protocol 中，
        # 必须单独处理，否则 reload_device_instance(is_start=True) 不会启动服务器
        await new_device.start()
        log.info(f"IEC 61850 服务端已启动: {device_name}")
    elif is_start and channel_protocol_type == ProtocolType.Dnp3Server:
        # DNP3 服务端（Outstation）: 不在 is_client_protocol 中，需显式启动监听
        await new_device.start()
        log.info(f"DNP3 服务端已启动: {device_name}")
    elif is_start and channel_protocol_type == ProtocolType.Iec101Server:
        await new_device.start()
        log.info(f"IEC101 从站已启动: {device_name}")
    elif is_start and channel_protocol_type in (ProtocolType.OpcUaServer, ProtocolType.Dlt698Server):
        if not await new_device.start():
            raise RuntimeError(f"服务端启动失败: {new_device.protocol_handler.last_error}")

    if not needs_stop_before_start:
        # 非启动场景（或无需先停的启动场景）：新实例已构建完成，
        # 此时再替换旧实例，避免删除-重建空窗期内接口报"设备不存在"
        await device_controller.remove_device_by_id(channel_id)

    device_controller.device_list.append(new_device)
    device_controller.device_map[new_device.name] = new_device

    # 重建设备后必须恢复映射计算器的 Controller 引用。设备可能已经由
    # new_device.start() 启动过计算器，因此 set_device_provider() 也需要支持
    # 对运行中计算器重载映射并重新订阅当前内存中的新测点。
    mappings = await asyncio.to_thread(PointMappingService.get_all_mappings)
    await asyncio.to_thread(new_device.set_device_provider, device_controller, mappings)

    if is_start and previous_auto_read_config is not None:
        await new_device.start_auto_read(previous_auto_read_config)

    if is_start and same_protocol and was_simulating and new_device.is_protocol_running():
        new_device.startSimulation()

    log.info(f"设备 {device_name} 实例已更新 (启动状态: {is_start})")
    return new_device


def increment_ip(ip: str, offset: int) -> str:
    """递增IP地址的最后一个段"""
    if offset <= 0:
        return ip
    try:
        parts = ip.split(".")
        if len(parts) != 4:
            return ip
        last_octet = int(parts[3])
        new_last_octet = last_octet + offset
        if new_last_octet > 255:
            new_last_octet = new_last_octet % 256
        parts[3] = str(new_last_octet)
        return ".".join(parts)
    except Exception:
        return ip


def apply_ip_offsets(start_ip: str, offsets: list[int], index: int) -> str:
    """按起始 IP 与各段独立偏移生成第 index 台设备的 IP。

    index 从 1 开始，第 index 台设备第 k 段 = start_ip[k] + offsets[k] * (index - 1)。
    段值按 256 进制从第 4 段向第 1 段进位；第 1 段溢出视为超出 IPv4 范围。
    """
    try:
        parts = [int(p) for p in start_ip.split(".")]
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"无效的起始IP: {start_ip}") from exc
    if len(parts) != 4 or any(not (0 <= p <= 255) for p in parts):
        raise ValueError(f"无效的起始IP: {start_ip}")
    if len(offsets) != 4:
        raise ValueError("IP偏移必须包含4个段的偏移量")

    values = [parts[k] + offsets[k] * (index - 1) for k in range(4)]
    for k in range(3, 0, -1):
        if values[k] > 255:
            values[k - 1] += values[k] // 256
            values[k] %= 256
    if values[0] > 255:
        raise ValueError(f"起始IP {start_ip} 偏移后第 {index} 台设备超出 IPv4 范围")
    return ".".join(str(v) for v in values)
