"""DAPS build orchestration inside the container."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from pathlib import Path, PurePosixPath
from typing import Any

from daps2docker.config import Config
from daps2docker.engine import ContainerEngine, ContainerSession
from daps2docker.exceptions import BuildError, StagingError, ValidationError

logger = logging.getLogger(__name__)


def build_xslt_parameters(param_file: Path) -> list[str]:
    """Parse XSLT parameter file and convert to DAPS arguments."""
    params: list[str] = []
    if not param_file.is_file():
        logger.warning("XSLT parameter file '%s' does not exist.", param_file)
        return params

    for line in param_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            params.append(f"--stringparam={line}")
        else:
            logger.warning("Ignoring invalid line in XSLT parameter file: %s", line)
    return params


def build_daps_parameters(
    param_file: Path, format_name: str, valid_formats: dict[str, str]
) -> list[str]:
    """Parse DAPS parameter file and filter valid parameters."""
    params: list[str] = []
    if not param_file.is_file():
        logger.warning("DAPS parameter file '%s' does not exist.", param_file)
        return params

    allowed_raw = valid_formats.get(format_name, "")
    allowed = set(allowed_raw.split())

    for line in param_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for token in line.split():
            if token in allowed:
                params.append(token)
            else:
                logger.warning(
                    "DAPS parameter '%s' dropped (not valid for format '%s')",
                    token,
                    format_name,
                )
    return params


class DocumentBuilder:
    """Coordinates validation and document building with DAPS."""

    def __init__(
        self,
        config: Config,
        engine: ContainerEngine,
        session: ContainerSession,
        relative_subdir: Path,
        output_dir: Path,
        daps_param_file: Path | None = None,
        xslt_param_file: Path | None = None,
    ) -> None:
        self.config = config
        self.engine = engine
        self.session = session
        self.relative_subdir = relative_subdir
        self.output_dir = output_dir
        self.daps_param_file = daps_param_file
        self.xslt_param_file = xslt_param_file

        self.container_source_dir = str(
            PurePosixPath(self.session.container_temp_dir) / "source" / self.relative_subdir
        )
        self.host_source_dir = self.session.host_temp_dir / "source" / self.relative_subdir

        self.filelist: list[str] = []
        self.filelist_json: dict[str, dict[str, Any]] = {}

    def log_container_packages(self) -> None:
        """Log installed RPM package versions inside the container."""
        query_format = "       - %{NAME}: %{VERSION}\n"
        pkgs = [
            "daps",
            "ditaa",
            "libxslt-tools",
            "libxml2-tools",
            "xmlgraphics-fop",
            "xmlstarlet",
            "docbook_5",
            "docbook_4",
            "geekodoc",
            "novdoc",
            "docbook-xsl-stylesheets",
            "docbook5-xsl-stylesheets",
            "suse-xsl-stylesheets",
            "jing",
            "rsvg-convert",
        ]
        res = self.engine.exec_cmd(
            self.session.container_id,
            ["rpm", "-q", "--qf", query_format] + pkgs,
        )
        if res.returncode == 0:
            logger.info("Container package versions:\n%s", res.stdout.strip())

    def discover_input_files(self, target_path: Path) -> list[str]:
        """Discover DC files to build."""
        resolved = target_path.resolve()

        if resolved.is_file():
            name = resolved.name
            if name.startswith("DC-"):
                return [name]
            # Check for xml/*.xml or adoc/*.adoc
            parent_name = resolved.parent.name
            if parent_name in ("xml", "adoc") and resolved.suffix in (".xml", ".adoc"):
                # The parent directory is already part of relative_subdir when
                # the source tree is staged. Adding it again duplicates the path.
                return [name]
            raise StagingError(f"File '{resolved}' is not a valid DC or XML/AsciiDoc source file.")

        if resolved.is_dir():
            # Search for DC-* in the staged directory
            dc_files = sorted([f.name for f in self.host_source_dir.glob("DC-*") if f.is_file()])
            if not dc_files:
                raise StagingError(f"No DC files found in directory '{resolved}'.")
            return dc_files

        raise StagingError(f"Input path '{target_path}' does not exist.")

    def _setup_dapsrc(self) -> None:
        """Create DAPS config files in host temp dir and set initial profile."""
        geekodoc_file = self.session.host_temp_dir / "d2d-dapsrc-geekodoc"
        geekodoc_file.write_text(
            'DOCBOOK5_RNG_URI="urn:x-suse:rng:v2:geekodoc-flat"\n', encoding="utf-8"
        )

        db52_file = self.session.host_temp_dir / "d2d-dapsrc-db52"
        db52_file.write_text(
            'DOCBOOK5_RNG_URI="file:///usr/share/xml/docbook/schema/rng/5.2/docbookxi.rng"\n',
            encoding="utf-8",
        )

        # Ensure container config directory exists
        self.engine.exec_cmd(
            self.session.container_id,
            ["mkdir", "-p", "/root/.config/daps"],
        )

    def _set_dapsrc_profile(self, profile: str) -> None:
        src_file = self.session.host_temp_dir / f"d2d-dapsrc-{profile}"
        self.engine.copy_to(self.session.container_id, src_file, "/root/.config/daps/dapsrc")

    def _get_dc_flag(self, dc_file: str) -> str:
        """Return the DAPS flag for the discovered input file.

        XML/AsciiDoc sources are discovered as bare file names because
        ``relative_subdir`` already contains ``xml/`` or ``adoc/``. DAPS needs
        ``-m`` (MAIN file) for those, while DC files use ``-d``.
        """
        parts = self.relative_subdir.parts
        if parts and parts[-1] in ("xml", "adoc"):
            return "-m"
        return "-d"

    def validate_document(self, dc_file: str) -> None:
        """Validate document before building."""
        dm = self._get_dc_flag(dc_file)
        container_dc_path = f"{self.container_source_dir}/{dc_file}"

        if not self.config.autovalidate:
            self._set_dapsrc_profile("db52")
            return

        logger.info("Validating %s...", dc_file)
        self._set_dapsrc_profile("geekodoc")

        daps_cmd = ["daps", "--color=0"]
        if self.config.debug:
            daps_cmd.append("--debug")
        daps_cmd.extend([dm, container_dc_path, "validate"])

        res = self.engine.exec_cmd(self.session.container_id, daps_cmd)
        if res.returncode == 0:
            logger.debug("GeekoDoc validation succeeded for %s", dc_file)
            self._record_json_entry(dc_file, "validate", "succeeded")
            return

        # Fallback to DocBook 5.2
        logger.debug("GeekoDoc validation failed for %s, falling back to DocBook 5.2", dc_file)
        self._set_dapsrc_profile("db52")
        res = self.engine.exec_cmd(self.session.container_id, daps_cmd)
        if res.returncode == 0:
            logger.warning(
                "%s has validation issues with GeekoDoc schema. It validates with DocBook 5.2.",
                dc_file,
            )
            self._record_json_entry(dc_file, "validate", "succeeded")
            return

        self._record_json_entry(dc_file, "validate", "failed")
        raise ValidationError(
            f"Validation failed for {dc_file}:\n{res.stdout.strip()}\n{res.stderr.strip()}"
        )

    def _result_relative_path(self, stdout: str) -> str | None:
        """Find the build artifact path in DAPS output.

        DAPS prints several absolute paths, especially with ``--debug``. The
        last one is often ``build/log/make_*.log``, not the document itself.
        Only accept stand-alone paths below this document's build directory
        that still exist on the host after the build.
        """
        prefix = f"{self.container_source_dir}/build/"
        candidates: list[str] = []

        for raw_line in stdout.splitlines():
            line = raw_line.strip().rstrip("\r")
            if not line.startswith(prefix) or any(char.isspace() for char in line):
                continue

            relative = line[len(prefix) :].lstrip("/")
            if not relative:
                continue

            parts = PurePosixPath(relative).parts
            if parts and parts[0] in {"log", ".profiled", ".images"}:
                continue
            if line.endswith(".log"):
                continue

            if (self.host_source_dir / "build" / relative).exists():
                candidates.append(relative)

        return candidates[-1] if candidates else None

    def build_format(self, dc_file: str, format_name: str) -> Path | None:
        """Build a specific output format for a DC file."""
        dm = self._get_dc_flag(dc_file)
        container_dc_path = f"{self.container_source_dir}/{dc_file}"

        # Subcommand resolution
        if format_name == "single-html":
            format_subcmd = ["html", "--single"]
        else:
            format_subcmd = [format_name]

        # Extra parameters from files; valid_formats is only a whitelist for
        # filtering them, not a set of flags to add to every build.
        extra_daps = []
        if self.daps_param_file:
            extra_daps = build_daps_parameters(
                self.daps_param_file,
                format_name,
                self.config.valid_formats,
            )

        extra_xslt = []
        if self.xslt_param_file:
            extra_xslt = build_xslt_parameters(self.xslt_param_file)

        daps_cmd = ["daps", "--color=0"]
        if self.config.debug:
            daps_cmd.append("--debug")
        daps_cmd.extend([dm, container_dc_path])
        daps_cmd.extend(format_subcmd)
        daps_cmd.extend(extra_daps)
        daps_cmd.extend(extra_xslt)

        logger.info("Building format '%s' for %s...", format_name, dc_file)
        res = self.engine.exec_cmd(self.session.container_id, daps_cmd, stream=True)

        if res.returncode != 0:
            self._record_json_entry(dc_file, format_name, "failed")
            raise BuildError(
                f"Failed to build format '{format_name}' for {dc_file}:\n"
                f"{res.stdout.strip()}\n{res.stderr.strip()}"
            )

        # Map the DAPS result path back to the host output directory
        rel_output = self._result_relative_path(res.stdout)
        final_path = self.output_dir / rel_output if rel_output else self.output_dir
        self.filelist.append(str(final_path))
        self._record_json_entry(dc_file, format_name, "succeeded", str(final_path))

        # Check bigfile requirement
        if self.config.createbigfile:
            bigfile_cmd = ["daps", "--color=0"]
            if self.config.debug:
                bigfile_cmd.append("--debug")
            bigfile_cmd.extend([dm, container_dc_path, "bigfile"])
            bf_res = self.engine.exec_cmd(self.session.container_id, bigfile_cmd, stream=True)
            if bf_res.returncode == 0:
                bf_rel = self._result_relative_path(bf_res.stdout)
                if bf_rel:
                    bf_final = self.output_dir / bf_rel
                    self.filelist.append(str(bf_final))
                    self._record_json_entry(dc_file, "bigfile", "succeeded", str(bf_final))

        return final_path

    def extract_metadata(self, dc_file: str) -> None:
        """Extract document metadata if enabled."""
        if not self.config.metadata:
            return

        dm = self._get_dc_flag(dc_file)
        container_dc_path = f"{self.container_source_dir}/{dc_file}"
        # Keep the original basename (for example main.xml.meta for xml/main.xml)
        # while using a flat container path that is guaranteed to exist.
        meta_name = f"{Path(dc_file).name}.meta"
        container_meta_file = f"{self.session.container_temp_dir}/{meta_name}"

        daps_cmd = [
            "daps",
            "--color=0",
            dm,
            container_dc_path,
            "metadata",
            "--output",
            container_meta_file,
        ]
        res = self.engine.exec_cmd(self.session.container_id, daps_cmd)
        if res.returncode == 0:
            target_meta = self.output_dir / meta_name
            self.engine.copy_from(
                self.session.container_id,
                container_meta_file,
                target_meta,
            )
            self.filelist.append(str(target_meta))
            logger.debug("Generated metadata at %s", target_meta)

    def _record_json_entry(
        self,
        doc: str,
        fmt: str,
        status: str,
        file_path: str | None = None,
    ) -> None:
        key = hashlib.md5(f"{doc} {fmt}".encode()).hexdigest()[:8]
        self.filelist_json[key] = {
            "document": doc,
            "format": fmt,
            "status": status,
            "file": file_path if file_path else False,
        }

    def collect_outputs(self) -> None:
        """Copy generated build files to the destination output directory."""
        staged_build = self.host_source_dir / "build"
        self.output_dir.mkdir(parents=True, exist_ok=True)

        if staged_build.is_dir():
            for item in staged_build.iterdir():
                dst = self.output_dir / item.name
                if item.is_dir():
                    if dst.exists():
                        shutil.rmtree(dst)
                    shutil.copytree(item, dst, ignore_dangling_symlinks=True)
                elif item.is_file():
                    shutil.copy2(item, dst)

        # Write filelist
        if self.filelist:
            filelist_path = self.output_dir / "filelist"
            filelist_path.write_text("\n".join(self.filelist) + "\n", encoding="utf-8")

        # Write filelist.json if requested
        if self.config.createjsonfilelist:
            json_path = self.output_dir / "filelist.json"
            json_path.write_text(json.dumps(self.filelist_json, indent=2) + "\n", encoding="utf-8")

    def build_all(self, target_path: Path, requested_formats: list[str]) -> list[str]:
        """Execute complete validation and build pipeline for all target files."""
        if self.config.info:
            self.log_container_packages()

        self._setup_dapsrc()
        dc_files = self.discover_input_files(target_path)
        logger.info("Found input file(s): %s", ", ".join(dc_files))

        # Filter out 'validate' pseudo-format from build list
        formats_to_build = [f for f in requested_formats if f != "validate"]
        if not formats_to_build:
            formats_to_build = ["html"]

        for dc_file in dc_files:
            self.validate_document(dc_file)
            for fmt in formats_to_build:
                self.build_format(dc_file, fmt)
            self.extract_metadata(dc_file)

        self.collect_outputs()
        return self.filelist
