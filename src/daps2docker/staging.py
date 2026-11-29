"""Staging documentation source tree into a temporary directory."""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from daps2docker.exceptions import StagingError

logger = logging.getLogger(__name__)

# Patterns matching the exclusions used by the old shell implementation:
# ``--exclude=build/``, ``--exclude=.git``, etc. They apply at any depth.
EXCLUDED_NAMES = {
    "build",
    ".git",
    ".venv",
    ".agents",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
}

# The shell used ``--exclude=/templates/``, which is anchored at the source
# root. A nested directory called "templates" may be real documentation content.
ROOT_EXCLUDED_NAMES = {"templates"}


def get_git_root(path: Path) -> Path | None:
    """Find the top-level Git repository root for a given path."""
    target_dir = path if path.is_dir() else path.parent
    try:
        res = subprocess.run(
            ["git", "-C", str(target_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            root_str = res.stdout.strip()
            if root_str:
                return Path(root_str).resolve()
    except OSError:
        pass
    return None


def _stage_tree(source_root: Path, target_dir: Path) -> None:
    """Stage sources recursively using pure Python, dereferencing valid symlinks without requiring rsync."""

    def copy_tree(
        src_dir: Path,
        dst_dir: Path,
        ancestors: frozenset[Path],
        is_root: bool = False,
    ) -> None:
        real_dir = src_dir.resolve()
        if real_dir in ancestors:
            logger.debug("Skipping symlink loop: %s", src_dir)
            return

        dst_dir.mkdir(parents=True, exist_ok=True)
        next_ancestors = ancestors | {real_dir}

        for entry in src_dir.iterdir():
            if entry.name in EXCLUDED_NAMES or (is_root and entry.name in ROOT_EXCLUDED_NAMES):
                continue

            dst = dst_dir / entry.name
            try:
                if entry.is_symlink():
                    try:
                        resolved = entry.resolve(strict=True)
                    except (FileNotFoundError, RuntimeError, OSError):
                        logger.debug("Skipping broken symlink: %s", entry)
                        continue
                    if resolved.is_dir():
                        copy_tree(entry, dst, next_ancestors)
                    elif resolved.is_file():
                        shutil.copy2(resolved, dst)
                    continue

                if entry.is_dir():
                    copy_tree(entry, dst, next_ancestors)
                elif entry.is_file():
                    shutil.copy2(entry, dst)
            except OSError as err:
                logger.debug("Failed to copy %s: %s", entry, err)

    copy_tree(source_root, target_dir, frozenset(), is_root=True)


def stage_sources(
    input_path: Path,
    host_temp_dir: Path,
) -> tuple[Path, Path, Path]:
    """
    Stage repository/documentation sources into host temporary directory.

    Returns:
        tuple of (source_root_staged, doc_dir_staged, relative_doc_subdir)
    """
    resolved_input = input_path.resolve()
    doc_dir = resolved_input if resolved_input.is_dir() else resolved_input.parent

    git_root = get_git_root(resolved_input)
    source_root = git_root if git_root else doc_dir

    try:
        relative_subdir = doc_dir.relative_to(source_root)
    except ValueError:
        relative_subdir = Path(".")

    host_source_dir = host_temp_dir / "source"

    logger.debug("Staging source_root '%s' to '%s'", source_root, host_source_dir)
    _stage_tree(source_root, host_source_dir)

    host_doc_dir = host_source_dir / relative_subdir
    if not host_doc_dir.exists():
        raise StagingError(f"Staged documentation directory does not exist: {host_doc_dir}")

    return host_source_dir, host_doc_dir, relative_subdir
