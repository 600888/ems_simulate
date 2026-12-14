# EMS Simulate - Energy Management System Simulator

[简体中文](README.md) | [English](README.en.md)

EMS Simulate models the behavior of key devices in an energy management system (EMS) for testing and development. It supports Modbus TCP/RTU, IEC 60870-5-101/104, DL/T 645-2007, IEC 61850, DNP3, and OPC UA, and simulates data exchange with devices such as PCS converters, BMS controllers, meters, and circuit breakers.

> 📖 **[Online documentation](https://600888.github.io/ems_simulate/)**

---

## 🏪 Microsoft Store

EMS Simulate is available from the Microsoft Store for Windows 10/11.

[![Microsoft Store](resources/img/microsoft.png)](https://apps.microsoft.com/detail/9N3MMM0CH93F?hl=zh-cn&gl=CN&ocid=pdpshare)

> Click the image above or [open the Microsoft Store listing](https://apps.microsoft.com/detail/9N3MMM0CH93F?hl=zh-cn&gl=CN&ocid=pdpshare).

---

## Features

| Feature | Description |
|---------|-------------|
| **Multi-protocol integration** | Modbus TCP/RTU, IEC 60870-5-101/104, DL/T 645-2007, IEC 61850, DNP3, and OPC UA, with device simulation and client-side acquisition |
| **Device management** | Device groups and subgroups, channels and outstations, start/stop controls, and connection monitoring; batch copying with name, IP, and port offsets |
| **Point management** | YC/YX/YK/YT categories, point editing, Excel point-list import/export, protocol attributes, and runtime updates |
| **[Monitoring Center](docs/guide/device/monitoring-center.md)** | Track readings and sample status across devices, filter abnormal points, and inspect 30-minute trends and point relationships |
| **Data simulation** | Fixed values, random values, increments, decrements, sine waves, ramps, and pulses; per-point and batch configuration with live monitoring |
| **Reading and control** | Single-point, batch, and automatic background reads, plus remote control and setpoint operations supported by each protocol |
| **Point relationships** | Multiplication/addition coefficients, custom formulas, and cross-device point mapping |
| **Change tracking** | Timestamps, previous and new values, and change sources, including manual edits, simulation, mapping, protocol writes, and client reads |
| **Message analysis** | Sent and received messages, raw bytes, and decoded fields for troubleshooting communications |
| **IEC 61850 tools** | Data models and DataSets, MMS, GOOSE, Reports, Files, Setting Groups, Logs, SCL file management, and visual modeling |
| **OPC UA tools** | Address-space modeling, Excel points, simulation, native subscriptions, historical reads, events, MQTT/JSON publishing, certificates, security, and service-call logs |
| **Interface and runtime** | Vue 3 web interface, Tauri desktop app, Chinese/English UI, zoom controls, storage directory settings, and application logs |

## Architecture

![Architecture diagram](resources/img/architecture.png)

### Technology stack

| Layer | Technology |
|-------|------------|
| **Frontend** | Vue 3, TypeScript, Vite, Element Plus |
| **Backend** | Python 3.11+, FastAPI, SQLAlchemy |
| **Protocols** | pymodbus 3.12, c104, dlt645, pyiec61850-ng, pydnp3-pure, asyncua 2.0.1, aiomqtt, and an IEC 101 FT1.2 implementation |
| **Database** | SQLite (default) / MySQL |
| **Desktop shell** | Tauri v2 + Rust |

---

## Screenshots

### General features

#### Device and point management

1. **Main screen** — device group tree and device details

   ![Main screen and device group tree](resources/img/1.png)

2. **Add a device group**

   ![Add a device group](resources/img/2.png)

3. **Add a subgroup**

   ![Add a subgroup](resources/img/3.png)

4. **Add a device** — select its device type and protocol

   ![Add a device](resources/img/4.png)

5. **Expand a row to edit a point value**

   ![Expand a point and edit its value](resources/img/5.png)

6. **Choose a simulation mode** — random, step, or fixed value

   ![Configure point simulation](resources/img/6.png)

7. **Edit point details** — address, coefficients, decode code, and more

   ![Edit point details](resources/img/7.png)

#### Batch copying, outstations, and connections

Copy one or more devices with configurable name prefixes/suffixes and IP and port offsets. Use outstation management and connection monitoring to check communication status.

> ![](resources/img/device-copy.png)

> ![](resources/img/device-connections.png)

#### Point-list import and export

Configure points in bulk with an Excel template and export point lists. Sample spreadsheets are provided for [Modbus](data/point_csv/point_sample_modbus.xlsx), [IEC 104](data/point_csv/point_sample_iec104.xlsx), [DL/T 645](data/point_csv/point_sample_dlt645.xlsx), [DNP3](data/point_csv/point_sample_dnp3.xlsx), and [OPC UA](data/point_csv/point_sample_opcua.xlsx).

The shared Excel format, the [DL/T 698.45 meter sample](data/point_csv/point_sample_dlt698.xlsx), and the [OPC UA workbook](data/point_csv/point_sample_opcua.xlsx) accept a **simulate_method** column (also labeled 模拟方法). Blank cells and missing columns default to `Random`. OPC UA servers generate rules by NodeId. Overwriting updates only the imported points. Clients store the settings locally.

- Analog points and supported DL/T 698 numeric points accept `Random`, `FixedValue`, `AutoIncrement`, `AutoDecrement`, `SineWave`, `Ramp`, `Pulse` and `None`.
- Binary points accept `Random`, `FixedValue`, `Pulse` and `None`. Use `None` to leave the point unchanged during simulation.

![](resources/img/point-import-export.png)

#### Simulation configuration and live monitoring

Choose fixed, random, incrementing, decrementing, sine-wave, ramp, or pulse values. Configure parameters per point and select points for simulation in bulk.

![Point simulation settings](resources/img/simulate-config.png)

![Simulated data monitor](resources/img/simulate-monitor.png)

The client supports single-point, batch, and automatic background reads. Automatic reads continue when you switch pages; their status reappears when you return to the device page. Stopping a device ends its associated tasks.

> ![](resources/img/point-auto-read.png)

#### Monitoring Center

Open **Monitoring Center** in the sidebar and select **Add points**. You can select points across devices in one pass. For example, compare the outputs of two power converters with the grid meter total and check the PCS running state alongside the latest sample times.

![Monitoring Center showing eight points across four devices, power trends, and PCS status](resources/img/monitoring-center.png)

Filter for abnormal points to investigate offline devices, stale samples, and quality issues. Pin analog points to see up to 30 minutes of trends. Open a point’s details to check upstream inputs, downstream outputs, and formulas, or to write a value when the device is running and the point is writable. See the [Monitoring Center guide](docs/guide/device/monitoring-center.md).

#### Point mapping, formulas, and change tracking

Build formulas from multiple source points and map their results to target points, including across devices and protocols. Change history records timestamps, previous and new values, and sources to help trace simulation results and communication writes.

> ![](resources/img/point-mapping.png)

> ![](resources/img/point-change-history.png)

#### Application settings and logs

Switch between Chinese and English, adjust interface zoom, choose a storage directory, and inspect application logs.

> **Application settings** — interface, language, and storage options.
>
> ![](resources/img/settings.png)

> **Application logs** — log filters and details.
> ![](resources/img/logs.png)

---

### Protocol modules

The sections below cover configuration, data operations, and message inspection for each protocol. Protocols support **server/outstation** roles (simulated devices) and **client/master** roles (acquisition or control), with specific capabilities described under each module.

#### Modbus TCP / RTU

Modbus is widely used in industrial automation. This application supports both TCP network connections and RTU serial connections.

| Property | TCP | RTU |
|----------|-----|-----|
| Default port | 502 | — (serial) |
| Data operations | Read coils, discrete inputs, holding registers, and input registers; write to writable areas | Same as TCP |
| Decode codes | 8/16/32/64-bit values, byte order, and word swapping | Same as TCP |

##### Device configuration and data operations

![Modbus device configuration](resources/img/modbus-add.png)

![Modbus runtime parameters](resources/img/modbus-parameter.png)

![Modbus protocol operations](resources/img/modbus-operation.png)

> Supports all four Modbus data areas, with a decode-code system for different device layouts.

##### Message inspection

![Modbus messages](resources/img/modbus-message.png)

---

#### IEC 60870-5-104

A telecontrol protocol used for data exchange between substations and dispatch centers.

| Property | Description |
|----------|-------------|
| Default port | 2404 |
| Point categories | YC (measurements), YX (indications), YK (controls), YT (setpoints) |
| Quality descriptors | Standard quality bits such as IV/NT/SB/BL/OV |
| Causes of transmission | Periodic, spontaneous, general interrogation, and more |

##### Parameter configuration and four-category operations

![IEC 104 runtime parameters](resources/img/iec104-parameter.png)

![IEC 104 protocol operations](resources/img/iec104-operation.png)

> Supports YC/YX/YK/YT, ASDU type configuration and filtering, general interrogation, clock synchronization, and quality descriptors.

##### Message inspection

![IEC 104 messages](resources/img/iec104-message.png)

---

#### IEC 60870-5-101

The serial telecontrol counterpart to IEC 104. It shares ASDU handling, YC/YX/YK/YT point lists, quality descriptors, causes of transmission, and value conversion with IEC 104.

| Property | Description |
|----------|-------------|
| Transport | Serial port (master / outstation) |
| Link layer | FT1.2 fixed and variable frames, single-character acknowledgments, checksums, FCB/FCV |
| Address lengths | 1/2-byte link address, 1/2-byte COT, 1/2-byte common address, 1–3-byte IOA |
| Application functions | Class 1/2 polling, general interrogation, read commands, controls/setpoints, clock synchronization, spontaneous transmission |

> Unbalanced transmission is the default. Protocol runtime settings control address widths, response timeout, and polling interval.

##### Parameter configuration and data operations

> 📷 **IEC 101 configuration and operations** — serial port, link address, ASDU address widths, and YC/YX/YK/YT points.
![](resources/img/iec101-config.png)

##### Message inspection

> 📷 **IEC 101 messages** — FT1.2 sent/received frames and decoded link-layer and ASDU fields.
![](resources/img/iec101-message.png)

---

#### DL/T 645-2007

A Chinese power-industry communication standard for multifunction electricity meters and meter data acquisition.

| Property | Description |
|----------|-------------|
| Default port | 8899 |
| Data identifiers | Configure energy, power, voltage, current, and other values by DI |
| Coefficient conversion | Multiplication coefficient + addition coefficient → engineering value |

##### Meter configuration and read/write verification

![DL/T 645 device configuration](resources/img/dlt645-add.png)

![DL/T 645 operations](resources/img/dlt645-operation.png)

**DL/T 645 protocol test** — verify reads and coefficient conversion.

![DL/T 645 read and coefficient verification](resources/img/8.png)

> Resolves meter data identifiers, applies multiplication/addition coefficients to obtain engineering values, and provides client-side read verification.

##### Message inspection

![DL/T 645 messages](resources/img/dlt645-message.png)

---

#### IEC 61850

Device simulation and integration testing for digital substations, including MMS data access, GOOSE publishing/subscription, report control, file browsing, setting groups, and logs, along with SCL management and visual modeling.

| Module | Capabilities |
|--------|--------------|
| **MMS / Data Models** | Server-side modeling, client-side model discovery, tree browsing, data reads/writes, and model export |
| **Data Sets** | Browse members and read them in bulk |
| **GOOSE** | Publish, subscribe, inspect receive history, and capture/decode packets |
| **Reports** | Configure BRCB/URCB control blocks, enable/disable, trigger GI, and receive reports |
| **Files** | Browse remote directories and download files from a client |
| **Setting Groups** | Discover, read, select edit groups, write, confirm, and activate setting groups |
| **Logs** | Discover and enable/disable log control blocks; query logs by time range |
| **SCL file management** | Upload, preview, validate, import, and compare ICD/CID/SCD files |
| **Visual modeling** | Model projects; LD/LN/DO/DA editing; CDC templates; DataSet and control-block configuration; validation, versions, and publishing |

##### MMS, data models, and DataSets

![IEC 61850 device configuration](resources/img/iec61850-add.png)

![IEC 61850 MMS operations](resources/img/datamodel.png)

The client can discover and export models. DataSets organize points for batch reading.

📷 **DataSet and model export** — shows model export formats.

![](resources/img/model-export.png)

##### GOOSE publishing, subscription, and capture

![IEC 61850 GOOSE configuration](resources/img/goose.png)

![IEC 61850 GOOSE capture](resources/img/goose-catch.png)

##### Report control

![IEC 61850 report control and reception](resources/img/reports.png)

##### File service

![IEC 61850 remote file browsing and download](resources/img/files.png)

##### Setting Groups

Inspect setting-group control blocks, select an edit group, change and confirm settings, then activate the target group.

> 📷 **IEC 61850 Setting Groups** — active group, edit group, settings, and operation results.
>
> ![](resources/img/iec61850-setting-groups.png)

##### Logs

Manage log control blocks.

![](resources/img/iec61850-logs.png)

##### SCL file management and visual modeling

Preview, import, and compare SCL files. In the visual modeling workspace, create or import model projects; edit logical devices, logical nodes, and data objects; configure datasets and control blocks; validate models; save versions; and publish models.

![IEC 61850 SCL import and modeling](resources/img/iec61850-build.png)

##### Message inspection

**MMS messages**

![IEC 61850 MMS messages](resources/img/mms-package.png)

**GOOSE messages**

![IEC 61850 GOOSE message decoding](resources/img/goose-message.png)

**Report messages**

![IEC 61850 report message decoding](resources/img/report-packet.png)

---

#### DNP3

Supports **Master (client)** and **Outstation (server)** roles for DNP3 acquisition, event transmission, and control testing.

| Property | Description |
|----------|-------------|
| Transport and port | TCP, default port `20000`; TLS configuration is supported |
| Station settings | Local and remote station addresses, request timeout, retries, and reconnection |
| Point-list settings | Point index, static/event Variation, event Class, deadband, quality bits, and timestamps |
| Data acquisition | Class 0 integrity polling, Class 1/2/3 event reads, and single-point/batch reads |
| Event transmission | Configurable unsolicited responses, with received values and runtime metadata synchronized to points |
| Control | CROB binary controls and analog outputs, with Select/Operate and Direct Operate |
| Other operations | Time synchronization, counter freeze, and Excel point-list import |

##### Master/outstation configuration and data operations

![](resources/img/dnp3-operation.png)

##### Point attributes and event configuration

![](resources/img/dnp3-point-config.png)

##### Message inspection

> 📷 **DNP3 messages** — direction, link addresses, application function codes, object groups/variations, and raw bytes.
>
> ![](resources/img/dnp3-message.png)

---

#### OPC UA

Supports **Server** and **Client** roles for address-space modeling, variable reads/writes, simulation, subscriptions, historical queries, events, and security configuration.

| Property | Description |
|----------|-------------|
| Transport and endpoint | UA TCP, default port `4840`; example: `opc.tcp://127.0.0.1:4840/ems/` |
| Address space and points | NodeId, namespace URI, data type, initial value, write access; Excel preview/import/export and model import/export |
| Reads/writes and simulation | Browsing, variable access, quality and timestamps, fixed, random, pulse, sine, ramp and bidirectional step rules with external-write policies |
| Real-time subscriptions | Native OPC UA Subscription, sampling intervals, queues, deadbands, monitoring modes, and reconnection |
| History and events | Server-side SQLite history, client HistoryRead with pagination; event generation, subscriptions, filtering, and export |
| MQTT/JSON publishing | Server variable/event datasets, metadata, and key frames; anonymous MQTT brokers, QoS 0, mqtt/mqtts |
| Security and diagnostics | Application certificates, peer trust, message security, user roles, sessions, and actual service-call logs |

##### Endpoints and address space

Check the endpoint and running services. This server has loaded 27 variables.

![OPC UA Endpoint and runtime status](resources/img/opcua-runtime.png)

Check each variable’s NodeId, data type, initial value, and access level.

![OPC UA Address space and variable definitions](resources/img/opcua-address-space.png)

Select the DC bus voltage in the object tree to plot its waveform.

![OPC UA Objects and live variable values](resources/img/opcua-values.png)

##### Simulation and client reads/writes

After importing the workbook, review and adjust the simulation rule for each variable.

![OPC UA Simulation rules](resources/img/opcua-simulation.png)

The client writes 125 to the active power setpoint and reads back the same value with a `Good` status.

![OPC UA Client browsing and read/write](resources/img/opcua-client.png)

##### Subscriptions, history, and events

A client subscription shows live values, status codes, and source timestamps for six variables.

![OPC UA Client real-time subscriptions](resources/img/opcua-subscription.png)

Query stored raw values by node and time range.

![OPC UA Historical queries](resources/img/opcua-history.png)

Select an event source, severity threshold, and fields, then review the received events.

![OPC UA Event subscriptions](resources/img/opcua-events.png)

##### MQTT/JSON publishing

Configure the MQTT broker, PublisherId, and WriterGroup in the publisher settings.

![OPC UA MQTT/JSON publisher settings](resources/img/opcua-pubsub.png)

##### Certificates, security, and diagnostics

Review endpoints, application certificates, trusted peers, and user roles.

![OPC UA Certificates and security](resources/img/opcua-security.png)

Inspect active sessions and filter requests by service name or status code.

![OPC UA Sessions and service calls](resources/img/opcua-diagnostics.png)

> The built-in server provides raw historical reads; processed reads require remote ReadProcessed support. Client subscriptions use native OPC UA, while server publishing uses MQTT/JSON. UADP and MQTT DataSetReader are currently unsupported.

See the [OPC UA overview](docs/guide/protocols/opcua/index.md), [operation guide](docs/guide/protocols/opcua/operation.md), and [message and diagnostics guide](docs/guide/protocols/opcua/packet-view.md).

---

## Quick start

### Requirements

- Python >= 3.11
- Node.js >= 18
- uv, npm, and Git (some Python protocol dependencies are installed from Git repositories)

### Install dependencies

From the repository root, install Python dependencies and start the backend:

```bash
# If uv is not installed yet: pip install uv
uv sync --extra dev
uv run python start_back_end.py
```

In another terminal, start the frontend from the repository root:

```bash
cd front
npm install
npm run dev
```

Open the local address printed by Vite in a browser. See the [configuration guide](docs/guide/install/configuration.md) for backend settings.

### Build the Tauri desktop app

Windows builds require Rust, MSVC build tools, and the Tauri CLI. The repository script builds the frontend, Python backend, and desktop client:

```powershell
# Run from the repository root
uv sync --extra dev --extra build
npm install -g @tauri-apps/cli

# Build the Windows installer
.\scripts\build_tauri_windows.ps1
```

The script creates an MSI installer by default. See the [Windows build script](scripts/build_tauri_windows.ps1) for the MSIX entry point and additional tool requirements. For Linux, see the [Debian packaging and deployment guide](docs/guide/install/packaging_deb.md).

---

## Documentation

- 📚 **[Project documentation](docs/index.md)**: full usage guide and API reference
- **[Batch device copying](docs/guide/device/device-copy.md)**, **[Monitoring Center](docs/guide/device/monitoring-center.md)**, **[point mapping](docs/guide/point/mapping.md)**, **[formulas](docs/guide/point/formula.md)**, and **[change tracking](docs/guide/point/change-tracking.md)**
- **[Simulation settings](docs/guide/simulation/point-config.md)** and **[data monitoring and automatic reads](docs/guide/simulation/data-monitor.md)**
- 📦 **[Debian packaging and deployment guide](docs/guide/install/packaging_deb.md)**: build a deb package and deploy on Linux

---

## Core concepts

### Point types

The system supports four point types:

| Type | Code | Description | Typical use |
|------|------|-------------|-------------|
| **YC (measurement)** | frame_type=0 | Analog measurement | Voltage, current, power, temperature |
| **YX (indication)** | frame_type=1 | Binary status | Running state, fault flag |
| **YK (control)** | frame_type=2 | Binary command | Start/stop, open/close breaker |
| **YT (setpoint)** | frame_type=3 | Analog command | Power or temperature setpoint |

### Protocol types

| Protocol | Server | Client | Default port |
|----------|--------|--------|--------------|
| Modbus TCP | ✅ | ✅ | 502 |
| Modbus RTU | ✅ | ✅ | Serial |
| IEC 60870-5-104 | ✅ | ✅ | 2404 |
| IEC 60870-5-101 | ✅ | ✅ | Serial |
| DL/T 645-2007 | ✅ | ✅ | 8899 |
| DNP3 | ✅ (Outstation) | ✅ (Master) | 20000 |
| OPC UA | ✅ | ✅ | 4840 |
| IEC 61850 MMS | ✅ | ✅ | 102 |
| IEC 61850 GOOSE | ✅ (publish) | ✅ (subscribe) | — (Ethernet layer 2) |
| IEC 61850 Reports | ✅ | ✅ | Reuses the MMS connection |
| IEC 61850 Files | ✅ | ✅ | — |
| IEC 61850 Setting Groups | ✅ | ✅ | Reuses the MMS connection |
| IEC 61850 Logs | ✅ | ✅ | Reuses the MMS connection |

---

## Decode-code system

Decode codes specify how Modbus register data is interpreted, including data type, byte order, and bit width.

### Decode codes

Codes use `type-and-width_byte-order` names such as `INT8_AB`, `INT32_CDAB`, and `FLOAT32_CDAB`. The system supports 8/16/32/64-bit integers, 32-bit floats, and IEEE 754 doubles. Double codes are `DOUBLE_ABCDEFGH`, `DOUBLE_BADCFEHG`, `DOUBLE_GHEFCDAB`, and `DOUBLE_HGFEDCBA`. See the [decode-code reference](docs/guide/point/register-parsing.md) for the supported types and byte orders.

### Engineering-value conversion

YC and YT points support coefficient conversion:

```
engineering value = register value × multiplication coefficient + addition coefficient
register value = (engineering value - addition coefficient) ÷ multiplication coefficient
```

| Property | Description | Default |
|----------|-------------|---------|
| `mul_coe` | Multiplication coefficient | 1.0 |
| `add_coe` | Addition coefficient | 0.0 |

---

## Project structure

```
ems_simulate/
├── src/                        # Backend source
│   ├── config/                 # Configuration
│   │   ├── config.py          # Global settings
│   │   └── log/               # Logging settings
│   ├── data/                   # Data layer
│   │   ├── dao/               # Data access objects
│   │   └── service/           # Business services
│   ├── device/                 # Device simulators
│   │   ├── core/              # Core classes
│   │   │   ├── device.py      # Main Device class
│   │   │   ├── point/        # Point management and calculations
│   │   │   └── data/         # Data reading and export
│   │   ├── protocol/          # Protocol handlers
│   │   │   ├── base_handler.py      # Base classes
│   │   │   ├── modbus_handler.py    # Modbus
│   │   │   ├── iec104_handler.py    # IEC 104
│   │   │   ├── iec101_handler.py    # IEC 101
│   │   │   ├── dlt645_handler.py    # DL/T 645
│   │   │   ├── dnp3_handler.py      # DNP3 Master/Outstation
│   │   │   ├── opcua_handler.py     # OPC UA Server/Client
│   │   │   └── iec61850_handler.py  # IEC 61850
│   │   ├── simulator/         # Simulation controls
│   │   ├── factory/           # Device factory
│   │   └── types/             # Device types
│   ├── enums/                  # Enums and data structures
│   │   ├── modbus_register.py # Decode-code definitions
│   │   └── points/            # Point types
│   ├── proto/                  # Low-level protocol implementations
│   │   ├── pyModbus/          # Modbus server/client
│   │   ├── iec104/            # IEC 104 server/client
│   │   ├── iec101/            # IEC 101 FT1.2 master/outstation
│   │   ├── iec60870/           # Shared IEC 101/104 ASDU layer
│   │   ├── dlt645/            # DL/T 645 protocol library
│   │   ├── dnp3/              # DNP3 master/outstation, events, controls, TLS
│   │   ├── opcua/             # OPC UA / Subscription / History / Events / MQTT JSON
│   │   └── iec61850/          # IEC 61850 MMS/GOOSE/Reports/Files/SV
│   ├── modeling/               # IEC 61850 model projects, validation, versions
│   └── web/                    # Web API
│       └── api/
│           ├── device/        # Device control endpoints
│           ├── channel/       # Channel and protocol management
│           ├── point/         # Points and mapping endpoints
│           ├── modeling/      # IEC 61850 visual modeling endpoints
│           └── scl/           # SCL/ICD file management
├── front/                      # Vue 3 frontend source
│   ├── src/
│   │   ├── components/        # Components
│   │   ├── views/             # Pages
│   │   └── api/               # API wrappers
│   └── package.json
├── src-tauri/                  # Tauri desktop shell (Rust)
│   ├── src/
│   │   ├── lib.rs             # Tauri Builder
│   │   └── backend.rs         # Backend process management
│   └── tauri.conf.json
├── data/                       # SQLite database
├── start_back_end.py          # Backend entry point
├── pyproject.toml             # Python dependencies and settings
└── uv.lock                    # Python lockfile
```

---

## Development guide

### Add a device type

1. Create a device class under `src/device/types/`.
2. Inherit from the `Device` base class.
3. Optionally implement `setSpecialDataPointValues()`.

```python
from src.device.core.device import Device, DeviceType

class MyDevice(Device):
    def __init__(self):
        super().__init__()
        self.device_type = DeviceType.Other

    def setSpecialDataPointValues(self):
        # Define custom point relationships
        pass
```

### Add a protocol

1. Create a handler under `src/device/protocol/`.
2. Inherit from `ServerHandler` or `ClientHandler`.
3. Implement the abstract methods.

```python
from src.device.protocol.base_handler import ServerHandler

class MyProtocolHandler(ServerHandler):
    def initialize(self, config):
        pass

    async def start(self) -> bool:
        self._is_running = True
        return True

    async def stop(self) -> bool:
        self._is_running = False
        return True

    def read_value(self, point):
        pass

    def write_value(self, point, value):
        pass

    def add_points(self, points):
        pass
```

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)**. See [LICENSE](LICENSE).

## Contributing

Issues and pull requests are welcome!
