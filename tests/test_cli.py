from pathlib import Path

from shengshu_bot.cli import main, parser


def test_cli_parses_all_commands():
    assert parser().parse_args(["doctor"]).command == "doctor"
    assert parser().parse_args(["recognize"]).command == "recognize"
    assert parser().parse_args(["capture-ui"]).command == "capture-ui"
    args = parser().parse_args(["run", "daily-signin", "--mode", "dry-run"])
    assert args.task == "daily-signin"


def test_missing_config_returns_usage_error(tmp_path: Path, capsys):
    code = main(["--config", str(tmp_path / "missing.yaml"), "doctor"])
    assert code == 2
    assert "Config not found" in capsys.readouterr().err
