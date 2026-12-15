from __future__ import annotations

import os
import subprocess
import sys
import textwrap

from support import install_example_entry_point

from sa_home_node.services.supervisor import process_argv


def run_isolated(code: str) -> str:
    result = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], check=True, capture_output=True, text=True)
    return result.stdout.strip()


def test_service_process_loads_only_owner_plugin(tmp_path, monkeypatch):
    install_example_entry_point(tmp_path, monkeypatch)
    loaded = run_isolated("""
        import sys
        from sa_home_node.plugins import load_plugins
        plugins = load_plugins(["example"], only="monitor")
        print([p.name for p in plugins], "sa_home_node.example" in sys.modules)
    """)
    assert loaded == "['monitor'] False"


def test_only_keeps_owner_from_entry_points(tmp_path, monkeypatch):
    install_example_entry_point(tmp_path, monkeypatch)
    assert run_isolated("""
        from sa_home_node.plugins import load_plugins
        print([p.name for p in load_plugins(["example"], only="example")])
    """) == "['example']"


def test_bot_process_loads_every_node_plugin(tmp_path, monkeypatch):
    install_example_entry_point(tmp_path, monkeypatch)
    assert run_isolated("""
        from sa_home_node.plugins import load_plugins, plugins_visible_to
        print([p.name for p in load_plugins(["example"], only=plugins_visible_to("bot"))])
    """) == "['monitor', 'tasks', 'metrics', 'example']"


def test_process_argv_names_owner_plugin():
    assert process_argv("vpn", "", "config.toml", plugin="vpn")[-1] == "--plugin=vpn"


def test_plugin_ctl_commands_lazy_import(tmp_path):
    marker = tmp_path / "lazy_marker_target.py"
    marker.write_text("COMMANDS = ()\n", encoding="utf-8")

    code = textwrap.dedent("""\
        import sys
        from sa_home_node.plugins import Plugin

        plugin = Plugin(name="lazy-test", ctl_commands="lazy_marker_target:COMMANDS")
        assert "lazy_marker_target" not in sys.modules, "модуль уже импортирован до обращения"
        result = plugin.ctl_commands
        assert "lazy_marker_target" in sys.modules, "модуль не импортирован при обращении"
        assert result == (), f"ожидался пустой кортеж, получен {result!r}"
        print("LAZY_OK")
    """)

    existing_pythonpath = os.environ.get("PYTHONPATH", "")
    env = {
        **os.environ,
        "PYTHONPATH": str(tmp_path) + (os.pathsep + existing_pythonpath if existing_pythonpath else ""),
    }
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )
    assert result.returncode == 0, (
        f"ленивая загрузка не сработала: stdout={result.stdout!r}, stderr={result.stderr!r}"
    )
    assert "LAZY_OK" in result.stdout


def test_plugin_ctl_commands_ready_object_passthrough():
    from sa_home_node.plugins import Plugin

    sentinel = ("existing-command",)
    plugin = Plugin(
        name="ready-test",
        ctl_commands=sentinel,
    )
    assert plugin.ctl_commands is sentinel
