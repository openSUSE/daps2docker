"""Tests for DocumentBuilder and DAPS parameter builders."""

import json
from pathlib import Path
from unittest.mock import MagicMock

from daps2docker.builder import (
    DocumentBuilder,
    build_daps_parameters,
    build_xslt_parameters,
)
from daps2docker.config import Config
from daps2docker.engine import ContainerEngine, ContainerSession


def test_build_xslt_parameters(tmp_path: Path) -> None:
    param_file = tmp_path / "xslt.param"
    param_file.write_text(
        "# Comment line\ndraft.mode=yes\ngenerate.toc=book toc\ninvalid_line\n",
        encoding="utf-8",
    )
    params = build_xslt_parameters(param_file)
    assert params == [
        "--stringparam=draft.mode=yes",
        "--stringparam=generate.toc=book toc",
    ]


def test_build_daps_parameters(tmp_path: Path) -> None:
    param_file = tmp_path / "daps.param"
    param_file.write_text(
        "# Daps params\n--draft\n--remarks\n--unsupported-option\n",
        encoding="utf-8",
    )
    valid_formats = {"html": "--draft --meta --remarks"}
    params = build_daps_parameters(param_file, "html", valid_formats)
    assert "--draft" in params
    assert "--remarks" in params
    assert "--unsupported-option" not in params


def test_discover_input_files_directory(tmp_path: Path) -> None:
    config = Config()
    engine = MagicMock(spec=ContainerEngine)
    session = MagicMock(spec=ContainerSession)
    session.container_id = "cid123"
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/container/tmp"

    doc_dir = tmp_path / "source" / "doc"
    doc_dir.mkdir(parents=True)
    (doc_dir / "DC-book").write_text("dc", encoding="utf-8")
    (doc_dir / "DC-article").write_text("dc", encoding="utf-8")
    (doc_dir / "other.txt").write_text("txt", encoding="utf-8")

    builder = DocumentBuilder(
        config=config,
        engine=engine,
        session=session,
        relative_subdir=Path("doc"),
        output_dir=tmp_path / "output",
    )

    files = builder.discover_input_files(doc_dir)
    assert files == ["DC-article", "DC-book"]


def test_discover_input_files_single_dc(tmp_path: Path) -> None:
    config = Config()
    engine = MagicMock(spec=ContainerEngine)
    session = MagicMock(spec=ContainerSession)
    session.container_id = "cid123"
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/container/tmp"

    dc_file = tmp_path / "DC-single"
    dc_file.write_text("dc", encoding="utf-8")

    builder = DocumentBuilder(
        config=config,
        engine=engine,
        session=session,
        relative_subdir=Path("."),
        output_dir=tmp_path / "output",
    )

    files = builder.discover_input_files(dc_file)
    assert files == ["DC-single"]


def test_dc_file_uses_d_flag(tmp_path: Path) -> None:
    session = MagicMock(spec=ContainerSession)
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/container/tmp"
    builder = DocumentBuilder(
        config=Config(),
        engine=MagicMock(spec=ContainerEngine),
        session=session,
        relative_subdir=Path("."),
        output_dir=tmp_path / "output",
    )
    assert builder._get_dc_flag("DC-test") == "-d"


def test_xml_subdir_uses_m_flag(tmp_path: Path) -> None:
    session = MagicMock(spec=ContainerSession)
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/container/tmp"
    builder = DocumentBuilder(
        config=Config(),
        engine=MagicMock(spec=ContainerEngine),
        session=session,
        relative_subdir=Path("en/xml"),
        output_dir=tmp_path / "output",
    )
    assert builder._get_dc_flag("printing.xml") == "-m"


def test_validation_fallback(tmp_path: Path) -> None:
    config = Config()
    engine = MagicMock(spec=ContainerEngine)
    session = MagicMock(spec=ContainerSession)
    session.container_id = "cid123"
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/container/tmp"

    builder = DocumentBuilder(
        config=config,
        engine=engine,
        session=session,
        relative_subdir=Path("."),
        output_dir=tmp_path / "output",
    )

    # First call (GeekoDoc) fails, second call (DocBook 5.2) succeeds
    fail_res = MagicMock(returncode=1, stdout="GeekoDoc validation error", stderr="")
    success_res = MagicMock(returncode=0, stdout="Validation OK", stderr="")
    engine.exec_cmd.side_effect = [fail_res, success_res]

    builder.validate_document("DC-test")
    assert engine.exec_cmd.call_count == 2
    assert (
        builder.filelist_json.get(next(iter(builder.filelist_json.keys())))["status"] == "succeeded"
    )


def test_collect_outputs(tmp_path: Path) -> None:
    config = Config(createjsonfilelist=True)
    engine = MagicMock(spec=ContainerEngine)
    session = MagicMock(spec=ContainerSession)
    session.container_id = "cid123"
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/container/tmp"

    staged_build = tmp_path / "source" / "doc" / "build"
    staged_build.mkdir(parents=True)
    (staged_build / "book.html").write_text("<h1>Book</h1>", encoding="utf-8")

    output_dir = tmp_path / "output"

    builder = DocumentBuilder(
        config=config,
        engine=engine,
        session=session,
        relative_subdir=Path("doc"),
        output_dir=output_dir,
    )
    builder.filelist.append(str(output_dir / "book.html"))
    builder._record_json_entry("DC-book", "html", "succeeded", str(output_dir / "book.html"))

    builder.collect_outputs()

    assert (output_dir / "book.html").is_file()
    assert (output_dir / "filelist").is_file()
    assert (output_dir / "filelist.json").is_file()

    json_content = json.loads((output_dir / "filelist.json").read_text(encoding="utf-8"))
    key = next(iter(json_content.keys()))
    assert json_content[key]["document"] == "DC-book"
    assert json_content[key]["format"] == "html"
    assert json_content[key]["status"] == "succeeded"


def test_collect_outputs_ignores_dangling_symlinks(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    staged_build = tmp_path / "source" / "build"
    image_dir = staged_build / ".images" / "color"
    image_dir.mkdir(parents=True)
    (image_dir / "real.png").write_text("png", encoding="utf-8")
    (image_dir / "missing.png").symlink_to(image_dir / "does-not-exist.png")

    session = MagicMock(spec=ContainerSession)
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/container/tmp"
    builder = DocumentBuilder(
        config=Config(),
        engine=MagicMock(spec=ContainerEngine),
        session=session,
        relative_subdir=Path("."),
        output_dir=output_dir,
    )

    builder.collect_outputs()

    assert (output_dir / ".images" / "color" / "real.png").is_file()
    assert not (output_dir / ".images" / "color" / "missing.png").exists()


def test_result_relative_path_ignores_log_and_debug_noise(tmp_path: Path) -> None:
    session = MagicMock(spec=ContainerSession)
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/daps_temp-x"
    builder = DocumentBuilder(
        config=Config(),
        engine=MagicMock(spec=ContainerEngine),
        session=session,
        relative_subdir=Path("."),
        output_dir=tmp_path / "output",
    )

    staged_html = tmp_path / "source" / "build" / "html" / "book"
    staged_html.mkdir(parents=True)
    (staged_html / "index.html").write_text("<html/>", encoding="utf-8")

    stdout = """[DEBUG] mkdir -p /daps_temp-x/source/build/.profiled/noprofile
HTML book built with REMARKS=0, DRAFT=no and META=0:
/daps_temp-x/source/build/html/book/
Find the log file at
/daps_temp-x/source/build/log/make_html.log
"""

    assert builder._result_relative_path(stdout) == "html/book/"


def test_xml_source_uses_staged_path_without_duplication(tmp_path: Path) -> None:
    config = Config()
    config.valid_formats["html"] = "--custom-flag"

    engine = MagicMock(spec=ContainerEngine)
    engine.exec_cmd.return_value = MagicMock(
        returncode=0,
        stdout="/daps_temp-x/source/en/xml/build/html/main.html\n",
        stderr="",
    )

    session = MagicMock(spec=ContainerSession)
    session.container_id = "cid123"
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/daps_temp-x"

    target = tmp_path / "repo" / "en" / "xml" / "main.xml"
    target.parent.mkdir(parents=True)
    target.write_text("<book/>", encoding="utf-8")

    staged = tmp_path / "source" / "en" / "xml" / "main.xml"
    staged.parent.mkdir(parents=True)
    staged.write_text("<book/>", encoding="utf-8")

    builder = DocumentBuilder(
        config=config,
        engine=engine,
        session=session,
        relative_subdir=Path("en/xml"),
        output_dir=tmp_path / "output",
    )

    assert builder.discover_input_files(target) == ["main.xml"]

    builder.build_format("main.xml", "html")

    args = engine.exec_cmd.call_args.args[1]
    assert "-m" in args
    assert "-d" not in args
    assert "/daps_temp-x/source/en/xml/main.xml" in args
    assert "/daps_temp-x/source/en/xml/xml/main.xml" not in args
    assert "--custom-flag" not in args
    assert engine.exec_cmd.call_args.kwargs["stream"] is True


def test_extract_metadata_preserves_source_basename(tmp_path: Path) -> None:
    engine = MagicMock(spec=ContainerEngine)
    engine.exec_cmd.return_value = MagicMock(returncode=0, stdout="", stderr="")

    session = MagicMock(spec=ContainerSession)
    session.container_id = "cid123"
    session.host_temp_dir = tmp_path
    session.container_temp_dir = "/daps_temp-x"

    builder = DocumentBuilder(
        config=Config(),
        engine=engine,
        session=session,
        relative_subdir=Path("en/xml"),
        output_dir=tmp_path / "output",
    )

    builder.extract_metadata("xml/main.xml")

    container_path, output_path = engine.copy_from.call_args.args[1:]
    assert container_path == "/daps_temp-x/main.xml.meta"
    assert output_path == tmp_path / "output" / "main.xml.meta"
