from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

DEFAULT_LEAN_ENGINE_IMAGE = "quantconnect/lean:17748"
DEFAULT_LEAN_ENGINE_VERSION = "17748"
DEFAULT_LEAN_WORKSPACE_ROOT = "/var/lib/stakes/lean"


class LeanSettings(Protocol):
    lean_engine_image: str
    lean_engine_version: str
    lean_workspace_root: str


@dataclass(frozen=True, slots=True)
class LeanRuntime:
    engine_image: str
    engine_version: str
    workspace_root: Path

    @property
    def projects_dir(self) -> Path:
        return self.workspace_root / "projects"

    @property
    def data_dir(self) -> Path:
        return self.workspace_root / "data"

    @property
    def results_dir(self) -> Path:
        return self.workspace_root / "results"

    def metadata(self) -> dict[str, str]:
        return {
            "lean_engine_image": self.engine_image,
            "lean_engine_version": self.engine_version,
            "lean_workspace_root": str(self.workspace_root),
        }


def lean_runtime_from_settings(settings: LeanSettings) -> LeanRuntime:
    return LeanRuntime(
        engine_image=settings.lean_engine_image,
        engine_version=settings.lean_engine_version,
        workspace_root=Path(settings.lean_workspace_root),
    )
