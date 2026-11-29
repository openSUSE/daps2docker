"""Tests for container engine abstraction."""

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from daps2docker.engine import ContainerEngine
from daps2docker.exceptions import EngineError


def test_resolve_unsupported_engine() -> None:
    with pytest.raises(EngineError, match="Unsupported container engine"):
        ContainerEngine("virtualbox")


def test_detect_engine_prefers_podman(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ContainerEngine, "_is_executable", lambda cmd: cmd in ("podman", "docker"))
    engine_name = ContainerEngine.detect_engine()
    assert engine_name == "podman"


def test_detect_engine_docker_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ContainerEngine, "_is_executable", lambda cmd: cmd == "docker")
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        engine_name = ContainerEngine.detect_engine()
        assert engine_name == "docker"


def test_detect_engine_none_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ContainerEngine, "_is_executable", lambda cmd: False)
    with pytest.raises(EngineError, match="Neither 'podman' nor 'docker' is installed"):
        ContainerEngine.detect_engine()


def test_start_container_executes_run() -> None:
    with patch.object(ContainerEngine, "_check_installed"):
        engine = ContainerEngine("podman")
        with patch.object(engine, "run_raw") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="cid123456\n")
            cid = engine.start_container("test-image", Path("/host/tmp"), "/container/tmp")
            assert cid == "cid123456"
            mock_run.assert_called_once()
            args = mock_run.call_args[0][0]
            assert "run" in args
            assert "--detach" in args
            assert "type=bind,source=/host/tmp,target=/container/tmp,relabel=private" in args


def test_session_lifecycle_guarantees_cleanup() -> None:
    with patch.object(ContainerEngine, "_check_installed"):
        engine = ContainerEngine("podman")
        with (
            patch.object(engine, "pull_image"),
            patch.object(engine, "start_container", return_value="cid999"),
            patch.object(engine, "stop_container") as mock_stop,
            patch.object(engine, "remove_container") as mock_rm,
            pytest.raises(RuntimeError, match="Simulated failure inside container"),
            engine.session("my-image", Path("/tmp/host")),
        ):
            raise RuntimeError("Simulated failure inside container")

        mock_stop.assert_called_once_with("cid999")
        mock_rm.assert_called_once_with("cid999")


def test_docker_container_runs_as_current_user() -> None:
    with patch.object(ContainerEngine, "_check_installed"):
        engine = ContainerEngine("docker")

    with patch.object(engine, "run_raw") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="cid123\n")
        engine.start_container("test-image", Path("/host/tmp"), "/container/tmp")

    args = mock_run.call_args[0][0]
    assert "--user" in args
    assert f"{os.getuid()}:{os.getgid()}" in args


def test_podman_container_does_not_force_user() -> None:
    with patch.object(ContainerEngine, "_check_installed"):
        engine = ContainerEngine("podman")

    with patch.object(engine, "run_raw") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="cid123\n")
        engine.start_container("test-image", Path("/host/tmp"), "/container/tmp")

    args = mock_run.call_args[0][0]
    assert "--user" not in args
    assert "type=bind,source=/host/tmp,target=/container/tmp,relabel=private" in args


def test_docker_selinux_uses_private_volume_label() -> None:
    with patch.object(ContainerEngine, "_check_installed"):
        engine = ContainerEngine("docker")

    with (
        patch.object(engine, "run_raw") as mock_run,
        patch.object(engine, "_selinux_enabled", return_value=True),
    ):
        mock_run.return_value = MagicMock(returncode=0, stdout="cid123\n")
        engine.start_container("test-image", Path("/host/tmp"), "/container/tmp")

    args = mock_run.call_args[0][0]
    assert "-v" in args
    assert "/host/tmp:/container/tmp:Z" in args


def test_podman_version_check_rejects_old_version() -> None:
    with patch.object(ContainerEngine, "_check_installed"):
        engine = ContainerEngine("podman")

    with patch.object(engine, "run_raw") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="podman version 1.0.0\n")
        with pytest.raises(EngineError, match="not supported"):
            engine._check_podman_version()


def test_docker_daemon_can_be_started() -> None:
    with patch.object(ContainerEngine, "_check_installed"):
        engine = ContainerEngine("docker")

    with (
        patch.object(engine, "run_raw") as mock_run,
        patch.object(engine, "_is_executable", return_value=True),
        patch("daps2docker.engine.subprocess.run") as mock_subprocess,
    ):
        mock_run.side_effect = [
            MagicMock(returncode=1),
            MagicMock(returncode=0),
        ]
        mock_subprocess.return_value = MagicMock(returncode=0)

        engine._ensure_docker_available()

    assert mock_subprocess.called
