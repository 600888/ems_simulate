"""Simulation method names shared by the Excel point importers."""

from src.enums.point_data import SimulateMethod

METHOD_LABELS = {
    SimulateMethod.Random: "随机模拟",
    SimulateMethod.NoSimulation: "不模拟",
    SimulateMethod.FixedValue: "定值模拟",
    SimulateMethod.Pulse: "脉冲模拟",
    SimulateMethod.AutoIncrement: "自增模拟",
    SimulateMethod.AutoDecrement: "自减模拟",
    SimulateMethod.SineWave: "正弦波模拟",
    SimulateMethod.Ramp: "斜坡模拟",
}
BINARY_METHODS = {SimulateMethod.Random, SimulateMethod.NoSimulation, SimulateMethod.FixedValue, SimulateMethod.Pulse}
METHOD_HEADERS = ("simulate_method", "模拟方法", "模拟方式")


def method_labels(binary: bool) -> list[str]:
    return [label for method, label in METHOD_LABELS.items() if not binary or method in BINARY_METHODS]


def add_simulation_column(sheet) -> None:
    from openpyxl.worksheet.datavalidation import DataValidation

    letter = sheet.cell(1, sheet.max_column + 1, "模拟方法").column_letter
    sheet.column_dimensions[letter].width = 18
    choices = method_labels(binary=sheet.title in ("遥信", "遥控"))
    validation = DataValidation(type="list", formula1=f'"{",".join(choices)}"', allow_blank=True)
    validation.prompt = "留空默认为随机模拟"
    validation.showInputMessage = True
    sheet.add_data_validation(validation)
    validation.add(f"{letter}2:{letter}1048576")


def parse_simulate_method(value: object, *, binary: bool = False) -> str:
    text = "" if value is None else str(value).strip().casefold()
    if not text:
        return SimulateMethod.Random.value
    for method, label in METHOD_LABELS.items():
        if binary and method not in BINARY_METHODS:
            continue
        short = label.removesuffix("模拟") if method != SimulateMethod.NoSimulation else label
        if text in (label, short, method.value.casefold(), method.name.casefold()):
            return method.value
    raise ValueError(f"模拟方法“{value}”无效，可选{'、'.join(method_labels(binary))}")
