from __future__ import annotations

import json
from pathlib import Path

import pytest

from sa_home_node.ctl.calls import render_describe
from sa_home_node.proto.describe import (
    ActionParam,
    ActionSpec,
    ServiceDescription,
    ServiceInfo,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "wire"

ACTION_DESCRIPTION = "Перезапустить службу на этой ноде"
PARAM_DESCRIPTION = "Режим работы службы"


def _load_json(name: str) -> list[dict]:
    return json.loads((FIXTURES / name).read_text())


def _described_action() -> ActionSpec:
    return ActionSpec(
        id="restart",
        title="Перезапуск",
        description=ACTION_DESCRIPTION,
        risk="danger",
        expose=True,
        params=(ActionParam(name="mode", type="string", description=PARAM_DESCRIPTION),),
    )


def _action_line(rendered: str, action_id: str) -> str:
    return next(line for line in rendered.splitlines() if action_id in line)


@pytest.mark.parametrize("raw", _load_json("describe.json"))
def test_describe_fixture_roundtrip(raw: dict) -> None:
    desc = ServiceDescription.from_payload(raw)
    rebuilt = desc.to_payload()
    assert json.dumps(raw, ensure_ascii=False) == json.dumps(rebuilt, ensure_ascii=False)


@pytest.mark.parametrize("raw", _load_json("node-actions.json"))
def test_node_actions_fixture_roundtrip(raw: dict) -> None:
    spec = ActionSpec.from_dict(raw)
    assert spec.to_dict() == raw


def test_action_spec_without_new_fields_sends_today_keys() -> None:
    spec = ActionSpec(id="ping", title="Пинг")
    assert spec.to_dict() == {"id": "ping", "title": "Пинг", "params": []}


def test_action_param_without_description_sends_today_keys() -> None:
    param = ActionParam(name="mode")
    assert param.to_dict() == {"name": "mode", "type": "string", "required": True}


def test_action_spec_new_fields_reach_payload() -> None:
    assert _described_action().to_dict() == {
        "id": "restart",
        "title": "Перезапуск",
        "params": [
            {
                "name": "mode",
                "type": "string",
                "required": True,
                "description": PARAM_DESCRIPTION,
            }
        ],
        "description": ACTION_DESCRIPTION,
        "risk": "danger",
        "expose": True,
    }


def test_action_spec_new_fields_roundtrip() -> None:
    raw = _described_action().to_dict()
    assert ActionSpec.from_dict(raw).to_dict() == raw


@pytest.mark.parametrize(
    ("risk", "expected"),
    [
        ("read", "read"),
        ("change", "change"),
        ("danger", "danger"),
        ("destroy", "change"),
        ("risky", "change"),
        ("unknown", "change"),
    ],
)
def test_action_spec_risk_normalization(risk: str, expected: str) -> None:
    raw = {"id": "restart", "title": "Перезапуск", "risk": risk}
    assert ActionSpec.from_dict(raw).risk == expected


def test_action_spec_from_old_peer_gets_defaults() -> None:
    spec = ActionSpec.from_dict({"id": "ping", "title": "Пинг", "params": []})
    assert spec.description is None
    assert spec.risk == "change"
    assert spec.expose is False


def test_action_param_from_old_peer_gets_no_description() -> None:
    param = ActionParam.from_dict({"name": "mode", "type": "string", "required": True})
    assert param.description is None


@pytest.mark.parametrize("raw", _load_json("describe.json"))
def test_describe_fixture_actions_have_defaults(raw: dict) -> None:
    desc = ServiceDescription.from_payload(raw)
    assert desc.actions
    for action in desc.actions:
        assert action.description is None
        assert action.risk == "change"
        assert action.expose is False
        for param in action.params:
            assert param.description is None


@pytest.mark.parametrize("risk", ["danger", "change"])
def test_render_describe_names_risk_of_action(risk: str) -> None:
    desc = ServiceDescription(
        info=ServiceInfo(node="node-b", service="svc", version="0.1.0"),
        actions=(ActionSpec(id="restart", title="Перезапуск", risk=risk),),
    )
    assert risk in _action_line(render_describe(desc), "restart")
