from __future__ import annotations

import importlib.metadata
from pathlib import Path

import pytest
from click.testing import CliRunner

from cm import cli, completions
from cm.config import ConfigError, ConfigFile, Settings
from cm.providers import AuthError, BedrockClaudeProvider, DeepSeekProvider


class FakeProvider:
    def __init__(
        self, error: Exception | None = None, message: str = "Generated message"
    ) -> None:
        self.prompts: list[str] = []
        self._error = error
        self._message = message

    def generate(self, prompt: str) -> str:
        if self._error is not None:
            raise self._error
        self.prompts.append(prompt)
        return self._message


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture(autouse=True)
def isolate_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    monkeypatch.setattr(
        cli, "load_config", lambda: ConfigFile(path=path, values={})
    )
    return path


@pytest.fixture
def no_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.git, "get_diff", lambda staged=False: "DIFF")
    monkeypatch.setattr(cli.git, "get_stat", lambda staged=False: "STAT")
    monkeypatch.setattr(cli.git, "get_recent_commits", lambda: "RECENT")


def _capture(
    monkeypatch: pytest.MonkeyPatch, provider: FakeProvider
) -> dict[str, object]:
    captured: dict[str, object] = {"copied": None, "settings": None}

    def build_provider(settings: Settings) -> FakeProvider:
        captured["settings"] = settings
        return provider

    def copy_to_clipboard(text: str) -> bool:
        captured["copied"] = text
        return True

    monkeypatch.setattr(cli, "build_provider", build_provider)
    monkeypatch.setattr(cli, "copy_to_clipboard", copy_to_clipboard)
    return captured


def test_main_prints_to_stdout_and_copies(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    provider = FakeProvider()
    captured = _capture(monkeypatch, provider)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    result = runner.invoke(cli.main, ["--provider", "deepseek", "generate"])

    assert result.exit_code == 0
    assert len(provider.prompts) == 1
    assert "DIFF" in provider.prompts[0]
    assert "STAT" in provider.prompts[0]
    assert "RECENT" in provider.prompts[0]
    assert captured["copied"] == "Generated message\n"
    assert "Generated message" in result.stdout


def test_main_passes_provider_and_model(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    captured = _capture(monkeypatch, FakeProvider())
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    result = runner.invoke(
        cli.main,
        ["--provider", "deepseek", "--model", "custom-model", "generate"],
    )

    assert result.exit_code == 0
    settings = captured["settings"]
    assert isinstance(settings, Settings)
    assert settings.provider == "deepseek"
    assert settings.model == "custom-model"


def test_main_config_error_exits(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    result = runner.invoke(cli.main, ["--provider", "deepseek", "generate"])

    assert result.exit_code == 1
    assert "DEEPSEEK_API_KEY is not set" in result.stderr


def test_main_provider_error_exits(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    _capture(monkeypatch, FakeProvider(error=AuthError("nope")))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    result = runner.invoke(cli.main, ["--provider", "deepseek", "generate"])

    assert result.exit_code == 1
    assert "nope" in result.stderr


def test_main_does_not_treat_message_as_markup(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    _capture(monkeypatch, FakeProvider(message="[bold]Generated[/]"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    result = runner.invoke(cli.main, ["--provider", "deepseek", "generate"])

    assert result.exit_code == 0
    assert "[bold]Generated[/]" in result.stdout


def test_error_markup_is_escaped(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    _capture(monkeypatch, FakeProvider(error=AuthError("[red]boom[/]")))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    result = runner.invoke(cli.main, ["--provider", "deepseek", "generate"])

    assert result.exit_code == 1
    assert "[red]boom[/]" in result.stderr


def test_copy_warning_goes_to_stderr(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    _capture(monkeypatch, FakeProvider())
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda text: False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    result = runner.invoke(cli.main, ["--provider", "deepseek", "generate"])

    assert result.exit_code == 0
    assert "could not copy" in result.stderr


def test_plain_prints_without_copying(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    provider = FakeProvider()
    captured = _capture(monkeypatch, provider)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    result = runner.invoke(cli.main, ["--provider", "deepseek", "plain"])

    assert result.exit_code == 0
    assert result.stdout == "Generated message\n"
    assert captured["copied"] is None


def test_plain_emits_no_color_or_markup(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    _capture(monkeypatch, FakeProvider(message="[bold]Generated[/]"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    result = runner.invoke(
        cli.main, ["--color", "always", "--provider", "deepseek", "plain"]
    )

    assert result.exit_code == 0
    assert result.stdout == "[bold]Generated[/]\n"
    assert "\x1b" not in result.output


def test_plain_does_not_show_a_status(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    _capture(monkeypatch, FakeProvider())
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    def fail(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("plain should not show a status spinner")

    monkeypatch.setattr(cli, "Status", fail)

    result = runner.invoke(cli.main, ["--provider", "deepseek", "plain"])

    assert result.exit_code == 0


def test_plain_errors_stay_plain(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    result = runner.invoke(
        cli.main, ["--color", "always", "--provider", "deepseek", "plain"]
    )

    assert result.exit_code == 1
    assert "DEEPSEEK_API_KEY is not set" in result.stderr
    assert "\x1b" not in result.output


def test_invalid_config_exits(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "config.toml"

    def fail() -> ConfigFile:
        raise ConfigError(f"{path}: invalid TOML")

    monkeypatch.setattr(cli, "load_config", fail)

    result = runner.invoke(cli.main, ["generate"])

    assert result.exit_code == 1
    assert "invalid TOML" in result.stderr
    assert str(path) in result.stderr


def test_unknown_config_keys_warn(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    no_side_effects: None,
) -> None:
    path = tmp_path / "config.toml"
    monkeypatch.setattr(
        cli,
        "load_config",
        lambda: ConfigFile(path=path, values={}, unknown_keys=("typo",)),
    )
    _capture(monkeypatch, FakeProvider())
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")

    result = runner.invoke(cli.main, ["--provider", "deepseek", "generate"])

    assert result.exit_code == 0
    assert "unknown config key" in result.stderr
    assert "typo" in result.stderr


def test_bare_cm_shows_help(runner: CliRunner) -> None:
    result = runner.invoke(cli.main, [])

    assert result.exit_code == 0
    assert "Usage:" in result.stdout
    assert "Missing command" not in result.output
    assert "\x1b" not in result.output


def test_help_supports_dash_h(runner: CliRunner) -> None:
    result = runner.invoke(cli.main, ["-h"])

    assert result.exit_code == 0
    assert "Usage:" in result.stdout
    assert "--completions" in result.stdout
    assert "--config" in result.stdout
    assert "--color" in result.stdout
    assert "generate" in result.stdout
    assert "\x1b" not in result.output


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_subcommand_help(runner: CliRunner, flag: str) -> None:
    for command in ("generate", "plain", "commit"):
        result = runner.invoke(cli.main, [command, flag])

        assert result.exit_code == 0
        assert "Usage:" in result.stdout
        assert "\x1b" not in result.output


def test_version_comes_from_package_metadata(runner: CliRunner) -> None:
    result = runner.invoke(cli.main, ["--version"])

    assert result.exit_code == 0
    assert importlib.metadata.version("cm") in result.stdout
    assert "\x1b" not in result.output


def test_config_prints_path_and_exits(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "cm" / "config.toml"
    monkeypatch.setattr(cli, "config_path", lambda: path)

    result = runner.invoke(cli.main, ["--config"])

    assert result.exit_code == 0
    assert result.stdout.strip() == str(path)


def test_config_does_not_create_file(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "cm" / "config.toml"
    monkeypatch.setattr(cli, "config_path", lambda: path)

    result = runner.invoke(cli.main, ["--config"])

    assert result.exit_code == 0
    assert not path.exists()
    assert not path.parent.exists()


def test_completions_writes_script(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = tmp_path / "completions" / "cm.bash"
    monkeypatch.setenv("BASH_COMPLETION_USER_DIR", str(tmp_path))
    monkeypatch.setattr(cli.importlib.metadata, "version", lambda name: "0.1.0")
    monkeypatch.setattr(completions.shutil, "which", lambda name: "/bin/bash")

    result = runner.invoke(cli.main, ["--completions"], prog_name="cm")

    assert result.exit_code == 0
    assert result.stdout.strip() == str(target)
    assert f"source {target}" in result.stderr
    assert target.exists()


def test_completions_warns_when_bash_is_missing(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = tmp_path / "completions" / "cm.bash"
    monkeypatch.setenv("BASH_COMPLETION_USER_DIR", str(tmp_path))
    monkeypatch.setattr(cli.importlib.metadata, "version", lambda name: "0.1.0")
    monkeypatch.setattr(completions.shutil, "which", lambda name: None)

    result = runner.invoke(cli.main, ["--completions"], prog_name="cm")

    assert result.exit_code == 0
    assert result.stdout.strip() == str(target)
    assert "bash was not found" in result.stderr


def test_completions_reports_write_errors(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli.importlib.metadata, "version", lambda name: "0.1.0")

    def fail(*args: object) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(cli, "install_bash_completion", fail)

    result = runner.invoke(cli.main, ["--completions"])

    assert result.exit_code != 0
    assert "disk full" in result.stderr


def test_color_always_emits_ansi(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    result = runner.invoke(
        cli.main, ["--color", "always", "--provider", "deepseek", "generate"]
    )

    assert result.exit_code == 1
    assert "\x1b[" in result.stderr


def test_color_never_emits_no_ansi(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    result = runner.invoke(
        cli.main, ["--color", "never", "--provider", "deepseek", "generate"]
    )

    assert result.exit_code == 1
    assert "\x1b" not in result.stderr


def test_color_auto_captured_emits_no_ansi(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    result = runner.invoke(
        cli.main, ["--color", "auto", "--provider", "deepseek", "generate"]
    )

    assert result.exit_code == 1
    assert "\x1b" not in result.stderr


def test_no_color_env_disables_ansi(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")

    result = runner.invoke(
        cli.main, ["--color", "auto", "--provider", "deepseek", "generate"]
    )

    assert result.exit_code == 1
    assert "\x1b" not in result.stderr


def test_force_color_env_enables_ansi(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")

    result = runner.invoke(
        cli.main, ["--color", "auto", "--provider", "deepseek", "generate"]
    )

    assert result.exit_code == 1
    assert "\x1b[" in result.stderr


def test_color_always_overrides_no_color_env(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")

    result = runner.invoke(
        cli.main, ["--color", "always", "--provider", "deepseek", "generate"]
    )

    assert result.exit_code == 1
    assert "\x1b[" in result.stderr


def test_force_color_beats_no_color_env(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("FORCE_COLOR", "1")

    result = runner.invoke(
        cli.main, ["--color", "auto", "--provider", "deepseek", "generate"]
    )

    assert result.exit_code == 1
    assert "\x1b[" in result.stderr


def test_color_never_overrides_force_color_env(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    no_side_effects: None,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")

    result = runner.invoke(
        cli.main, ["--color", "never", "--provider", "deepseek", "generate"]
    )

    assert result.exit_code == 1
    assert "\x1b" not in result.stderr


def _patch_commit(
    monkeypatch: pytest.MonkeyPatch,
    *,
    staged: bool,
    run_result: bool = True,
) -> dict[str, object]:
    captured: dict[str, object] = {}

    def fake_generate(
        _settings: Settings, *, staged: bool, error_console: object
    ) -> str:
        captured["staged"] = staged
        return "Generated message"

    def fake_commit(_message: str) -> str:
        return "ok"

    def fake_commit_all(_message: str) -> str:
        return "ok"

    def fake_run(
        message: str,
        commit: object,
        files: list[tuple[str, str]] | None = None,
    ) -> bool:
        captured["message"] = message
        captured["commit_kind"] = "staged" if commit is fake_commit else "all"
        captured["files"] = files
        return run_result

    def fake_files(*, staged: bool) -> list[tuple[str, str]]:
        captured["files_staged"] = staged
        return [("M", "src/cm/cli.py"), ("??", "notes.txt")]

    settings = Settings.from_sources({"deepseek_api_key": "secret"}, {})
    monkeypatch.setattr(cli, "_settings", lambda obj: settings)
    monkeypatch.setattr(cli, "_generate_message", fake_generate)
    monkeypatch.setattr(cli.git, "has_staged_changes", lambda: staged)
    monkeypatch.setattr(cli.git, "get_changed_files", fake_files)
    monkeypatch.setattr(cli.git, "commit", fake_commit)
    monkeypatch.setattr(cli.git, "commit_all", fake_commit_all)
    monkeypatch.setattr(cli, "_run_commit_app", fake_run)
    return captured


def test_commit_with_nothing_staged_generates_all_and_commits_all(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _patch_commit(monkeypatch, staged=False)

    result = runner.invoke(cli.main, ["commit"])

    assert result.exit_code == 0
    assert captured["staged"] is False
    assert captured["message"] == "Generated message"
    assert captured["commit_kind"] == "all"
    assert captured["files_staged"] is False
    assert captured["files"] == [("M", "src/cm/cli.py"), ("??", "notes.txt")]
    assert "committed" in result.stderr


def test_commit_with_staged_changes_uses_staged_diff(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _patch_commit(monkeypatch, staged=True)

    result = runner.invoke(cli.main, ["commit"])

    assert result.exit_code == 0
    assert captured["staged"] is True
    assert captured["commit_kind"] == "staged"
    assert captured["files_staged"] is True


def test_commit_staged_requires_staged_changes(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _patch_commit(monkeypatch, staged=False)

    result = runner.invoke(cli.main, ["--staged", "commit"])

    assert result.exit_code == 1
    assert "no staged changes" in result.stderr
    assert "message" not in captured


def test_commit_cancel_does_not_report_success(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_commit(monkeypatch, staged=True, run_result=False)

    result = runner.invoke(cli.main, ["commit"])

    assert result.exit_code == 0
    assert "commit cancelled" in result.stderr


def test_commit_reports_git_error(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> bool:
        raise cli.git.GitError("not a git repository")

    monkeypatch.setattr(cli.git, "has_staged_changes", fail)

    result = runner.invoke(cli.main, ["commit"])

    assert result.exit_code == 1
    assert "not a git repository" in result.stderr


def test_build_provider_selects_deepseek() -> None:
    settings = Settings.from_sources({"deepseek_api_key": "secret"}, {})
    assert isinstance(cli.build_provider(settings), DeepSeekProvider)


def test_build_provider_selects_bedrock() -> None:
    settings = Settings.from_sources({}, {})
    assert isinstance(cli.build_provider(settings), BedrockClaudeProvider)
