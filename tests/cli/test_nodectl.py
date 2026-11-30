from __future__ import annotations

from argparse import Namespace

import pytest


def _patch_run(monkeypatch, recorded: dict, return_code: int) -> None:
    async def fake_run(args: Namespace) -> int:
        recorded["args"] = args
        return return_code

    monkeypatch.setattr("sa_home_node.ctl.run.run", fake_run)


@pytest.mark.parametrize(
    ("argv", "expected_keys"),
    [
        (["-n", "peer", "status"], {"command": "status", "node": "peer"}),
        (["status"], {"command": "status", "node": None}),
        (
            ["call", "tasks", "list", "--timeout", "5"],
            {"command": "call", "service": "tasks", "action": "list", "args": [], "timeout": 5.0},
        ),
        (["-n", "peer", "call", "monitor", "scan", "a=1"], {"command": "call", "node": "peer"}),
    ],
)
def test_nodectl_passes_parsed_args_to_run(monkeypatch, argv, expected_keys):
    import sa_home_node.ctl.nodectl

    recorded = {"args": None}
    return_code = 7
    _patch_run(monkeypatch, recorded, return_code)

    assert sa_home_node.ctl.nodectl.main(argv) == return_code

    assert recorded["args"] is not None
    for key, expected_value in expected_keys.items():
        assert getattr(recorded["args"], key) == expected_value, (
            f"mismatch on {key}: {getattr(recorded['args'], key)} != {expected_value}"
        )


def test_nodectl_prog_is_nodectl(monkeypatch, capsys):
    import sa_home_node.ctl.nodectl

    recorded = {"args": None}
    _patch_run(monkeypatch, recorded, 0)
    with pytest.raises(SystemExit) as exc:
        sa_home_node.ctl.nodectl.main(["bogus-subcommand"])
    assert exc.value.code != 0
    err = capsys.readouterr().err
    assert "nodectl" in err
    assert recorded["args"] is None
