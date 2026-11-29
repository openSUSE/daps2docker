"""Tests for documentation source tree staging."""

from pathlib import Path

from daps2docker.staging import (
    _stage_tree,
    get_git_root,
    stage_sources,
)


def test_get_git_root_in_repo() -> None:
    current_file = Path(__file__).resolve()
    git_root = get_git_root(current_file)
    assert git_root is not None
    assert (git_root / ".git").exists() or (git_root / "pyproject.toml").exists()


def test_get_git_root_outside_repo(tmp_path: Path) -> None:
    non_git_dir = tmp_path / "plain_dir"
    non_git_dir.mkdir()
    assert get_git_root(non_git_dir) is None


def test_stage_tree_exclusions_and_symlinks(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()

    # Normal files and dirs
    (source / "doc").mkdir()
    (source / "doc" / "DC-example").write_text("dummy dc content", encoding="utf-8")
    (source / "doc" / "main.xml").write_text("<book/>", encoding="utf-8")

    # Excluded directories
    (source / "build").mkdir()
    (source / "build" / "temp.o").write_text("junk", encoding="utf-8")
    (source / ".git").mkdir()
    (source / ".git" / "HEAD").write_text("ref", encoding="utf-8")
    (source / ".venv").mkdir()
    (source / ".venv" / "pyvenv.cfg").write_text("home", encoding="utf-8")
    (source / ".agents").mkdir()
    (source / ".agents" / "agent.json").write_text("{}", encoding="utf-8")
    (source / "templates").mkdir()
    (source / "templates" / "template.xml").write_text("tpl", encoding="utf-8")

    # Valid symlink
    target_real = source / "real.txt"
    target_real.write_text("real target", encoding="utf-8")
    symlink_file = source / "doc" / "link_real.txt"
    symlink_file.symlink_to(target_real)

    # Broken symlink
    broken_symlink = source / "doc" / "broken_link.txt"
    broken_symlink.symlink_to(source / "nonexistent.txt")

    staged = tmp_path / "staged"
    _stage_tree(source, staged)

    # Check included files
    assert (staged / "doc" / "DC-example").is_file()
    assert (staged / "doc" / "main.xml").is_file()
    assert (staged / "doc" / "link_real.txt").is_file()
    assert (staged / "doc" / "link_real.txt").read_text() == "real target"

    # Check excluded files
    assert not (staged / "build").exists()
    assert not (staged / ".git").exists()
    assert not (staged / ".venv").exists()
    assert not (staged / ".agents").exists()
    assert not (staged / "templates").exists()
    assert not (staged / "doc" / "broken_link.txt").exists()


def test_stage_tree_keeps_nested_templates(tmp_path: Path) -> None:
    source = tmp_path / "source"
    nested = source / "doc" / "templates"
    nested.mkdir(parents=True)
    (nested / "page.xml").write_text("<page/>", encoding="utf-8")
    (source / "templates").mkdir()
    (source / "templates" / "tool.xml").write_text("<tool/>", encoding="utf-8")

    staged = tmp_path / "staged"
    _stage_tree(source, staged)

    assert (staged / "doc" / "templates" / "page.xml").is_file()
    assert not (staged / "templates").exists()


def test_stage_sources(tmp_path: Path) -> None:
    doc_dir = tmp_path / "docs" / "en"
    doc_dir.mkdir(parents=True)
    dc_file = doc_dir / "DC-test"
    dc_file.write_text("DC content", encoding="utf-8")

    temp_host = tmp_path / "temp_host"
    temp_host.mkdir()

    source_root, host_doc_dir, _rel_subdir = stage_sources(dc_file, temp_host)

    assert source_root.exists()
    assert host_doc_dir.exists()
    assert (host_doc_dir / "DC-test").is_file()


def test_stage_tree_follows_symlinked_directories(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    real_dir = source / "shared"
    real_dir.mkdir()
    (real_dir / "shared.txt").write_text("shared", encoding="utf-8")

    doc_dir = source / "doc"
    doc_dir.mkdir()
    (doc_dir / "linked").symlink_to(real_dir, target_is_directory=True)

    staged = tmp_path / "staged"
    _stage_tree(source, staged)

    assert (staged / "shared" / "shared.txt").is_file()
    assert (staged / "doc" / "linked" / "shared.txt").is_file()
