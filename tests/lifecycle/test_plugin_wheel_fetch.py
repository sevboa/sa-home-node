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
INSTALLED = {"installed": [{"package": "exampleplug", "version": "1.2.3"}]}
TAMPERED = b"wheel-bytes-tampered"


class FakeRun:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def __call__(self, argv, **kw):
        self.calls.append([str(item) for item in argv])
        return (0, "", "")


class LiveNode:
    def __init__(
        self, node_id: str, root: Path, sock_dir: str, port: int, peer_port: int,
        *, source: bool, wheel_bytes: bytes,
    ) -> None:
        self.id = node_id
        self.root = root
        self.stop = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.sock = f"{sock_dir}/{node_id}.sock"
        peer = NODE_IDS[1 - NODE_IDS.index(node_id)]
        extra = "[plugins_dist]\nsource = true\noffline = false\n" if source else ""
        if source:
            wheels = root / "wheels"
            wheels.mkdir(parents=True, exist_ok=True)
            (wheels / WHEEL_NAME).write_bytes(wheel_bytes)
            (wheels / "wheels.json").write_text(json.dumps([RECORD]))
        root.mkdir(parents=True, exist_ok=True)
        (root / "config.toml").write_text(
            f'[node]\nid = "{node_id}"\nsocket = "{self.sock}"\nlisten = ["tcp://127.0.0.1:{port}"]\n'
            f'state_path = "{root}/state.json"\nplugins = ["p1"]\nassignments = []\n'
            f'data_dir = "{root}/data"\ncontent_dir = "{root}/content"\n' + extra +
            f'[swarm]\ntoken = "{TOKEN}"\nfailover_grace_s = 1\nlease_poll_interval_s = 0.3\n'
            f'lease_settle_s = 5\nreplication_poll_interval_s = 0.3\n'
            f'[swarm.discovery]\nenabled = false\n'
            f'[[swarm.nodes]]\nid = "{peer}"\nendpoint = "tcp://127.0.0.1:{peer_port}"\n'
        )

    @property
    def wheel(self) -> Path:
        return self.root / "wheels" / WHEEL_NAME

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
    monkeypatch.setattr(node, "load_plugins", lambda names: [Plugin(name="p1", services=(ServiceSpec("p1-s", noop_run),))])
    monkeypatch.setattr(node, "arm_hard_exit", lambda total: None)
    monkeypatch.chdir(tmp_path)
    nodes: list[LiveNode] = []

    def make(*, tamper: bool = False) -> tuple[list[LiveNode], dict[str, FakeRun]]:
        ports = [free_port(), free_port()]
        nodes.extend(
            LiveNode(
                node_id, tmp_path / node_id, sock_dir, ports[i], ports[1 - i],
                source=i == 0, wheel_bytes=TAMPERED if tamper else WHEEL_BYTES,
            )
            for i, node_id in enumerate(NODE_IDS)
        )
        return nodes, fakes

    yield make
    await asyncio.gather(*(n.shutdown() for n in nodes), return_exceptions=True)


async def test_receiver_fetches_and_installs_wheel(make_pair) -> None:
    nodes, fakes = make_pair()
    distributor, receiver = nodes
    for n in (distributor, receiver):
        n.start()
    assert await receiver.ready()
    assert await distributor.ready()
    assert await wait_for(lambda: len(fakes[receiver.id].calls) == 1 and receiver.wheel.is_file(), timeout=30)
    assert receiver.wheel.read_bytes() == WHEEL_BYTES
    state = await receiver.state()
    assert state["plugin_wheels"] == INSTALLED


async def test_receiver_rejects_wheel_with_wrong_sha256(make_pair) -> None:
    nodes, fakes = make_pair(tamper=True)
    distributor, receiver = nodes
    for n in (distributor, receiver):
        n.start()
    assert await receiver.ready()
    assert await distributor.ready()
    await asyncio.sleep(3.0)
    state = await receiver.state()
    assert state["plugin_wheels"] == {"installed": []}
    assert not receiver.wheel.exists()
    assert len(fakes[receiver.id].calls) == 0


async def test_repeat_of_same_version_installs_once(make_pair) -> None:
    nodes, fakes = make_pair()
    distributor, receiver = nodes
    for n in (distributor, receiver):
        n.start()
    assert await receiver.ready()
    assert await distributor.ready()
    assert await wait_for(lambda: len(fakes[receiver.id].calls) == 1 and receiver.wheel.is_file(), timeout=30)
    assert receiver.wheel.read_bytes() == WHEEL_BYTES
    state = await receiver.state()
    assert state["plugin_wheels"] == INSTALLED
    await asyncio.sleep(1.2)
    assert len(fakes[receiver.id].calls) == 1
    state = await receiver.state()
    assert state["plugin_wheels"] == INSTALLED
