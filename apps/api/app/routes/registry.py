"""Collect route declarations and register them on domain routers."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter


@dataclass(frozen=True)
class RouteSpec:
    method: str
    path: str
    endpoint: Callable[..., Any]
    options: dict[str, Any]
    group: str


class RouteRegistry:
    """Keep route declarations separate from application setup."""

    def __init__(self) -> None:
        self.routes: list[RouteSpec] = []

    def _register(
        self,
        method: str,
        path: str,
        **options: Any,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(endpoint: Callable[..., Any]) -> Callable[..., Any]:
            self.routes.append(
                RouteSpec(
                    method=method,
                    path=path,
                    endpoint=endpoint,
                    options=options,
                    group=route_group(path, endpoint.__name__),
                )
            )
            return endpoint

        return decorator

    def get(self, path: str, **options: Any) -> Callable[..., Any]:
        return self._register("GET", path, **options)

    def post(self, path: str, **options: Any) -> Callable[..., Any]:
        return self._register("POST", path, **options)

    def patch(self, path: str, **options: Any) -> Callable[..., Any]:
        return self._register("PATCH", path, **options)

    def delete(self, path: str, **options: Any) -> Callable[..., Any]:
        return self._register("DELETE", path, **options)


def route_group(path: str, endpoint_name: str) -> str:
    """Map the stable API surface to one domain router."""
    if path.startswith("/me") or path.startswith("/platform-accounts"):
        return "identity"
    if "prediction-market" in path:
        return "prediction_markets"
    if "/release-gates" in path or "/pilot-enrollment" in path:
        return "release_controls"
    if (
        endpoint_name
        in {
            "connected_account_positions",
            "current_portfolio",
            "portfolio_snapshots",
            "sync_connected_account",
        }
        or "/portfolio" in path
    ):
        return "portfolio"
    if (
        "/connected-accounts" in path
        or "/broker-credentials" in path
        or "/broker-fallback-policy" in path
        or "/broker-credential-resolution" in path
        or path == "/broker-integrations"
    ):
        return "brokers"
    if "/backtests" in path:
        return "backtests"
    if (
        "/strateg" in path
        or "/market-data" in path
        or endpoint_name == "validate_assets"
    ):
        return "strategies"
    if (
        "/trade-calls" in path
        or "/paper-order" in path
        or "/paper-orders" in path
        or "/execution-controls" in path
    ):
        return "execution"
    return "operations"


def include_route_group(
    registry: RouteRegistry,
    router: APIRouter,
    group: str,
) -> None:
    """Register one domain's routes without changing their public metadata."""
    for route in registry.routes:
        if route.group != group:
            continue
        router.add_api_route(
            route.path,
            route.endpoint,
            methods=[route.method],
            **route.options,
        )
