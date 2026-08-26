import unittest
from collections import Counter

from app.main import app, route_registry

EXPECTED_DOMAIN_COUNTS = {
    "identity": 6,
    "brokers": 19,
    "portfolio": 4,
    "strategies": 14,
    "backtests": 5,
    "execution": 18,
    "operations": 19,
    "prediction_markets": 27,
    "release_controls": 8,
}


def _inventory(routes: object) -> set[tuple[str, str]]:
    inventory: set[tuple[str, str]] = set()
    for route in routes:  # type: ignore[union-attr]
        if not getattr(route, "include_in_schema", False):
            continue
        for method in getattr(route, "methods", set()):
            inventory.add((method, route.path))
    return inventory


class RouteInventoryTests(unittest.TestCase):
    def test_domain_routes_are_registered_without_path_drift(self) -> None:
        declared = {(route.method, route.path) for route in route_registry.routes}
        registered = _inventory(app.routes)

        self.assertEqual(len(declared), 120)
        self.assertEqual(
            Counter(route.group for route in route_registry.routes),
            EXPECTED_DOMAIN_COUNTS,
        )
        self.assertTrue(declared <= registered)
        self.assertEqual(len(declared), len({*declared}))

    def test_public_health_routes_remain_outside_domain_registry(self) -> None:
        self.assertNotIn(
            ("GET", "/health"),
            {(route.method, route.path) for route in route_registry.routes},
        )
        self.assertIn(("GET", "/health"), _inventory(app.routes))
        self.assertIn(("GET", "/health/ready"), _inventory(app.routes))

    def test_representative_routes_keep_domain_boundaries(self) -> None:
        route_groups = {
            (route.method, route.path): route.group for route in route_registry.routes
        }
        account_path = "/accounts/{platform_account_id}"

        self.assertEqual(route_groups[("GET", "/me")], "identity")
        self.assertEqual(
            route_groups[("POST", f"{account_path}/connected-accounts/alpaca/connect")],
            "brokers",
        )
        self.assertEqual(
            route_groups[("GET", f"{account_path}/portfolio/current")],
            "portfolio",
        )
        self.assertEqual(
            route_groups[("POST", f"{account_path}/backtests")],
            "backtests",
        )
        self.assertEqual(
            route_groups[
                ("POST", f"{account_path}/paper-orders/{{paper_order_id}}/replace")
            ],
            "execution",
        )
        self.assertEqual(
            route_groups[("GET", f"{account_path}/prediction-markets/watchlist")],
            "prediction_markets",
        )
        self.assertEqual(
            route_groups[("POST", f"{account_path}/pilot-enrollment/activate")],
            "release_controls",
        )

    def test_account_routes_keep_explicit_authorization_dependencies(self) -> None:
        account_routes = [
            route
            for route in route_registry.routes
            if route.path.startswith(("/accounts/", "/platform-accounts/"))
        ]

        self.assertTrue(account_routes)
        self.assertTrue(
            all(route.options.get("dependencies") for route in account_routes)
        )
