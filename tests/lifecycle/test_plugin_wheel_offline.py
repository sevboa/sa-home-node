from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import sys
from pathlib import Path

import pytest
from support import TOKEN, free_port, noop_run, wait_for

from sa_home_node import node
from sa_home_node.plugins import Plugin, ServiceSpec
from sa_home_node.proto.client import ProtoClient

pytestmark = [pytest.mark.skipif(sys.platform != "linux", reason="unix"), pytest.mark.timeout(90)]

NODE_IDS = ("node-a", "node-b")
WHEEL_NAME = "exampleplug-1.2.3-py3-none-any.whl"
WHEEL_BYTES = b"wheel-bytes-exampleplug-1.2.3"
SHA256 = hashlib.sha256(WHEEL_BYTES).hexdigest()
RECORD = {"package": "exampleplug", "version": "1.2.3", "sha256": SHA256, "файл": WHEEL_NAME}
DEP_NAME = "exampleplug-dep-1.0.1-py3-none-any.whl"
DEP_BYTES = b"wheel-bytes-exampleplug-dep-1.0.1"
DEP_SHA256 = hashlib.sha256(DEP_BYTES).hexdigest()
DEP_RECORD = {"package": "exampleplug-dep", "version": "1.0.1", "sha256": DEP_SHA256, "файл": DEP_NAME}


class FakeRun:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def __call__(self, argv, **kw):
        self.calls.append([str(item) for item in argv])
        return (0, "", "")


class LiveNode:
    def __init__(
        self,
        node_id: str,
        root: Path,
        sock_dir: str,
        port: int,
        peer_port: int,
        *,
        source: bool,
        offline: bool,
        dep_wheel: bool,
    ) -> None:
        self.id = node_id
        self.root = root
        self.stop = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.sock = f"{sock_dir}/{node_id}.sock"
        peer = NODE_IDS[1 - NODE_IDS.index(node_id)]
        extra = ""
        if source:
            extra = "[plugins_dist]\nsource = true\noffline = false\n"
            wheels = root / "wheels"
            wheels.mkdir(parents=True, exist_ok=True)
            (wheels / WHEEL_NAME).write_bytes(WHEEL_BYTES)
            if dep_wheel:
                (wheels / DEP_NAME).write_bytes(DEP_BYTES)
            (wheels / "wheels.json").write_text(json.dumps([RECORD, DEP_RECORD]))
        elif offline:
            extra = "[plugins_dist]\noffline = true\n"
        root.mkdir(parents=True, exist_ok=True)
        (root / "config.toml").write_text(
            f'[node]\nid = "{node_id}"\nsocket = "{self.sock}"\nlisten = ["tcp://127.0.0.1:{port}"]\n'
            f'state_path = "{root}/state.json"\nplugins = ["p1"]\nassignments = []\n'
            f'data_dir = "{root}/data"\ncontent_dir = "{root}/content"\n'
            + extra
            + f'[swarm]\ntoken = "{TOKEN}"\nfailover_grace_s = 1\nlease_poll_interval_s = 0.3\n'
            f"lease_settle_s = 5\nreplication_poll_interval_s = 0.3\n"
            f"[swarm.discovery]\nenabled = false\n"
            f'[[swarm.nodes]]\nid = "{peer}"\nendpoint = "tcp://127.0.0.1:{peer_port}"\n'
        )

    @property
    def wheel(self) -> Path:
        return self.root / "wheels" / WHEEL_NAME

    @property
    def dep_wheel(self) -> Path:
        return self.root / "wheels" / DEP_NAME

    def start(self) -> None:
        self.task = asyncio.create_task(node.run_node(self.root / "config.toml", stop=self.stop))

    async def shutdown(self) -> None:
        self.stop.set()
        if self.task is not None:
            with contextlib.suppress(BaseException):
                await asyncio.wait_for(self.task, timeout=30)
            self.task = None

    async def client(self) -> ProtoClient:
        client = ProtoClient(self.sock)
        await client.connect()
        return client

    async def state(self) -> dict:
        client = await self.client()
        try:
            return await client.get_state()
        finally:
            await client.close()

    async def ready(self) -> bool:
        async def up() -> bool:
            try:
                await self.state()
            except OSError:
                return False
            return True

        deadline = asyncio.get_running_loop().time() + 20
        while asyncio.get_running_loop().time() < deadline:
            if await up():
                return True
            await asyncio.sleep(0.1)
        return False


@pytest.fixture
async def make_pair(tmp_path, sock_dir, monkeypatch):
    from sa_home_node.lifecycle import dist

    fakes: dict[str, FakeRun] = {}

    class Wrapped(dist.WheelReplicator):
        def __init__(self, *args, **kwargs) -> None:
            key = args[0] if args else kwargs.get("node_id", "")
            kwargs["run"] = fakes.setdefault(key, FakeRun())
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(node, "WheelReplicator", Wrapped)
    monkeypatch.setattr(
        node, "load_plugins", lambda names: [Plugin(name="p1", services=(ServiceSpec("p1-s", noop_run),))]
    )
    monkeypatch.setattr(node, "arm_hard_exit", lambda total: None)
    monkeypatch.chdir(tmp_path)
    nodes: list[LiveNode] = []

    def make(*, dep_wheel: bool = True) -> tuple[list[LiveNode], dict[str, FakeRun]]:
        ports = [free_port(), free_port()]
        nodes.extend(
            LiveNode(
                node_id,
                tmp_path / node_id,
                sock_dir,
                ports[i],
                ports[1 - i],
                source=i == 0,
                offline=i == 1,
                dep_wheel=dep_wheel,
            )
            for i, node_id in enumerate(NODE_IDS)
        )
        return nodes, fakes

    yield make
    await asyncio.gather(*(n.shutdown() for n in nodes), return_exceptions=True)


async def test_offline_receiver_installs_plugin_and_dependency_without_network(make_pair) -> None:
    nodes, fakes = make_pair()
    distributor, receiver = nodes
    for n in (distributor, receiver):
        n.start()
    assert await receiver.ready()
    assert await distributor.ready()
    assert await wait_for(lambda: len(fakes[receiver.id].calls) == 1, timeout=30)
    assert receiver.wheel.read_bytes() == WHEEL_BYTES
    assert receiver.dep_wheel.read_bytes() == DEP_BYTES
    argv = fakes[receiver.id].calls[0]
    assert "--no-index" in argv
    assert f"--find-links={receiver.root / 'wheels'}" in argv
    assert "exampleplug==1.2.3" in argv


async def test_offline_receiver_missing_dependency_does_not_install(make_pair) -> None:
    nodes, fakes = make_pair(dep_wheel=False)
    distributor, receiver = nodes
    for n in (distributor, receiver):
        n.start()
    assert await receiver.ready()
    assert await distributor.ready()
    await asyncio.sleep(3.0)
    assert fakes[receiver.id].calls == []
