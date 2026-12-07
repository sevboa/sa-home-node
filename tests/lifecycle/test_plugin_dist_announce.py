import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path

import pytest
from support import noop_run, wait_for

from sa_home_node import node
from sa_home_node.plugins import Plugin, ServiceSpec
from sa_home_node.proto.client import ProtoClient
from sa_home_node.proto.wire import Address, ProtoError

WHEEL_NAME = "exampleplug-1.2.3-py3-none-any.whl"
WHEEL_BYTES = b"wheel-bytes-exampleplug-1.2.3"
SHA256 = hashlib.sha256(WHEEL_BYTES).hexdigest()
RECORD = {"package": "exampleplug", "version": "1.2.3", "sha256": SHA256, "файл": WHEEL_NAME}
TAB = {"wheels": [{"package": "exampleplug", "version": "1.2.3", "sha256": SHA256}]}
WHEEL_B64 = base64.b64encode(WHEEL_BYTES).decode()
DST = Address(node="n", service="node")


def write_config(tmp_path, sock_dir, source):
    path = tmp_path / "config.toml"
    extra = ""
    if source is not None:
        extra = f"[plugins_dist]\nsource = {str(source).lower()}\noffline = false\n"
    path.write_text(
        f'[node]\nid = "n"\nsocket = "{sock_dir}/node.sock"\n'
        f'state_path = "{tmp_path}/node-state.json"\nplugins = ["p1"]\n'
        f"assignments = []\n" + extra
    )
    return path


@pytest.fixture
def dist_dir(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    (wheels / WHEEL_NAME).write_bytes(WHEEL_BYTES)
    (wheels / "wheels.json").write_text(json.dumps([RECORD]))
    return wheels


async def start_node(tmp_path, monkeypatch, sock_dir, source):
    cfg = write_config(tmp_path, sock_dir, source)
    plugin = Plugin(name="p1", services=(ServiceSpec("p1-s", noop_run),))
    monkeypatch.setattr(node, "load_plugins", lambda names: [plugin])
    monkeypatch.setattr(node, "arm_hard_exit", lambda budget: None)
    monkeypatch.chdir(tmp_path)
    stop = asyncio.Event()
    task = asyncio.create_task(node.run_node(cfg, stop=stop))
    sock = Path(sock_dir) / "node.sock"
    assert await wait_for(lambda: os.path.exists(sock), timeout=5)
    client = ProtoClient(sock)
    await client.connect()
    return client, task, stop


@pytest.fixture
async def distributor(tmp_path, monkeypatch, sock_dir, dist_dir):
    client, task, stop = None, None, None
    try:
        client, task, stop = await start_node(tmp_path, monkeypatch, sock_dir, True)
        yield client
    finally:
        if client is not None:
            await client.close()
        stop.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.fixture
async def plain(tmp_path, monkeypatch, sock_dir):
    client, task, stop = None, None, None
    try:
        client, task, stop = await start_node(tmp_path, monkeypatch, sock_dir, None)
        yield client
    finally:
        if client is not None:
            await client.close()
        stop.set()
        await asyncio.gather(task, return_exceptions=True)


async def test_dist_node_announces_wheel_catalog(distributor):
    state = await distributor.get_state(dst=DST)
    assert state["plugins_dist"] == TAB


async def test_dist_node_declares_get_plugin_wheel(distributor):
    desc = await distributor.describe(dst=DST)
    assert "get_plugin_wheel" in {a.id for a in desc.actions}


async def test_dist_node_serves_wheel_file(distributor):
    result = await distributor.command(
        "get_plugin_wheel", {"package": "exampleplug", "version": "1.2.3"}, dst=DST
    )
    assert result == {
        "package": "exampleplug",
        "version": "1.2.3",
        "sha256": SHA256,
        "файл": WHEEL_NAME,
        "колесо": WHEEL_B64,
    }


async def test_dist_node_rejects_unknown_wheel(distributor):
    with pytest.raises(ProtoError, match="нет колеса"):
        await distributor.command("get_plugin_wheel", {"package": "exampleplug", "version": "9.9.9"}, dst=DST)


@pytest.mark.parametrize("source", [None, False])
async def test_node_without_source_has_no_catalog(tmp_path, monkeypatch, sock_dir, source):
    from sa_home_node.proto.wire import ERR_UNKNOWN_ACTION

    client, task, stop = None, None, None
    try:
        client, task, stop = await start_node(tmp_path, monkeypatch, sock_dir, source)
        state = await client.get_state(dst=DST)
        assert "plugins_dist" not in state
        desc = await client.describe(dst=DST)
        assert "get_plugin_wheel" not in {a.id for a in desc.actions}
        with pytest.raises(ProtoError) as exc_info:
            await client.command("get_plugin_wheel", {"package": "exampleplug", "version": "1.2.3"}, dst=DST)
        assert exc_info.value.code == ERR_UNKNOWN_ACTION
    finally:
        if client is not None:
            await client.close()
        stop.set()
        await asyncio.gather(task, return_exceptions=True)
