"""Configuration handling for daps2docker.

Supports modern TOML configuration files as well as legacy bash-style config files.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from daps2docker.exceptions import ConfigError

try:
    import tomllib
except ModuleNotFoundError:
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:
        tomllib = None  # type: ignore[assignment]

DEFAULT_IMAGE = "registry.opensuse.org/documentation/containers/15.6/opensuse-daps-toolchain:latest"
DEFAULT_FORMATS = ["validate", "bigfile", "html", "pdf"]

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off", ""}
_IMAGE_RE = re.compile(r"(?:[-_.a-zA-Z0-9]+(?:/[-_.a-zA-Z0-9]+)*(?::[-_.a-zA-Z0-9]+)?|[0-9a-f]+)\Z")

DEFAULT_VALID_FORMATS: dict[str, str] = {
    "bigfile": "--novalid --norefcheck",
    "epub": "--norefcheck",
    "html": "--draft --meta --norefcheck --nostatic --remarks",
    "online-docs": "--noepub --nohtml --nopdf --noset --optipng",
    "pdf": "--draft --grayscale --meta --norefcheck --remarks",
    "package-html": "--desktopfiles --documentfiles --pagefiles --single",
    "package-pdf": "--desktopfiles --documentfiles --grayscale --pagefiles",
    "package-src": "--locdrop --optipng",
    "single-html": "--draft --meta --norefcheck --nostatic --remarks",
    "text": "--ignore-styleroot --norefcheck",
    "webhelp": "--draft --norefcheck --nosearch --nostatic --remarks",
    "validate": "",
    "metadata": "",
}


@dataclass
class Config:
    """daps2docker configuration settings."""

    container_engine: str | None = None
    containername: str = DEFAULT_IMAGE
    formats: list[str] = field(default_factory=lambda: list(DEFAULT_FORMATS))
    valid_formats: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_VALID_FORMATS))
    autoupdate: bool = True
    autovalidate: bool = True
    validatetables: bool = True
    createbigfile: bool = False
    metadata: bool = True
    info: bool = True
    debug: bool = False
    createjsonfilelist: bool = False
    loaded_files: list[Path] = field(default_factory=list)


def validate_image_name(name: str) -> None:
    """Reject container image names that are clearly malformed."""
    if not _IMAGE_RE.fullmatch(name.strip()):
        raise ConfigError(f"Container image '{name}' is not a plausible image name.")


def _as_bool(value: Any) -> bool:
    """Convert config values to bool without treating ``"false"`` as true."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in _TRUE_VALUES:
            return True
        if normalized in _FALSE_VALUES:
            return False
    raise ConfigError(f"Invalid boolean value: {value!r}")


def _parse_legacy_value(val: str) -> Any:
    val = val.strip()
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    if val in ("1", "true", "True"):
        return True
    if val in ("0", "false", "False"):
        return False
    return val


def parse_legacy_config(content: str) -> dict[str, Any]:
    """Parse legacy shell-style config file."""
    data: dict[str, Any] = {}
    array_pattern = re.compile(r'\["([^"]+)"\]="([^"]*)"')

    in_valid_formats = False
    valid_formats: dict[str, str] = {}

    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue

        if "valid_formats=(" in line:
            in_valid_formats = True
            for match in array_pattern.finditer(line):
                valid_formats[match.group(1)] = match.group(2)
            if ")" in line and not line.endswith("\\"):
                in_valid_formats = False
            continue

        if in_valid_formats:
            for match in array_pattern.finditer(line):
                valid_formats[match.group(1)] = match.group(2)
            if ")" in line:
                in_valid_formats = False
            continue

        if "=" in line:
            key, val = line.split("=", 1)
            key = key.strip()
            # Handle valid_formats["html"]="value"
            dict_match = re.match(r'valid_formats\["([^"]+)"\]', key)
            if dict_match:
                fmt_key = dict_match.group(1)
                valid_formats[fmt_key] = str(_parse_legacy_value(val))
                continue

            parsed_val = _parse_legacy_value(val)
            if key == "formats" and isinstance(parsed_val, str):
                data["formats"] = [
                    f.strip() for f in parsed_val.replace(" ", ",").split(",") if f.strip()
                ]
            else:
                data[key] = parsed_val

    if valid_formats:
        data["valid_formats"] = valid_formats

    return data


def parse_simple_toml(content: str) -> dict[str, Any]:
    """Fallback simple TOML parser for basic key/value pairs if tomllib is unavailable."""
    data: dict[str, Any] = {}
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "[")):
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                data[key] = val[1:-1]
            elif val.lower() == "true":
                data[key] = True
            elif val.lower() == "false":
                data[key] = False
            elif val.startswith("[") and val.endswith("]"):
                items = [item.strip().strip("\"'") for item in val[1:-1].split(",") if item.strip()]
                data[key] = items
            else:
                try:
                    data[key] = int(val)
                except ValueError:
                    data[key] = val
    return data


def load_config_file(path: Path) -> dict[str, Any]:
    """Load configuration from a file (TOML or legacy format)."""
    if not path.is_file():
        return {}

    try:
        content = path.read_text(encoding="utf-8")
    except OSError as err:
        raise ConfigError(f"Failed to read config file {path}: {err}") from err

    if path.suffix == ".toml":
        if tomllib is not None:
            try:
                parsed = tomllib.loads(content)
                # If wrapped under [daps2docker] section, unwrap
                if "daps2docker" in parsed and isinstance(parsed["daps2docker"], dict):
                    return parsed["daps2docker"]
                return parsed
            except Exception as err:
                raise ConfigError(f"Invalid TOML in config file {path}: {err}") from err
        return parse_simple_toml(content)

    # Legacy bash format
    return parse_legacy_config(content)


def apply_dict_to_config(config: Config, data: dict[str, Any]) -> None:
    """Apply dictionary values onto a Config instance."""
    for key, value in data.items():
        if key == "container_engine" and isinstance(value, str):
            config.container_engine = value.strip().lower()
        elif key in ("containername", "imagename", "image") and isinstance(value, str):
            validate_image_name(value)
            config.containername = value.strip()
        elif key == "formats":
            if isinstance(value, str):
                config.formats = [
                    f.strip() for f in value.replace(" ", ",").split(",") if f.strip()
                ]
            elif isinstance(value, list):
                config.formats = [str(f).strip() for f in value if str(f).strip()]
        elif key == "valid_formats" and isinstance(value, dict):
            config.valid_formats.update(value)
        elif key in ("autoupdate", "container_update"):
            config.autoupdate = _as_bool(value)
        elif key in ("autovalidate", "auto_validate"):
            config.autovalidate = _as_bool(value)
        elif key in ("validatetables", "validate_tables"):
            config.validatetables = _as_bool(value)
        elif key in ("createbigfile", "create_bigfile"):
            config.createbigfile = _as_bool(value)
        elif key in ("createjsonfilelist", "json_filelist"):
            config.createjsonfilelist = _as_bool(value)
        elif key == "metadata":
            config.metadata = _as_bool(value)
        elif key == "info":
            config.info = _as_bool(value)
        elif key == "debug":
            config.debug = _as_bool(value)


def _local_checkout_config() -> Path | None:
    """Return the legacy ``config`` file next to a source checkout, if any."""
    root = Path(__file__).resolve().parents[2]
    candidate = root / "config"
    if candidate.is_file() and (root / "pyproject.toml").is_file():
        return candidate
    return None


def load_cascade_config(git_root: Path | None = None) -> Config:
    """Load configuration using the priority cascade."""
    config = Config()

    candidate_files: list[Path] = [
        # 1. System configs
        Path("/etc/daps2docker/config.toml"),
        Path("/etc/daps2docker/config"),
    ]

    # 2. Legacy config from a local source checkout
    local_config = _local_checkout_config()
    if local_config:
        candidate_files.append(local_config)

    # 3. User configs
    candidate_files.extend(
        [
            Path.home() / ".config" / "daps2docker" / "config.toml",
            Path.home() / ".config" / "daps2docker" / "config",
        ]
    )

    # 4. Repository configs
    if git_root:
        candidate_files.extend(
            [
                git_root / ".daps2docker.toml",
                git_root / ".daps2docker.conf",
            ]
        )

    for file_path in candidate_files:
        if file_path.is_file():
            data = load_config_file(file_path)
            apply_dict_to_config(config, data)
            config.loaded_files.append(file_path)

    # 5. Environment variable overrides
    env_engine = os.environ.get("CONTAINER_ENGINE")
    if env_engine:
        config.container_engine = env_engine.strip().lower()

    env_image = os.environ.get("D2D_IMAGE")
    if env_image:
        validate_image_name(env_image)
        config.containername = env_image.strip()
        config.autoupdate = False

    if os.environ.get("DAPS2DOCKER_DEBUG") in ("1", "true", "True"):
        config.debug = True

    return config
