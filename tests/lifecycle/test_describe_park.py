from __future__ import annotations

from sa_home_node.proto.describe import ActionSpec, ServiceDescription, ServiceInfo

INFO = ServiceInfo(node="node-a", service="svc", version="1")
ACTION = ActionSpec(id="ping", title="Ping")


def test_description_with_and_without_park() -> None:
    with_park = ServiceDescription(info=INFO, actions=(ACTION,), park="wake")
    assert with_park.park == "wake"
    without = ServiceDescription(info=INFO, actions=(ACTION,))
    assert without.park is None


def test_to_payload_with_park_carries_id() -> None:
    payload = ServiceDescription(info=INFO, actions=(ACTION,), park="wake").to_payload()
    assert payload["park"] == "wake"
    rebuilt = ServiceDescription.from_payload(payload)
    assert rebuilt.park == "wake"


def test_to_payload_without_park_is_unchanged() -> None:
    payload = ServiceDescription(info=INFO, actions=(ACTION,)).to_payload()
    assert "park" not in payload
    assert payload == {
        "node": "node-a",
        "service": "svc",
        "version": "1",
        "node_kind": "",
        "wake": None,
        "endpoints": [],
        "proto": payload["proto"],
        "capabilities": [],
        "actions": [{"id": "ping", "title": "Ping", "params": []}],
    }


def test_from_payload_with_park() -> None:
    desc = ServiceDescription.from_payload(
        {
            "node": "node-a",
            "service": "svc",
            "version": "1",
            "park": "wake",
            "actions": [{"id": "ping", "title": "Ping"}],
        },
    )
    assert desc.park == "wake"
    assert desc.extra == {}


def test_from_payload_without_park_is_unchanged() -> None:
    desc = ServiceDescription.from_payload(
        {"node": "node-a", "service": "svc", "version": "1", "actions": [{"id": "ping", "title": "Ping"}]},
    )
    assert desc.park is None
    assert desc.extra == {}


def test_park_does_not_disturb_find_action() -> None:
    desc = ServiceDescription(info=INFO, actions=(ACTION,), park="wake")
    assert desc.find_action("ping") is not None
    assert desc.find_action("wake") is None
    bare = ServiceDescription(info=INFO, actions=(ACTION,))
    assert bare.find_action("ping") is not None
    assert bare.find_action("wake") is None
