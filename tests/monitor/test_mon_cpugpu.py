from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from sa_home_node.monitor.sensors import cpu, gpu
from sa_home_node.requirements import RequirementStatus, requirements_registry

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def entry(current, label=""):
    return SimpleNamespace(current=current, label=label)


def ids(readings):
    return [(r.component_id, r.label, r.temperature_c) for r in readings]


def write_hwmon(root: Path, slot: str, name: str, temps: list[tuple[str | None, int | str]]) -> None:
    device = root / slot
    device.mkdir(parents=True)
    (device / "name").write_text(name + "\n", encoding="utf-8")
    for idx, (label, millideg) in enumerate(temps, start=1):
        (device / f"temp{idx}_input").write_text(f"{millideg}\n", encoding="utf-8")
        if label is not None:
            (device / f"temp{idx}_label").write_text(label + "\n", encoding="utf-8")


def test_read_hwmon_dual_coretemp_excludes_nvme(tmp_path):
    write_hwmon(tmp_path, "hwmon0", "nvme", [("Composite", 31850), ("Sensor 1", 40850)])
    write_hwmon(
        tmp_path,
        "hwmon1",
        "coretemp",
        [("Package id 0", 29000), ("Core 0", 25000), ("Core 1", 24000)],
    )
    write_hwmon(
        tmp_path,
        "hwmon2",
        "coretemp",
        [("Package id 1", 33000), ("Core 0", 22000), ("Core 1", 35000)],
    )
    assert ids(cpu.read_hwmon_cpu(tmp_path, NOW)) == [
        ("cpu:0", "CPU 0", 29.0),
        ("cpu:1", "CPU 1", 35.0),
    ]


def test_read_hwmon_dual_k10temp_ignores_acpitz(tmp_path):
    write_hwmon(tmp_path, "hwmon0", "acpitz", [(None, 48000)])
    write_hwmon(tmp_path, "hwmon1", "k10temp", [("Tctl", 42000), ("Tccd1", 38000)])
    write_hwmon(tmp_path, "hwmon2", "k10temp", [("Tctl", 44500), ("Tccd1", 40000)])
    assert ids(cpu.read_hwmon_cpu(tmp_path, NOW)) == [
        ("cpu:0", "CPU 0", 42.0),
        ("cpu:1", "CPU 1", 44.5),
    ]


def test_read_hwmon_fallback_and_excluded(tmp_path):
    write_hwmon(tmp_path, "hwmon0", "nvme", [("Composite", 41000)])
    assert cpu.read_hwmon_cpu(tmp_path, NOW) == []

    write_hwmon(tmp_path, "hwmon1", "acpitz", [(None, 36500)])
    assert ids(cpu.read_hwmon_cpu(tmp_path, NOW)) == [("cpu:0", "CPU 0", 36.5)]


def test_parse_psutil_temps_dual_socket_and_filter():
    data = {
        "nvme": [entry(41.0, "Sensor 1")],
        "coretemp": [
            entry(29.0, "Package id 0"),
            entry(25.0, "Core 0"),
            entry(None, "Core 1"),
            entry(31.0, "Package id 1"),
            entry(34.5, "Core 0"),
        ],
        "acpitz": [entry(30, " ")],
    }
    assert ids(cpu.parse_psutil_temps(data, NOW)) == [
        ("cpu:0", "CPU 0", 29.0),
        ("cpu:1", "CPU 1", 34.5),
    ]


def test_parse_lm_sensors_dual_socket_ignores_fan():
    data = {
        "coretemp-isa-0000": {
            "Adapter": "ISA adapter",
            "Package id 0": {"temp1_input": 51.0, "temp1_max": 100.0},
            "fan": {"fan1_input": 1200},
            "empty": {"temp2_max": 1},
        },
        "coretemp-isa-0001": {
            "Adapter": "ISA adapter",
            "Package id 1": {"temp1_input": 54.5, "temp1_max": 100.0},
        },
        "nvme-pci-0100": {
            "Composite": {"temp1_input": 42.0},
        },
    }
    assert ids(cpu.parse_lm_sensors(data, NOW)) == [
        ("cpu:0", "CPU 0", 51.0),
        ("cpu:1", "CPU 1", 54.5),
    ]


def fake_psutil(monkeypatch, value=None, exc=None):
    def sensors_temperatures():
        if exc:
            raise exc
        return value

    monkeypatch.setattr("psutil.sensors_temperatures", sensors_temperatures, raising=False)


def test_read_cpu_prefers_hwmon(monkeypatch, tmp_path):
    write_hwmon(tmp_path, "hwmon0", "coretemp", [("Package id 0", 38000)])
    monkeypatch.setattr(cpu, "HWMON_ROOT", tmp_path)
    fake_psutil(monkeypatch, exc=AssertionError("psutil не нужен"))
    monkeypatch.setattr(cpu.shutil, "which", lambda n: pytest.fail("sensors не нужен"))
    assert ids(cpu.read_cpu_sync(NOW)) == [("cpu:0", "CPU 0", 38.0)]


def test_read_cpu_prefers_psutil_when_no_hwmon(monkeypatch, tmp_path):
    monkeypatch.setattr(cpu, "HWMON_ROOT", tmp_path / "missing")
    fake_psutil(monkeypatch, {"coretemp": [entry(33, "Package id 0")]})
    monkeypatch.setattr(cpu.shutil, "which", lambda n: pytest.fail("sensors не нужен"))
    assert ids(cpu.read_cpu_sync(NOW)) == [("cpu:0", "CPU 0", 33.0)]


@pytest.mark.parametrize("value", [{}, {"coretemp": [entry(None)]}])
def test_read_cpu_falls_back_to_sensors(monkeypatch, tmp_path, value):
    monkeypatch.setattr(cpu, "HWMON_ROOT", tmp_path / "missing")
    fake_psutil(monkeypatch, value)
    monkeypatch.setattr(cpu.shutil, "which", lambda n: "/bin/sensors")
    out = json.dumps({"coretemp-isa-0000": {"Package id 0": {"temp1_input": 44}}})
    monkeypatch.setattr(
        cpu.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=out)
    )
    assert ids(cpu.read_cpu_sync(NOW)) == [("cpu:0", "CPU 0", 44.0)]


def test_read_cpu_psutil_error_and_no_sensors(monkeypatch, tmp_path):
    monkeypatch.setattr(cpu, "HWMON_ROOT", tmp_path / "missing")
    fake_psutil(monkeypatch, exc=OSError("x"))
    monkeypatch.setattr(cpu.shutil, "which", lambda n: None)
    assert cpu.read_cpu_sync(NOW) == []


def test_read_cpu_sensors_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(cpu, "HWMON_ROOT", tmp_path / "missing")
    fake_psutil(monkeypatch, None)
    monkeypatch.setattr(cpu.shutil, "which", lambda n: "/bin/sensors")

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("sensors", 10)

    monkeypatch.setattr(cpu.subprocess, "run", boom)
    assert cpu.read_cpu_sync(NOW) == []


def test_parse_nvidia_smi_csv():
    out = "0, Tesla V100, 41\n1, Card B, [N/A]\n, no index, 40\nshort,row\n2, , 55\n"
    assert ids(gpu.parse_nvidia_smi_csv(out, NOW)) == [
        ("gpu:0", "Tesla V100", 41.0),
        ("gpu:2", "GPU2", 55.0),
    ]


@pytest.fixture
def registry():
    requirements_registry.reset()
    yield requirements_registry
    requirements_registry.reset()


def test_read_gpu_without_nvidia_smi(monkeypatch, registry):
    monkeypatch.setattr("shutil.which", lambda n: None)
    monkeypatch.setattr(
        gpu.subprocess, "run", lambda *a, **k: pytest.fail("не должен вызываться")
    )
    assert gpu.read_gpu_sync(NOW) == []
    assert (
        registry.status_for(gpu.NVIDIA_SMI_REQUIREMENT)
        is RequirementStatus.MISSING_PROGRAM
    )
    assert registry.problem_for(gpu.NVIDIA_SMI_REQUIREMENT)["id"] == "nvidia-smi"


def test_read_gpu_ok_and_failure(monkeypatch, registry):
    monkeypatch.setattr("shutil.which", lambda n: "/usr/bin/nvidia-smi")
    calls = []

    def ok(argv, **kw):
        calls.append(argv)
        return SimpleNamespace(stdout="0, GPU, 60\n")

    monkeypatch.setattr(gpu.subprocess, "run", ok)
    assert ids(gpu.read_gpu_sync(NOW)) == [("gpu:0", "GPU", 60.0)]
    assert calls[0][0] == "nvidia-smi"
    assert registry.problem_for(gpu.NVIDIA_SMI_REQUIREMENT) is None

    def boom(*a, **k):
        raise subprocess.CalledProcessError(9, "nvidia-smi")

    monkeypatch.setattr(gpu.subprocess, "run", boom)
    assert gpu.read_gpu_sync(NOW) == []
