"""Tests for CLI arguments, parser, and main execution flow."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from daps2docker.cli import create_parser, main
from daps2docker.exceptions import ConfigError


def test_parser_defaults() -> None:
    parser = create_parser()
    args = parser.parse_args([])
    assert args.target == "."
    assert args.format is None
    assert args.outputdir is None
    assert args.engine is None
    assert args.no_validate is False
    assert args.no_update is False


def test_parser_custom_args() -> None:
    parser = create_parser()
    args = parser.parse_args(
        [
            "my-doc/DC-book",
            "html",
            "-o",
            "/tmp/custom_out",
            "-e",
            "podman",
            "-v",
            "-u",
            "-b",
            "-j",
            "-g",
        ]
    )
    assert args.target == "my-doc/DC-book"
    assert args.format == "html"
    assert args.outputdir == Path("/tmp/custom_out")
    assert args.engine == "podman"
    assert args.no_validate is True
    assert args.no_update is True
    assert args.bigfile is True
    assert args.json_filelist is True
    assert args.debug is True


def test_main_help_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--help"])
    assert code == 0
    captured = capsys.readouterr()
    assert "Build DAPS documentation" in captured.out


def test_main_help_extended_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--help-extended"])
    assert code == 0
    captured = capsys.readouterr()
    assert "Extended Information:" in captured.out
    assert "Valid targets:" in captured.out


def test_main_unsupported_format(tmp_path: Path) -> None:
    doc_dir = tmp_path / "doc"
    doc_dir.mkdir()
    code = main([str(doc_dir), "unsupported_xyz_format"])
    assert code == 1


def test_main_param_files_multiple_formats_error(tmp_path: Path) -> None:
    param_file = tmp_path / "dummy.param"
    param_file.write_text("x=1", encoding="utf-8")
    code = main([str(tmp_path), "-f", "html,pdf", "-x", str(param_file)])
    assert code == 1


def test_main_successful_mocked_run(tmp_path: Path) -> None:
    doc_dir = tmp_path / "docs"
    doc_dir.mkdir()
    (doc_dir / "DC-example").write_text("dummy", encoding="utf-8")

    out_dir = tmp_path / "out"

    with (
        patch("daps2docker.cli.ContainerEngine") as mock_engine_cls,
        patch("daps2docker.cli.DocumentBuilder") as mock_builder_cls,
    ):
        mock_engine = MagicMock()
        mock_engine.name = "podman"
        mock_engine_cls.return_value = mock_engine

        # Mock session context manager
        mock_session = MagicMock()
        mock_engine.session.return_value.__enter__.return_value = mock_session

        mock_builder = MagicMock()
        mock_builder_cls.return_value = mock_builder

        # Create output filelist to simulate success
        def mock_build_all(target: Path, fmts: list[str]) -> list[str]:
            out_dir.mkdir(parents=True, exist_ok=True)
            fl = out_dir / "filelist"
            fl.write_text(f"{out_dir}/book.html\n", encoding="utf-8")
            return [f"{out_dir}/book.html"]

        mock_builder.build_all.side_effect = mock_build_all

        code = main([str(doc_dir), "html", "-o", str(out_dir), "-e", "podman"])
        assert code == 0


def test_help_does_not_load_config(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unexpected_load(*args: object, **kwargs: object) -> None:
        raise AssertionError("Config must not be loaded for --help")

    monkeypatch.setattr("daps2docker.cli.load_cascade_config", unexpected_load)

    assert main(["--help"]) == 0
    assert "Build DAPS documentation" in capsys.readouterr().out


def test_invalid_image_is_reported(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main([str(tmp_path), "html", "-c", "bad image name"]) == 1
    assert "not a plausible image name" in capsys.readouterr().err


def test_config_error_is_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def broken_load(*args: object, **kwargs: object) -> None:
        raise ConfigError("bad config")

    monkeypatch.setattr("daps2docker.cli.load_cascade_config", broken_load)

    assert main([str(tmp_path), "html"]) == 1
    assert "bad config" in capsys.readouterr().err
