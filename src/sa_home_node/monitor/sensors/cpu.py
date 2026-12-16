from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from sa_home_node.monitor.models import KIND_CPU, SensorReading

log = logging.getLogger(__name__)

SENSORS_TIMEOUT_S = 10
HWMON_ROOT = Path("/sys/class/hwmon")

_PRIMARY_CPU_CHIPS = frozenset(
    {
        "coretemp",
        "k10temp",
        "zenpower",
        "zenergy",
        "x86_pkg_temp",
        "cpu_thermal",
        "soc_thermal",
        "bcm2835_thermal",
        "rockchip_thermal",
        "sun8i_thermal",
        "armada_thermal",
        "exynos_thermal",
        "scpi_sensors",
    }
)
_FALLBACK_CPU_CHIPS = frozenset({"acpitz"})
_EXCLUDED_CHIPS = frozenset(
    {
        "nvme",
        "drivetemp",
        "iwlwifi",
        "nouveau",
        "amdgpu",
        "radeon",
        "jc42",
        "spd5118",
    }
)
_PACKAGE_RE = re.compile(r"^Package\s+id\s+(\d+)$", re.IGNORECASE)


def _chip_base(chip: str) -> str:
    lowered = chip.strip().lower()
    for sep in ("-isa-", "-pci-", "-acpi-", "-virtual-", "-i2c-"):
        if sep in lowered:
            return lowered.split(sep, 1)[0]
    return lowered


def _chip_tier(chip: str) -> int | None:
    base = _chip_base(chip)
    if base in _EXCLUDED_CHIPS or base.startswith("iwlwifi"):
        return None
    if base in _PRIMARY_CPU_CHIPS or base.startswith("cpu"):
        return 0
    if base in _FALLBACK_CPU_CHIPS:
        return 1
    return 2


def _select_chip_entries(items: list[tuple[str, list[tuple[str, float]]]]) -> list[tuple[str, list[tuple[str, float]]]]:
    tiered: list[tuple[int, str, list[tuple[str, float]]]] = []
    for chip, readings in items:
        if not readings:
            continue
        tier = _chip_tier(chip)
        if tier is not None:
            tiered.append((tier, chip, readings))
    if not tiered:
        return []
    best_tier = min(tier for tier, _, _ in tiered)
    return [(chip, readings) for tier, chip, readings in tiered if tier == best_tier]


def _package_index(label: str) -> int | None:
    match = _PACKAGE_RE.match(label.strip())
    return int(match.group(1)) if match else None


def _socket_reading(socket_index: int, temperatures: list[float], now: datetime) -> SensorReading:
    return SensorReading(
        component_id=f"cpu:{socket_index}",
        kind=KIND_CPU,
        label=f"CPU {socket_index}",
        temperature_c=max(temperatures),
        taken_at=now,
    )


def _readings_from_chip_groups(
    groups: list[tuple[str, list[tuple[str, float]]]], now: datetime
) -> list[SensorReading]:
    selected = _select_chip_entries(groups)
    if not selected:
        return []
    sockets: dict[int, list[float]] = {}
    next_index = 0
    for _chip, entries in selected:
        explicit_packages = [idx for label, _ in entries if (idx := _package_index(label)) is not None]
        if len(explicit_packages) > 1:
            current_socket: int | None = None
            for label, temp in entries:
                pkg = _package_index(label)
                if pkg is not None:
                    current_socket = pkg
                target = current_socket if current_socket is not None else next_index
                sockets.setdefault(target, []).append(temp)
            next_index = max(sockets) + 1
            continue
        socket_idx = explicit_packages[0] if explicit_packages else next_index
        while socket_idx in sockets:
            socket_idx += 1
        sockets[socket_idx] = [temp for _, temp in entries]
        next_index = max(next_index, socket_idx + 1)
    return [_socket_reading(idx, sockets[idx], now) for idx in sorted(sockets)]


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def read_hwmon_cpu(root: Path, now: datetime) -> list[SensorReading]:
    if not root.is_dir():
        return []
    groups: list[tuple[str, list[tuple[str, float]]]] = []
    for hwmon_dir in sorted(root.iterdir()):
        if not hwmon_dir.is_dir():
            continue
        chip = _read_text(hwmon_dir / "name")
        if not chip:
            continue
        entries: list[tuple[str, float]] = []
        for input_file in sorted(hwmon_dir.glob("temp*_input")):
            raw = _read_text(input_file)
            if not raw:
                continue
            try:
                temp_c = float(raw) / 1000.0
            except ValueError:
                continue
            label_file = input_file.with_name(input_file.name.replace("_input", "_label"))
            entries.append((_read_text(label_file), temp_c))
        if entries:
            groups.append((chip, entries))
    return _readings_from_chip_groups(groups, now)


def parse_psutil_temps(data: dict, now: datetime) -> list[SensorReading]:
    groups: list[tuple[str, list[tuple[str, float]]]] = []
    for chip, entries in data.items():
        parsed: list[tuple[str, float]] = []
        for entry in entries:
            current = getattr(entry, "current", None)
            if current is None:
                continue
            label = (getattr(entry, "label", "") or "").strip()
            parsed.append((label, float(current)))
        if parsed:
            groups.append((str(chip), parsed))
    return _readings_from_chip_groups(groups, now)


def parse_lm_sensors(data: dict, now: datetime) -> list[SensorReading]:
    groups: list[tuple[str, list[tuple[str, float]]]] = []
    for chip, features in data.items():
        if not isinstance(features, dict):
            continue
        parsed: list[tuple[str, float]] = []
        for feature, values in features.items():
            if not isinstance(values, dict):
                continue
            temp = next(
                (v for k, v in values.items() if k.startswith("temp") and k.endswith("_input")),
                None,
            )
            if temp is None:
                continue
            parsed.append((str(feature).strip(), float(temp)))
        if parsed:
            groups.append((str(chip), parsed))
    return _readings_from_chip_groups(groups, now)


def read_cpu_sync(now: datetime) -> list[SensorReading]:
    hwmon_readings = read_hwmon_cpu(HWMON_ROOT, now)
    if hwmon_readings:
        return hwmon_readings

    try:
        import psutil

        data = psutil.sensors_temperatures()
        if data:
            readings = parse_psutil_temps(data, now)
            if readings:
                return readings
    except (ImportError, AttributeError, OSError) as exc:
        log.warning("psutil.sensors_temperatures недоступен: %s", exc)

    sensors_bin = shutil.which("sensors")
    if sensors_bin:
        try:
            out = subprocess.run(
                [sensors_bin, "-j"],
                capture_output=True,
                text=True,
                timeout=SENSORS_TIMEOUT_S,
                check=True,
            )
            return parse_lm_sensors(json.loads(out.stdout), now)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            log.warning("fallback `sensors -j` не сработал: %s", exc)

    log.warning("Не удалось получить температуру CPU ни одним способом")
    return []
