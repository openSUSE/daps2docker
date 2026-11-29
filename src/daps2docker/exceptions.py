"""Custom exception hierarchy for daps2docker."""


class Daps2DockerError(Exception):
    """Base exception for all daps2docker errors."""

    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code


class ConfigError(Daps2DockerError):
    """Raised when configuration file parsing or validation fails."""


class EngineError(Daps2DockerError):
    """Raised when container engine detection, startup, or execution fails."""


class StagingError(Daps2DockerError):
    """Raised when source files cannot be discovered or staged."""


class ValidationError(Daps2DockerError):
    """Raised when DAPS document validation fails."""


class BuildError(Daps2DockerError):
    """Raised when building a document format fails."""
