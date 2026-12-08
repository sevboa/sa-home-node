from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from netlab import NetLabProxy
from servicelink_driver import drive_servicelink

from sa_home_node.proto import servicelink
from sa_home_node.proto.describe import ActionSpec, ServiceDescription, ServiceInfo
from sa_home_node.proto.server import ProtoServer
from sa_home_node.proto.servicelink import ServiceLink, ServiceTimeoutError
from sa_home_node.proto.wire import ProtoError, ServiceUnavailableError

DATA = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "proto" / "servicelink" / "scenarios.json").read_text(
        encoding="utf-8"
    )
)

KIT = SimpleNamespace(
    Link=ServiceLink,
    Server=ProtoServer,
    Proxy=NetLabProxy,
    ProtoError=ProtoError,
    Unavailable=ServiceUnavailableError,
    Timeout=ServiceTimeoutError,
    description=lambda ids: ServiceDescription(
        info=ServiceInfo(node="n1", service="stub", version="0.1.0"),
        capabilities=(),
        actions=tuple(ActionSpec(id=i, title=i) for i in ids),
    ),
)


def test_timeout_is_unavailable_subclass_and_delay():
    assert issubclass(ServiceTimeoutError, ServiceUnavailableError)
    assert servicelink.RECONNECT_DELAY_S == DATA["reconnect_delay_s"]


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: c["name"])
async def test_link_matches_prototype(case):
    got = await drive_servicelink(case, KIT)
    assert got == {key: case[key] for key in got}
