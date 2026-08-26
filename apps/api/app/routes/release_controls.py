"""Release-gate and pilot-enrollment routes."""

from fastapi import APIRouter

from app.routes.registry import RouteRegistry, include_route_group

router = APIRouter()


def register_routes(registry: RouteRegistry) -> None:
    include_route_group(registry, router, "release_controls")
