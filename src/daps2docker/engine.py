"""Container engine abstraction supporting Podman and Docker."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from daps2docker.exceptions import EngineError

logger = logging.getLogger(__name__)


@dataclass
class ContainerSession:
    """Active container session."""

    engine: ContainerEngine
    container_id: str
    container_temp_dir: str
    host_temp_dir: Path


class ContainerEngine:
    """Manages container lifecycle using Podman or Docker."""

    def __init__(self, engine_name: str | None = None) -> None:
        self.name = self._resolve_engine(engine_name)
        self.cmd = self.name
        self._check_installed()

    @staticmethod
    def _is_executable(cmd: str) -> bool:
        return shutil.which(cmd) is not None

    @classmethod
    def detect_engine(cls) -> str:
        """Detect best available container engine (Podman or Docker)."""
        has_podman = cls._is_executable("podman")
        has_docker = cls._is_executable("docker")

        if not has_podman and not has_docker:
            raise EngineError(
                "Neither 'podman' nor 'docker' is installed.\n"
                "Please install Podman (recommended for rootless execution) or Docker."
            )

        # Prefer podman if available because it runs rootless without daemon
        if has_podman:
            return "podman"

        # Docker check
        if has_docker:
            # Check if docker daemon is accessible
            res = subprocess.run(
                ["docker", "info"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if res.returncode == 0:
                return "docker"
            # If docker is installed but daemon check failed
            logger.warning(
                "Docker is installed but the Docker daemon is not running or accessible without root."
            )
            return "docker"

        raise EngineError("No usable container engine found.")

    def _resolve_engine(self, requested: str | None) -> str:
        if requested:
            clean = requested.strip().lower()
            if clean not in ("podman", "docker"):
                raise EngineError(
                    f"Unsupported container engine '{requested}'. Use 'podman' or 'docker'."
                )
            return clean
        return self.detect_engine()

    def _check_installed(self) -> None:
        if not self._is_executable(self.cmd):
            raise EngineError(f"Container engine '{self.name}' is not installed or not in PATH.")
        if self.name == "podman":
            self._check_podman_version()
        elif self.name == "docker":
            self._ensure_docker_available()

    @staticmethod
    def _parse_version(value: str) -> tuple[int, ...]:
        numbers: list[int] = []
        for part in value.split("."):
            match = re.match(r"\d+", part)
            if not match:
                break
            numbers.append(int(match.group()))
        return tuple(numbers)

    def _check_podman_version(self, minimum: str = "1.1.0") -> None:
        res = self.run_raw(["--version"], capture_output=True)
        version = res.stdout.strip().split()[-1] if res.returncode == 0 and res.stdout else ""
        parsed = self._parse_version(version)
        if len(parsed) < 3 or parsed < self._parse_version(minimum):
            raise EngineError(
                f"Installed {self.name} version '{version or 'unknown'}' is not supported. "
                f"Please install version {minimum} or newer."
            )

    def _ensure_docker_available(self) -> None:
        if self.run_raw(["info"], capture_output=True).returncode == 0:
            return

        if os.geteuid() == 0:
            start_cmd = ["systemctl", "start", "docker.service"]
        elif self._is_executable("sudo"):
            start_cmd = ["sudo", "systemctl", "start", "docker.service"]
        else:
            raise EngineError(
                "Docker daemon is not running and cannot be started without sudo. "
                "Start it manually or use Podman."
            )

        logger.warning("Docker daemon is not running; attempting to start it.")
        started = subprocess.run(
            start_cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if started.returncode != 0 or self.run_raw(["info"], capture_output=True).returncode != 0:
            raise EngineError("Docker daemon is not running. Start it and try again.")

    def _container_user(self) -> str | None:
        """Return the user to run as inside the container.

        Rootless Podman maps the host user to root in the container, so passing
        an explicit user breaks writes to the bind mount. Docker needs the host
        UID/GID to avoid root-owned build output on the host.
        """
        if self.name == "docker":
            return f"{os.getuid()}:{os.getgid()}"
        return None

    @staticmethod
    def _selinux_enabled() -> bool:
        """Return whether SELinux is enforcing on the host."""
        try:
            return Path("/sys/fs/selinux/enforce").read_text().strip() != "0"
        except OSError:
            return False

    def _bind_mount_args(self, host_dir: Path, container_dir: str) -> list[str]:
        """Return engine arguments for the temporary staging bind mount.

        Podman does not relabel bind mounts by default. On SELinux systems that
        denies the container access to files in /tmp, so request a private
        relabel explicitly. Docker has no ``relabel`` option for ``--mount``;
        its equivalent is the ``:Z`` suffix on ``-v``.
        """
        plain_mount = f"type=bind,source={host_dir},target={container_dir}"
        if self.name == "podman":
            return ["--mount", f"{plain_mount},relabel=private"]
        if self._selinux_enabled():
            return ["-v", f"{host_dir}:{container_dir}:Z"]
        return ["--mount", plain_mount]

    def run_streaming(
        self,
        args: list[str],
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run an engine command and stream its output while collecting it."""
        cmd = [self.cmd] + args
        logger.debug("Executing engine command: %s", " ".join(cmd))
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=cwd,
            )
        except OSError as err:
            raise EngineError(f"Failed to execute '{self.cmd}': {err}") from err

        assert proc.stdout is not None
        lines: list[str] = []
        for line in proc.stdout:
            lines.append(line)
            print(line, end="", flush=True)
        returncode = proc.wait()
        return subprocess.CompletedProcess(cmd, returncode, "".join(lines), "")

    def run_raw(
        self,
        args: list[str],
        check: bool = False,
        capture_output: bool = True,
        text: bool = True,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run raw engine command."""
        cmd = [self.cmd] + args
        logger.debug("Executing engine command: %s", " ".join(cmd))
        try:
            return subprocess.run(
                cmd,
                check=check,
                capture_output=capture_output,
                text=text,
                cwd=cwd,
            )
        except subprocess.CalledProcessError as err:
            logger.debug("Engine command failed with code %d: %s", err.returncode, err.stderr)
            raise EngineError(
                f"Command '{self.cmd} {' '.join(args)}' failed: {err.stderr}"
            ) from err
        except OSError as err:
            raise EngineError(f"Failed to execute '{self.cmd}': {err}") from err

    def image_exists(self, image_name: str) -> bool:
        """Check if image exists locally."""
        res = self.run_raw(["image", "inspect", image_name], capture_output=True)
        return res.returncode == 0

    def pull_image(self, image_name: str, autoupdate: bool = True) -> None:
        """Pull container image if needed or requested."""
        exists = self.image_exists(image_name)

        if not autoupdate:
            if not exists:
                raise EngineError(
                    f"Container image '{image_name}' does not exist locally and autoupdate is disabled."
                )
            logger.info("Using local container image '%s'", image_name)
            return

        logger.info("Pulling container image '%s'...", image_name)
        res = self.run_raw(["pull", image_name], capture_output=False)
        if res.returncode != 0:
            if exists:
                logger.warning(
                    "Failed to pull latest '%s'. Falling back to existing local image.",
                    image_name,
                )
            else:
                raise EngineError(
                    f"Failed to pull container image '{image_name}'. Please verify internet connectivity and image name."
                )

    def start_container(self, image_name: str, host_dir: Path, container_dir: str) -> str:
        """Start detached container with bind mount."""
        run_args = ["run", "--detach"]
        user = self._container_user()
        if user:
            run_args.extend(["--user", user])
        run_args.extend(
            [
                *self._bind_mount_args(host_dir, container_dir),
                image_name,
                "tail",
                "-f",
                "/dev/null",
            ]
        )
        res = self.run_raw(run_args, capture_output=True)
        if res.returncode != 0:
            raise EngineError(f"Failed to start container: {res.stderr.strip()}")
        container_id = res.stdout.strip()
        logger.debug("Started container ID: %s", container_id)
        return container_id

    def exec_cmd(
        self,
        container_id: str,
        cmd: list[str],
        user: str | None = None,
        check: bool = False,
        stream: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        """Execute command inside container."""
        args = ["exec"]
        effective_user = user if user is not None else self._container_user()
        if effective_user:
            args.extend(["--user", effective_user])
        args.append(container_id)
        args.extend(cmd)

        if stream:
            res = self.run_streaming(args)
            if check and res.returncode != 0:
                raise EngineError(
                    f"Command '{self.cmd} {' '.join(args)}' failed with exit code {res.returncode}"
                )
            return res

        return self.run_raw(args, check=check, capture_output=True)

    def copy_to(self, container_id: str, src: Path, dst: str) -> None:
        """Copy file or directory into container."""
        res = self.run_raw(["cp", str(src), f"{container_id}:{dst}"], capture_output=True)
        if res.returncode != 0:
            raise EngineError(
                f"Failed to copy '{src}' into container at '{dst}': {res.stderr.strip()}"
            )

    def copy_from(self, container_id: str, src: str, dst: Path) -> None:
        """Copy file or directory from container."""
        res = self.run_raw(["cp", f"{container_id}:{src}", str(dst)], capture_output=True)
        if res.returncode != 0:
            raise EngineError(
                f"Failed to copy '{src}' from container to '{dst}': {res.stderr.strip()}"
            )

    def stop_container(self, container_id: str) -> None:
        """Stop container."""
        logger.debug("Stopping container %s...", container_id[:12])
        self.run_raw(["stop", container_id], capture_output=True)

    def remove_container(self, container_id: str) -> None:
        """Remove container."""
        logger.debug("Removing container %s...", container_id[:12])
        self.run_raw(["rm", "-f", container_id], capture_output=True)

    @contextmanager
    def session(
        self,
        image_name: str,
        host_staging_dir: Path,
        container_temp_dir: str | None = None,
        autoupdate: bool = True,
    ):
        """Context manager guaranteeing container cleanup."""
        self.pull_image(image_name, autoupdate=autoupdate)

        if not container_temp_dir:
            container_temp_dir = f"/daps_temp-{uuid.uuid4().hex[:10]}"

        container_id = self.start_container(image_name, host_staging_dir, container_temp_dir)
        session = ContainerSession(
            engine=self,
            container_id=container_id,
            container_temp_dir=container_temp_dir,
            host_temp_dir=host_staging_dir,
        )
        try:
            yield session
        finally:
            self.stop_container(container_id)
            self.remove_container(container_id)
