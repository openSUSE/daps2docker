"""Tests for configuration parsing and cascading."""

from pathlib import Path

import pytest

from daps2docker.config import (
    Config,
    apply_dict_to_config,
    load_cascade_config,
    parse_legacy_config,
    parse_simple_toml,
    validate_image_name,
)
from daps2docker.exceptions import ConfigError


def test_default_config() -> None:
    config = Config()
    assert "html" in config.formats
    assert "pdf" in config.formats
    assert "registry.opensuse.org" in config.containername
    assert config.autoupdate is True
    assert config.autovalidate is True


def test_parse_legacy_config() -> None:
    content = """
    # Sample legacy config
    container_engine="podman"
    containername="custom/image:1.0"
    formats="html,pdf,epub"
    autoupdate=0
    autovalidate=1
    valid_formats=(\
      ["html"]="--draft --meta" \
      ["pdf"]="--grayscale" \
    )
    """
    data = parse_legacy_config(content)
    assert data["container_engine"] == "podman"
    assert data["containername"] == "custom/image:1.0"
    assert data["formats"] == ["html", "pdf", "epub"]
    assert data["autoupdate"] is False
    assert data["autovalidate"] is True
    assert data["valid_formats"]["html"] == "--draft --meta"
    assert data["valid_formats"]["pdf"] == "--grayscale"


def test_parse_legacy_config_with_single_format_override() -> None:
    content = """
    valid_formats["html"]="--remarks --draft"
    """
    data = parse_legacy_config(content)
    assert data["valid_formats"]["html"] == "--remarks --draft"


def test_parse_simple_toml() -> None:
    content = """
    # Simple TOML
    container_engine = "docker"
    containername = "myimage:latest"
    formats = ["html", "pdf"]
    autoupdate = false
    debug = true
    """
    data = parse_simple_toml(content)
    assert data["container_engine"] == "docker"
    assert data["containername"] == "myimage:latest"
    assert data["formats"] == ["html", "pdf"]
    assert data["autoupdate"] is False
    assert data["debug"] is True


def test_apply_dict_to_config() -> None:
    config = Config()
    apply_dict_to_config(
        config,
        {
            "container_engine": "podman",
            "containername": "test-image",
            "formats": "html,text",
            "autoupdate": False,
            "debug": True,
            "valid_formats": {"html": "--custom-flag"},
        },
    )
    assert config.container_engine == "podman"
    assert config.containername == "test-image"
    assert config.formats == ["html", "text"]
    assert config.autoupdate is False
    assert config.debug is True
    assert config.valid_formats["html"] == "--custom-flag"


def test_cascade_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTAINER_ENGINE", "podman")
    monkeypatch.setenv("D2D_IMAGE", "custom-env-image:latest")
    monkeypatch.setenv("DAPS2DOCKER_DEBUG", "1")

    config = load_cascade_config()
    assert config.container_engine == "podman"
    assert config.containername == "custom-env-image:latest"
    assert config.autoupdate is False  # D2D_IMAGE sets autoupdate = False
    assert config.debug is True


def test_apply_dict_to_config_boolean_strings() -> None:
    config = Config()
    apply_dict_to_config(
        config,
        {"autoupdate": "false", "autovalidate": "TRUE", "debug": "0"},
    )
    assert config.autoupdate is False
    assert config.autovalidate is True
    assert config.debug is False


def test_apply_dict_to_config_invalid_boolean() -> None:
    with pytest.raises(ConfigError, match="Invalid boolean value"):
        apply_dict_to_config(Config(), {"debug": "maybe"})


def test_validate_image_name() -> None:
    validate_image_name("registry.example.com/docs/image:latest")
    validate_image_name("abc123")
    with pytest.raises(ConfigError, match="not a plausible image name"):
        validate_image_name("bad image name")


def test_local_checkout_config_is_loaded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from daps2docker import config as config_module

    package_dir = tmp_path / "src" / "daps2docker"
    package_dir.mkdir(parents=True)
    fake_module = package_dir / "config.py"
    fake_module.write_text("", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    local_config = tmp_path / "config"
    local_config.write_text('container_engine="podman"\n', encoding="utf-8")

    monkeypatch.setattr(config_module, "__file__", str(fake_module))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for key in ("CONTAINER_ENGINE", "D2D_IMAGE", "DAPS2DOCKER_DEBUG"):
        monkeypatch.delenv(key, raising=False)

    config = config_module.load_cascade_config()

    assert config.container_engine == "podman"
    assert local_config in config.loaded_files
