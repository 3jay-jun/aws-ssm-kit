import json
from unittest.mock import Mock

from aws_connect import cli_main


def test_cli_update_check_does_not_open_profile_or_aws_services(monkeypatch, capsys) -> None:
    updater = Mock(version="1.0.5", installed=True)
    updater.check.return_value = None
    forbidden = Mock(side_effect=AssertionError("must not initialize AWS or profiles"))
    monkeypatch.setattr(cli_main, "build_application_services", forbidden)
    monkeypatch.setattr(cli_main, "build_app_update_service", lambda: updater)

    assert cli_main.main(["update", "check", "--include-prereleases"]) == 0

    updater.check.assert_called_once_with(include_prereleases=True)
    forbidden.assert_not_called()
    assert json.loads(capsys.readouterr().out) == {
        "current_version": "1.0.5",
        "installed": True,
        "update": None,
    }
