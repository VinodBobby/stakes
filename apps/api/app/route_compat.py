import sys
from collections.abc import Callable


def resolve_service(
    name: str,
    fallback: Callable[..., object],
) -> Callable[..., object]:
    """Keep legacy app.main monkeypatch seams while routes use owned services."""
    main_module = sys.modules.get("app.main")
    candidate = getattr(main_module, name, None) if main_module else None
    return candidate if callable(candidate) else fallback
