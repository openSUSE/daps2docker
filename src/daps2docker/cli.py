"""Command-line interface for daps2docker."""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
import traceback
from pathlib import Path

from daps2docker import __version__
from daps2docker.builder import DocumentBuilder
from daps2docker.config import DEFAULT_IMAGE, load_cascade_config, validate_image_name
from daps2docker.engine import ContainerEngine
from daps2docker.exceptions import Daps2DockerError
from daps2docker.staging import get_git_root, stage_sources

logger = logging.getLogger("daps2docker")


class CustomHelpFormatter(argparse.HelpFormatter):
    """Clean help formatter with readable option display."""

    def __init__(self, prog: str) -> None:
        super().__init__(prog, max_help_position=32, width=90)


def create_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="daps2docker",
        description="Build DAPS documentation inside a container (Podman or Docker).",
        formatter_class=CustomHelpFormatter,
        add_help=False,
    )

    # Positional arguments
    parser.add_argument(
        "target",
        nargs="?",
        default=".",
        help="Documentation directory or specific DC/XML/AsciiDoc file (default: current directory).",
    )
    parser.add_argument(
        "format",
        nargs="?",
        default=None,
        help="Specific format to build (e.g. html, pdf, epub). Overrides --formats.",
    )

    # Options
    options = parser.add_argument_group("Options")
    options.add_argument(
        "-h",
        "--help",
        action="store_true",
        help="Show this help message and exit.",
    )
    options.add_argument(
        "--help-extended",
        action="store_true",
        help="Show extended help including loaded configuration files.",
    )
    options.add_argument(
        "--version",
        action="version",
        version=f"daps2docker version {__version__}",
        help="Show version information and exit.",
    )
    options.add_argument(
        "-o",
        "--outputdir",
        type=Path,
        default=None,
        help="Path to output directory (default: newly created directory in /tmp).",
    )
    options.add_argument(
        "-e",
        "--engine",
        choices=["podman", "docker"],
        default=None,
        help="Preferred container engine (auto-detected if omitted).",
    )
    options.add_argument(
        "-c",
        "--image",
        default=None,
        help=f"Container image for building (default: {DEFAULT_IMAGE}).",
    )
    options.add_argument(
        "-f",
        "--formats",
        default=None,
        help="Comma-separated formats to build (e.g. 'html,pdf').",
    )
    options.add_argument(
        "-v",
        "--no-validate",
        action="store_true",
        help="Skip automatic document validation before building.",
    )
    options.add_argument(
        "-u",
        "--no-update",
        action="store_true",
        help="Do not automatically pull the container image.",
    )
    options.add_argument(
        "-b",
        "--bigfile",
        action="store_true",
        help="Also build a single-file document (bigfile).",
    )
    options.add_argument(
        "-j",
        "--json-filelist",
        action="store_true",
        help="Create a filelist.json in the output directory.",
    )
    options.add_argument(
        "-d",
        "--daps-param-file",
        type=Path,
        default=None,
        help="File containing extra DAPS parameters.",
    )
    options.add_argument(
        "-x",
        "--xslt-param-file",
        type=Path,
        default=None,
        help="File containing extra XSLT parameters.",
    )
    options.add_argument(
        "-g",
        "--debug",
        action="store_true",
        help="Enable debug mode (verbose logging).",
    )
    options.add_argument(
        "-n",
        "--no-info",
        action="store_true",
        help="Do not display container package versions.",
    )

    return parser


def setup_logging(debug: bool) -> None:
    """Configure terminal logging format and level."""
    log_level = logging.DEBUG if debug else logging.INFO
    formatter = logging.Formatter("[%(levelname)s] %(message)s")

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(log_level)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    root_logger.handlers.clear()
    root_logger.addHandler(handler)


def main(argv: list[str] | None = None) -> int:
    """Main CLI entry point."""
    if argv is None:
        argv = sys.argv[1:]

    parser = create_parser()
    args = parser.parse_args(argv)

    # Plain help does not need a valid configuration.
    if args.help:
        parser.print_help()
        return 0

    if args.image:
        try:
            validate_image_name(args.image)
        except Daps2DockerError as err:
            print(f"[ERROR] {err.message}", file=sys.stderr)
            return err.exit_code

    # Initial target and git root resolution for config cascade
    target_path = Path(args.target).resolve()
    git_root = get_git_root(target_path)
    try:
        config = load_cascade_config(git_root=git_root)
    except Daps2DockerError as err:
        print(f"[ERROR] {err.message}", file=sys.stderr)
        return err.exit_code

    # Extended help includes configuration details.
    if args.help_extended:
        parser.print_help()
        print("\nExtended Information:")
        print(f"  Container image: {config.containername}")
        print(f"  Valid targets: {', '.join(sorted(config.valid_formats.keys()))}")
        print("  Configuration files found (in load order):")
        if config.loaded_files:
            for f in config.loaded_files:
                print(f"    => {f}")
        else:
            print("    (none)")
        return 0

    # Command line option overrides
    debug = args.debug or config.debug
    setup_logging(debug)

    logger.info("Using daps2docker v%s", __version__)
    if config.loaded_files:
        logger.info("Using conf files: %s", " ".join(str(f) for f in config.loaded_files))

    if args.engine:
        config.container_engine = args.engine
    if args.image:
        config.containername = args.image
        config.autoupdate = False
    if args.no_validate:
        config.autovalidate = False
    if args.no_update:
        config.autoupdate = False
    if args.bigfile:
        config.createbigfile = True
    if args.json_filelist:
        config.createjsonfilelist = True
    if args.no_info:
        config.info = False
    config.debug = debug

    # Formats to build
    if args.format:
        requested_formats = [args.format.strip()]
    elif args.formats:
        requested_formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    else:
        requested_formats = list(config.formats)

    # Validate formats
    for fmt in requested_formats:
        if fmt != "validate" and fmt not in config.valid_formats:
            supported = ", ".join(sorted(config.valid_formats.keys()))
            logger.error(
                "Requested format '%s' is not supported.\nSupported formats: %s", fmt, supported
            )
            return 1

    # Check parameter files constraint
    if (args.daps_param_file or args.xslt_param_file) and len(requested_formats) > 1:
        logger.error(
            "When using parameter files, only one format can be built. Please specify a single format."
        )
        return 1

    # Output directory
    if args.outputdir:
        output_dir = args.outputdir.resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
    else:
        output_dir = Path(tempfile.mkdtemp(prefix="daps2docker-", dir="/tmp")).resolve()

    logger.info("Using output directory %s", output_dir)
    logger.info("Building formats: %s", ", ".join(requested_formats))

    # Initialize Container Engine
    try:
        engine = ContainerEngine(config.container_engine)
        logger.info("Using container engine '%s'", engine.name)
    except Daps2DockerError as err:
        logger.error(err.message)
        return err.exit_code

    # Staging & Building in temporary workspace
    with tempfile.TemporaryDirectory(prefix="d2drunner-", dir="/tmp") as host_temp_str:
        host_temp_dir = Path(host_temp_str).resolve()
        try:
            _, _, relative_subdir = stage_sources(target_path, host_temp_dir)
        except Daps2DockerError as err:
            logger.error(err.message)
            return err.exit_code

        try:
            with engine.session(
                image_name=config.containername,
                host_staging_dir=host_temp_dir,
                autoupdate=config.autoupdate,
            ) as session:
                builder = DocumentBuilder(
                    config=config,
                    engine=engine,
                    session=session,
                    relative_subdir=relative_subdir,
                    output_dir=output_dir,
                    daps_param_file=args.daps_param_file,
                    xslt_param_file=args.xslt_param_file,
                )
                builder.build_all(target_path, requested_formats)
        except Daps2DockerError as err:
            logger.error(err.message)
            if debug:
                traceback.print_exc()
            return err.exit_code
        except Exception as err:  # noqa: BLE001
            logger.error("Unexpected error: %s", err)
            if debug:
                traceback.print_exc()
            return 1

    filelist_file = output_dir / "filelist"
    if filelist_file.is_file() and filelist_file.read_text().strip():
        print("Your output documents are:")
        print(filelist_file.read_text().rstrip())
        logger.info("All done. Output is in %s", output_dir)
        return 0

    logger.error("Oh no. There are no documents for you.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
