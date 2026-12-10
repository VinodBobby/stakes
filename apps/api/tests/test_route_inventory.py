import os
import subprocess
import sys
import unittest
from pathlib import Path

from app.main import app
from fastapi.routing import APIRoute

EXPECTED_ROUTES = frozenset(
    {
        ("GET", "/health"),
        ("GET", "/health/ready"),
        ("POST", "/notifications/webhooks/ses"),
        ("POST", "/subscriptions/subscribe"),
        ("POST", "/subscriptions/confirm"),
        ("GET", "/subscriptions/unsubscribe/preview"),
        ("POST", "/subscriptions/unsubscribe"),
        ("POST", "/subscriptions/resubscribe"),
        ("GET", "/subscriptions/preferences"),
        ("POST", "/subscriptions/preferences"),
        ("POST", "/subscriptions/unsubscribe/reason"),
        ("GET", "/me/subscriptions"),
        ("PUT", "/me/subscriptions"),
        ("GET", "/accounts/{platform_account_id}/lists"),
        ("POST", "/accounts/{platform_account_id}/lists"),
        ("GET", "/accounts/{platform_account_id}/lists/{list_id}"),
        ("PATCH", "/accounts/{platform_account_id}/lists/{list_id}"),
        ("PUT", "/accounts/{platform_account_id}/lists/{list_id}/subscriptions"),
        ("DELETE", "/accounts/{platform_account_id}/lists/{list_id}/subscriptions"),
        ("GET", "/accounts/{platform_account_id}/contacts"),
        ("GET", "/accounts/{platform_account_id}/contacts/{contact_id}"),
        ("DELETE", "/accounts/{platform_account_id}/contacts/{contact_id}"),
        ("GET", "/accounts/{platform_account_id}/contacts/{contact_id}/export"),
        ("POST", "/accounts/{platform_account_id}/lists/{list_id}/imports"),
        (
            "GET",
            "/accounts/{platform_account_id}/lists/{list_id}/imports/{import_id}",
        ),
        (
            "GET",
            "/accounts/{platform_account_id}/lists/{list_id}/imports/{import_id}/rows",
        ),
        ("GET", "/me"),
        ("GET", "/me/profile"),
        ("GET", "/me/accounts"),
        ("POST", "/me/active-account"),
        ("GET", "/platform-accounts/{platform_account_id}"),
        ("GET", "/platform-accounts/{platform_account_id}/users"),
        ("GET", "/accounts/{platform_account_id}/connected-accounts"),
        ("GET", "/broker-integrations"),
        ("GET", "/prediction-market-integrations"),
        ("GET", "/accounts/{platform_account_id}/prediction-markets/search"),
        (
            "GET",
            "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/sync",
        ),
        (
            "GET",
            "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/orderbook",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/orderbook/sync",
        ),
        (
            "GET",
            "/accounts/{platform_account_id}/prediction-markets/credential-readiness",
        ),
        ("GET", "/accounts/{platform_account_id}/prediction-markets/compliance-gate"),
        ("GET", "/accounts/{platform_account_id}/prediction-markets/redemption-gate"),
        ("POST", "/accounts/{platform_account_id}/prediction-markets/resolutions/sync"),
        ("GET", "/accounts/{platform_account_id}/prediction-markets/risk-policy"),
        ("POST", "/accounts/{platform_account_id}/prediction-markets/risk-checks"),
        ("GET", "/accounts/{platform_account_id}/prediction-markets/strategy-ideas"),
        (
            "GET",
            "/accounts/{platform_account_id}/prediction-markets/operations-readiness",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/prediction-markets/real-order-previews",
        ),
        ("POST", "/accounts/{platform_account_id}/prediction-markets/real-orders"),
        (
            "POST",
            "/accounts/{platform_account_id}/prediction-markets/real-orders/{order_id}/cancel",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/prediction-markets/real-orders/reconcile",
        ),
        ("GET", "/accounts/{platform_account_id}/prediction-markets/real-orders"),
        ("GET", "/accounts/{platform_account_id}/prediction-markets/positions"),
        ("POST", "/accounts/{platform_account_id}/prediction-markets/positions/sync"),
        (
            "GET",
            "/accounts/{platform_account_id}/prediction-markets/simulated-order-previews",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/prediction-markets/simulated-order-previews",
        ),
        ("GET", "/accounts/{platform_account_id}/prediction-markets/watchlist"),
        ("POST", "/accounts/{platform_account_id}/prediction-markets/watchlist"),
        (
            "PATCH",
            "/accounts/{platform_account_id}/prediction-markets/watchlist/{market_id}",
        ),
        (
            "DELETE",
            "/accounts/{platform_account_id}/prediction-markets/watchlist/{market_id}",
        ),
        ("POST", "/accounts/{platform_account_id}/connected-accounts/alpaca/validate"),
        (
            "POST",
            "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/validate",
        ),
        ("POST", "/accounts/{platform_account_id}/connected-accounts/alpaca/connect"),
        ("POST", "/accounts/{platform_account_id}/connected-accounts/schwab/connect"),
        (
            "POST",
            "/accounts/{platform_account_id}/connected-accounts/schwab/connect-batch",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/start",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/discover",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect-discovered",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/connected-accounts/robinhood/discover",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/connected-accounts/robinhood/connect",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/connected-accounts/robinhood/connect-batch",
        ),
        ("GET", "/accounts/{platform_account_id}/broker-credentials"),
        (
            "PATCH",
            "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}",
        ),
        (
            "DELETE",
            "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/sync",
        ),
        ("GET", "/accounts/{platform_account_id}/broker-fallback-policy"),
        ("PATCH", "/accounts/{platform_account_id}/broker-fallback-policy"),
        ("POST", "/accounts/{platform_account_id}/broker-credential-resolution"),
        (
            "GET",
            "/accounts/{platform_account_id}/connected-accounts/{connected_financial_account_id}/positions",
        ),
        ("GET", "/accounts/{platform_account_id}/portfolio/current"),
        ("GET", "/accounts/{platform_account_id}/portfolio/snapshots"),
        ("GET", "/accounts/{platform_account_id}/portfolio/snapshot-history"),
        ("GET", "/accounts/{platform_account_id}/portfolio/snapshot-history/at"),
        (
            "POST",
            "/accounts/{platform_account_id}/portfolio/snapshot-history/rebuild",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/portfolio/snapshot-history/maintenance",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/connected-accounts/{connected_financial_account_id}/sync",
        ),
        ("GET", "/accounts/{platform_account_id}/strategies"),
        ("POST", "/accounts/{platform_account_id}/strategies"),
        ("GET", "/accounts/{platform_account_id}/strategies/{strategy_id}/policy"),
        ("PATCH", "/accounts/{platform_account_id}/strategies/{strategy_id}/policy"),
        ("PATCH", "/accounts/{platform_account_id}/strategies/{strategy_id}/draft"),
        ("PATCH", "/accounts/{platform_account_id}/strategies/{strategy_id}/lifecycle"),
        (
            "GET",
            "/accounts/{platform_account_id}/strategies/{strategy_id}/policy/history",
        ),
        ("POST", "/accounts/{platform_account_id}/alpaca/assets/validate"),
        ("POST", "/accounts/{platform_account_id}/backtests"),
        ("GET", "/accounts/{platform_account_id}/backtests"),
        ("POST", "/accounts/{platform_account_id}/trade-calls"),
        ("GET", "/accounts/{platform_account_id}/trade-calls"),
        ("GET", "/accounts/{platform_account_id}/trade-calls/{run_id}"),
        ("POST", "/accounts/{platform_account_id}/trade-calls/{run_id}/paper-preview"),
        ("POST", "/accounts/{platform_account_id}/scans"),
        ("GET", "/accounts/{platform_account_id}/scans"),
        ("GET", "/accounts/{platform_account_id}/scans/{scan_run_id}"),
        ("GET", "/accounts/{platform_account_id}/trade-plans"),
        ("GET", "/accounts/{platform_account_id}/trade-plans/{plan_id}"),
        ("GET", "/accounts/{platform_account_id}/trade-plans/{plan_id}/events"),
        ("POST", "/accounts/{platform_account_id}/plan-outcomes/runs"),
        ("GET", "/accounts/{platform_account_id}/setup-calibration"),
        ("GET", "/accounts/{platform_account_id}/jobs"),
        ("GET", "/accounts/{platform_account_id}/jobs/{job_id}"),
        ("GET", "/accounts/{platform_account_id}/automation-cycles"),
        ("GET", "/accounts/{platform_account_id}/alerts"),
        ("GET", "/accounts/{platform_account_id}/deployments"),
        ("POST", "/accounts/{platform_account_id}/deployments"),
        ("GET", "/accounts/{platform_account_id}/risk-policy"),
        ("GET", "/accounts/{platform_account_id}/risk-checks"),
        ("GET", "/accounts/{platform_account_id}/risk-overrides"),
        ("POST", "/accounts/{platform_account_id}/risk-overrides"),
        ("GET", "/accounts/{platform_account_id}/provider-requests"),
        ("GET", "/accounts/{platform_account_id}/settings"),
        ("PATCH", "/accounts/{platform_account_id}/settings"),
        ("GET", "/accounts/{platform_account_id}/supported-strategy-symbols"),
        ("PATCH", "/accounts/{platform_account_id}/supported-strategy-symbols"),
        ("GET", "/accounts/{platform_account_id}/retention-policy"),
        ("PATCH", "/accounts/{platform_account_id}/retention-policy"),
        ("GET", "/accounts/{platform_account_id}/release-gates"),
        ("POST", "/accounts/{platform_account_id}/release-gates/sign-off"),
        ("GET", "/accounts/{platform_account_id}/pilot-enrollment"),
        ("GET", "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}"),
        ("POST", "/accounts/{platform_account_id}/pilot-enrollment/activate"),
        (
            "POST",
            "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/deactivate",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/expire",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/renew",
        ),
        ("GET", "/accounts/{platform_account_id}/backtests/{backtest_id}"),
        ("GET", "/accounts/{platform_account_id}/backtests/{backtest_id}/trades"),
        ("GET", "/accounts/{platform_account_id}/backtests/{backtest_id}/equity-curve"),
        ("GET", "/accounts/{platform_account_id}/market-data/price-history"),
        ("GET", "/accounts/{platform_account_id}/strategy-comparisons"),
        (
            "GET",
            "/accounts/{platform_account_id}/strategies/{strategy_id}/confidence-history",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/strategies/{strategy_id}/versions/{strategy_version_id}/evaluation",
        ),
        ("GET", "/accounts/{platform_account_id}/evaluations/{evaluation_id}"),
        (
            "GET",
            "/accounts/{platform_account_id}/strategies/{strategy_id}/decision/current",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/strategies/{strategy_id}/order-preview",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/strategies/{strategy_id}/paper-orders",
        ),
        ("GET", "/accounts/{platform_account_id}/paper-orders"),
        ("GET", "/accounts/{platform_account_id}/paper-orders/{paper_order_id}"),
        (
            "POST",
            "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/reconcile",
        ),
        ("GET", "/accounts/{platform_account_id}/paper-order-recoveries"),
        ("GET", "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}"),
        (
            "POST",
            "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/retry",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/confirm",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/cancel",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/resolve",
        ),
        ("GET", "/accounts/{platform_account_id}/execution-controls"),
        ("POST", "/accounts/{platform_account_id}/execution-controls/manual-orders"),
        (
            "POST",
            "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/cancel",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/replace",
        ),
        ("PATCH", "/accounts/{platform_account_id}/execution-controls/emergency-stop"),
        ("GET", "/accounts/{platform_account_id}/performance/attribution"),
        ("GET", "/accounts/{platform_account_id}/audit-events"),
        ("POST", "/accounts/{platform_account_id}/notifications/send"),
        ("POST", "/accounts/{platform_account_id}/notifications/preview"),
        ("GET", "/accounts/{platform_account_id}/notifications/broadcasts"),
        (
            "GET",
            "/accounts/{platform_account_id}/notifications/broadcasts/{broadcast_id}",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/notifications/broadcasts/{broadcast_id}/cancel",
        ),
        ("POST", "/accounts/{platform_account_id}/service-principals"),
        ("GET", "/accounts/{platform_account_id}/service-principals"),
        (
            "POST",
            "/accounts/{platform_account_id}/service-principals/{service_principal_id}/rotate",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/service-principals/{service_principal_id}/pause",
        ),
        (
            "POST",
            "/accounts/{platform_account_id}/service-principals/{service_principal_id}/revoke",
        ),
        ("POST", "/accounts/{platform_account_id}/holdings-reviews"),
        ("GET", "/accounts/{platform_account_id}/reposition-proposals"),
        ("GET", "/accounts/{platform_account_id}/reposition-proposals/{proposal_id}"),
        (
            "POST",
            "/accounts/{platform_account_id}/reposition-proposals/{proposal_id}/paper-preview",
        ),
    }
)

DOMAIN_MODULES = (
    "backtests",
    "brokers",
    "execution",
    "identity",
    "notifications",
    "operations",
    "portfolio",
    "prediction_markets",
    "release_controls",
    "reposition_proposals",
    "scans",
    "strategies",
    "subscriptions",
)

EXPECTED_ROUTE_MODULES = {
    ("GET", "/health"): "app.main",
    ("GET", "/health/ready"): "app.main",
    ("POST", "/notifications/webhooks/ses"): "notifications",
    ("POST", "/subscriptions/subscribe"): "subscriptions",
    ("POST", "/subscriptions/confirm"): "subscriptions",
    ("GET", "/subscriptions/unsubscribe/preview"): "subscriptions",
    ("POST", "/subscriptions/unsubscribe"): "subscriptions",
    ("POST", "/subscriptions/resubscribe"): "subscriptions",
    ("GET", "/subscriptions/preferences"): "subscriptions",
    ("POST", "/subscriptions/preferences"): "subscriptions",
    ("POST", "/subscriptions/unsubscribe/reason"): "subscriptions",
    ("GET", "/me/subscriptions"): "subscriptions",
    ("PUT", "/me/subscriptions"): "subscriptions",
    ("GET", "/accounts/{platform_account_id}/lists"): "subscriptions",
    ("POST", "/accounts/{platform_account_id}/lists"): "subscriptions",
    ("GET", "/accounts/{platform_account_id}/lists/{list_id}"): "subscriptions",
    ("PATCH", "/accounts/{platform_account_id}/lists/{list_id}"): "subscriptions",
    (
        "PUT",
        "/accounts/{platform_account_id}/lists/{list_id}/subscriptions",
    ): "subscriptions",
    (
        "DELETE",
        "/accounts/{platform_account_id}/lists/{list_id}/subscriptions",
    ): "subscriptions",
    ("GET", "/accounts/{platform_account_id}/contacts"): "subscriptions",
    ("GET", "/accounts/{platform_account_id}/contacts/{contact_id}"): "subscriptions",
    (
        "DELETE",
        "/accounts/{platform_account_id}/contacts/{contact_id}",
    ): "subscriptions",
    (
        "GET",
        "/accounts/{platform_account_id}/contacts/{contact_id}/export",
    ): "subscriptions",
    (
        "POST",
        "/accounts/{platform_account_id}/lists/{list_id}/imports",
    ): "subscriptions",
    (
        "GET",
        "/accounts/{platform_account_id}/lists/{list_id}/imports/{import_id}",
    ): "subscriptions",
    (
        "GET",
        "/accounts/{platform_account_id}/lists/{list_id}/imports/{import_id}/rows",
    ): "subscriptions",
    ("GET", "/me"): "identity",
    ("GET", "/me/profile"): "identity",
    ("GET", "/me/accounts"): "identity",
    ("POST", "/me/active-account"): "identity",
    ("GET", "/platform-accounts/{platform_account_id}"): "identity",
    ("GET", "/platform-accounts/{platform_account_id}/users"): "identity",
    ("GET", "/accounts/{platform_account_id}/connected-accounts"): "brokers",
    ("GET", "/broker-integrations"): "brokers",
    ("GET", "/prediction-market-integrations"): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/search",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/sync",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/orderbook",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/orderbook/sync",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/credential-readiness",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/compliance-gate",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/redemption-gate",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/resolutions/sync",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/risk-policy",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/risk-checks",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/strategy-ideas",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/operations-readiness",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/real-order-previews",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/real-orders",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/real-orders/{order_id}/cancel",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/real-orders/reconcile",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/real-orders",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/positions",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/positions/sync",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/simulated-order-previews",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/simulated-order-previews",
    ): "prediction_markets",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/watchlist",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/watchlist",
    ): "prediction_markets",
    (
        "PATCH",
        "/accounts/{platform_account_id}/prediction-markets/watchlist/{market_id}",
    ): "prediction_markets",
    (
        "DELETE",
        "/accounts/{platform_account_id}/prediction-markets/watchlist/{market_id}",
    ): "prediction_markets",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/alpaca/validate",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/validate",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/alpaca/connect",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/connect",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/connect-batch",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/start",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/discover",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect-discovered",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/robinhood/discover",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/robinhood/connect",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/robinhood/connect-batch",
    ): "brokers",
    ("GET", "/accounts/{platform_account_id}/broker-credentials"): "brokers",
    (
        "PATCH",
        "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}",
    ): "brokers",
    (
        "DELETE",
        "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}",
    ): "brokers",
    (
        "POST",
        "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/sync",
    ): "brokers",
    ("GET", "/accounts/{platform_account_id}/broker-fallback-policy"): "brokers",
    ("PATCH", "/accounts/{platform_account_id}/broker-fallback-policy"): "brokers",
    ("POST", "/accounts/{platform_account_id}/broker-credential-resolution"): "brokers",
    (
        "GET",
        "/accounts/{platform_account_id}/connected-accounts/{connected_financial_account_id}/positions",
    ): "portfolio",
    ("GET", "/accounts/{platform_account_id}/portfolio/current"): "portfolio",
    ("GET", "/accounts/{platform_account_id}/portfolio/snapshots"): "portfolio",
    ("GET", "/accounts/{platform_account_id}/portfolio/snapshot-history"): "portfolio",
    (
        "GET",
        "/accounts/{platform_account_id}/portfolio/snapshot-history/at",
    ): "portfolio",
    (
        "POST",
        "/accounts/{platform_account_id}/portfolio/snapshot-history/rebuild",
    ): "portfolio",
    (
        "POST",
        "/accounts/{platform_account_id}/portfolio/snapshot-history/maintenance",
    ): "portfolio",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/{connected_financial_account_id}/sync",
    ): "portfolio",
    ("GET", "/accounts/{platform_account_id}/strategies"): "strategies",
    ("POST", "/accounts/{platform_account_id}/strategies"): "strategies",
    (
        "GET",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/policy",
    ): "strategies",
    (
        "PATCH",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/policy",
    ): "strategies",
    (
        "PATCH",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/draft",
    ): "strategies",
    (
        "PATCH",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/lifecycle",
    ): "strategies",
    (
        "GET",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/policy/history",
    ): "strategies",
    ("POST", "/accounts/{platform_account_id}/alpaca/assets/validate"): "strategies",
    ("POST", "/accounts/{platform_account_id}/backtests"): "backtests",
    ("GET", "/accounts/{platform_account_id}/backtests"): "backtests",
    ("POST", "/accounts/{platform_account_id}/trade-calls"): "execution",
    ("GET", "/accounts/{platform_account_id}/trade-calls"): "execution",
    ("GET", "/accounts/{platform_account_id}/trade-calls/{run_id}"): "execution",
    (
        "POST",
        "/accounts/{platform_account_id}/trade-calls/{run_id}/paper-preview",
    ): "execution",
    ("POST", "/accounts/{platform_account_id}/scans"): "scans",
    ("GET", "/accounts/{platform_account_id}/scans"): "scans",
    ("GET", "/accounts/{platform_account_id}/scans/{scan_run_id}"): "scans",
    ("GET", "/accounts/{platform_account_id}/trade-plans"): "trade_plans",
    (
        "GET",
        "/accounts/{platform_account_id}/trade-plans/{plan_id}",
    ): "trade_plans",
    (
        "GET",
        "/accounts/{platform_account_id}/trade-plans/{plan_id}/events",
    ): "trade_plans",
    ("POST", "/accounts/{platform_account_id}/plan-outcomes/runs"): "execution",
    ("GET", "/accounts/{platform_account_id}/setup-calibration"): "execution",
    ("GET", "/accounts/{platform_account_id}/jobs"): "operations",
    ("GET", "/accounts/{platform_account_id}/jobs/{job_id}"): "operations",
    ("GET", "/accounts/{platform_account_id}/automation-cycles"): "operations",
    ("GET", "/accounts/{platform_account_id}/alerts"): "operations",
    ("GET", "/accounts/{platform_account_id}/deployments"): "operations",
    ("POST", "/accounts/{platform_account_id}/deployments"): "operations",
    ("GET", "/accounts/{platform_account_id}/risk-policy"): "operations",
    ("GET", "/accounts/{platform_account_id}/risk-checks"): "operations",
    ("GET", "/accounts/{platform_account_id}/risk-overrides"): "operations",
    ("POST", "/accounts/{platform_account_id}/risk-overrides"): "operations",
    ("GET", "/accounts/{platform_account_id}/provider-requests"): "operations",
    ("GET", "/accounts/{platform_account_id}/settings"): "operations",
    ("PATCH", "/accounts/{platform_account_id}/settings"): "operations",
    ("GET", "/accounts/{platform_account_id}/supported-strategy-symbols"): "operations",
    (
        "PATCH",
        "/accounts/{platform_account_id}/supported-strategy-symbols",
    ): "operations",
    ("GET", "/accounts/{platform_account_id}/retention-policy"): "operations",
    ("PATCH", "/accounts/{platform_account_id}/retention-policy"): "operations",
    ("GET", "/accounts/{platform_account_id}/release-gates"): "release_controls",
    (
        "POST",
        "/accounts/{platform_account_id}/release-gates/sign-off",
    ): "release_controls",
    ("GET", "/accounts/{platform_account_id}/pilot-enrollment"): "release_controls",
    (
        "GET",
        "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}",
    ): "release_controls",
    (
        "POST",
        "/accounts/{platform_account_id}/pilot-enrollment/activate",
    ): "release_controls",
    (
        "POST",
        "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/deactivate",
    ): "release_controls",
    (
        "POST",
        "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/expire",
    ): "release_controls",
    (
        "POST",
        "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/renew",
    ): "release_controls",
    ("GET", "/accounts/{platform_account_id}/backtests/{backtest_id}"): "backtests",
    (
        "GET",
        "/accounts/{platform_account_id}/backtests/{backtest_id}/trades",
    ): "backtests",
    (
        "GET",
        "/accounts/{platform_account_id}/backtests/{backtest_id}/equity-curve",
    ): "backtests",
    ("GET", "/accounts/{platform_account_id}/market-data/price-history"): "strategies",
    ("GET", "/accounts/{platform_account_id}/strategy-comparisons"): "strategies",
    (
        "GET",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/confidence-history",
    ): "strategies",
    (
        "POST",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/versions/{strategy_version_id}/evaluation",
    ): "strategies",
    (
        "GET",
        "/accounts/{platform_account_id}/evaluations/{evaluation_id}",
    ): "operations",
    (
        "GET",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/decision/current",
    ): "strategies",
    (
        "POST",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/order-preview",
    ): "strategies",
    (
        "POST",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/paper-orders",
    ): "strategies",
    ("GET", "/accounts/{platform_account_id}/paper-orders"): "execution",
    (
        "GET",
        "/accounts/{platform_account_id}/paper-orders/{paper_order_id}",
    ): "execution",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/reconcile",
    ): "execution",
    ("GET", "/accounts/{platform_account_id}/paper-order-recoveries"): "execution",
    (
        "GET",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}",
    ): "execution",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/retry",
    ): "execution",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/confirm",
    ): "execution",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/cancel",
    ): "execution",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/resolve",
    ): "execution",
    ("GET", "/accounts/{platform_account_id}/execution-controls"): "execution",
    (
        "POST",
        "/accounts/{platform_account_id}/execution-controls/manual-orders",
    ): "execution",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/cancel",
    ): "execution",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/replace",
    ): "execution",
    (
        "PATCH",
        "/accounts/{platform_account_id}/execution-controls/emergency-stop",
    ): "execution",
    ("GET", "/accounts/{platform_account_id}/performance/attribution"): "operations",
    ("GET", "/accounts/{platform_account_id}/audit-events"): "operations",
    ("POST", "/accounts/{platform_account_id}/notifications/send"): "notifications",
    ("POST", "/accounts/{platform_account_id}/notifications/preview"): "notifications",
    (
        "GET",
        "/accounts/{platform_account_id}/notifications/broadcasts",
    ): "notifications",
    (
        "GET",
        "/accounts/{platform_account_id}/notifications/broadcasts/{broadcast_id}",
    ): "notifications",
    (
        "POST",
        "/accounts/{platform_account_id}/notifications/broadcasts/{broadcast_id}/cancel",
    ): "notifications",
    ("POST", "/accounts/{platform_account_id}/service-principals"): "notifications",
    ("GET", "/accounts/{platform_account_id}/service-principals"): "notifications",
    (
        "POST",
        "/accounts/{platform_account_id}/service-principals/{service_principal_id}/rotate",
    ): "notifications",
    (
        "POST",
        "/accounts/{platform_account_id}/service-principals/{service_principal_id}/pause",
    ): "notifications",
    (
        "POST",
        "/accounts/{platform_account_id}/service-principals/{service_principal_id}/revoke",
    ): "notifications",
    (
        "POST",
        "/accounts/{platform_account_id}/holdings-reviews",
    ): "reposition_proposals",
    (
        "GET",
        "/accounts/{platform_account_id}/reposition-proposals",
    ): "reposition_proposals",
    (
        "GET",
        "/accounts/{platform_account_id}/reposition-proposals/{proposal_id}",
    ): "reposition_proposals",
    (
        "POST",
        "/accounts/{platform_account_id}/reposition-proposals/{proposal_id}/paper-preview",
    ): "reposition_proposals",
}

EXPECTED_AUTH_POLICY = {
    ("GET", "/health"): None,
    ("GET", "/health/ready"): None,
    ("POST", "/notifications/webhooks/ses"): None,
    ("POST", "/subscriptions/subscribe"): None,
    ("POST", "/subscriptions/confirm"): None,
    ("GET", "/subscriptions/unsubscribe/preview"): None,
    ("POST", "/subscriptions/unsubscribe"): None,
    ("POST", "/subscriptions/resubscribe"): None,
    ("GET", "/subscriptions/preferences"): None,
    ("POST", "/subscriptions/preferences"): None,
    ("POST", "/subscriptions/unsubscribe/reason"): None,
    ("GET", "/me/subscriptions"): None,
    ("PUT", "/me/subscriptions"): None,
    ("GET", "/accounts/{platform_account_id}/lists"): "admin",
    ("POST", "/accounts/{platform_account_id}/lists"): "admin",
    ("GET", "/accounts/{platform_account_id}/lists/{list_id}"): "admin",
    ("PATCH", "/accounts/{platform_account_id}/lists/{list_id}"): "admin",
    ("PUT", "/accounts/{platform_account_id}/lists/{list_id}/subscriptions"): "admin",
    (
        "DELETE",
        "/accounts/{platform_account_id}/lists/{list_id}/subscriptions",
    ): "admin",
    ("GET", "/accounts/{platform_account_id}/contacts"): "admin",
    ("GET", "/accounts/{platform_account_id}/contacts/{contact_id}"): "admin",
    ("DELETE", "/accounts/{platform_account_id}/contacts/{contact_id}"): "admin",
    (
        "GET",
        "/accounts/{platform_account_id}/contacts/{contact_id}/export",
    ): "admin",
    ("POST", "/accounts/{platform_account_id}/lists/{list_id}/imports"): "admin",
    (
        "GET",
        "/accounts/{platform_account_id}/lists/{list_id}/imports/{import_id}",
    ): "admin",
    (
        "GET",
        "/accounts/{platform_account_id}/lists/{list_id}/imports/{import_id}/rows",
    ): "admin",
    ("GET", "/me"): None,
    ("GET", "/me/profile"): None,
    ("GET", "/me/accounts"): None,
    ("POST", "/me/active-account"): None,
    ("GET", "/platform-accounts/{platform_account_id}"): "read",
    ("GET", "/platform-accounts/{platform_account_id}/users"): "admin",
    ("GET", "/accounts/{platform_account_id}/connected-accounts"): "read",
    ("GET", "/broker-integrations"): None,
    ("GET", "/prediction-market-integrations"): None,
    ("GET", "/accounts/{platform_account_id}/prediction-markets/search"): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/sync",
    ): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/orderbook",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/orderbook/sync",
    ): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/credential-readiness",
    ): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/compliance-gate",
    ): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/redemption-gate",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/resolutions/sync",
    ): "read",
    ("GET", "/accounts/{platform_account_id}/prediction-markets/risk-policy"): "read",
    ("POST", "/accounts/{platform_account_id}/prediction-markets/risk-checks"): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/strategy-ideas",
    ): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/operations-readiness",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/real-order-previews",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/real-orders",
    ): "trader_approver",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/real-orders/{order_id}/cancel",
    ): "trader_approver",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/real-orders/reconcile",
    ): "read",
    ("GET", "/accounts/{platform_account_id}/prediction-markets/real-orders"): "read",
    ("GET", "/accounts/{platform_account_id}/prediction-markets/positions"): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/positions/sync",
    ): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/prediction-markets/simulated-order-previews",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/prediction-markets/simulated-order-previews",
    ): "read",
    ("GET", "/accounts/{platform_account_id}/prediction-markets/watchlist"): "read",
    ("POST", "/accounts/{platform_account_id}/prediction-markets/watchlist"): "read",
    (
        "PATCH",
        "/accounts/{platform_account_id}/prediction-markets/watchlist/{market_id}",
    ): "read",
    (
        "DELETE",
        "/accounts/{platform_account_id}/prediction-markets/watchlist/{market_id}",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/alpaca/validate",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/validate",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/alpaca/connect",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/connect",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/connect-batch",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/start",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/discover",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect-discovered",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/robinhood/discover",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/robinhood/connect",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/robinhood/connect-batch",
    ): "admin",
    ("GET", "/accounts/{platform_account_id}/broker-credentials"): "read",
    (
        "PATCH",
        "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}",
    ): "admin",
    (
        "DELETE",
        "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/sync",
    ): "operator",
    ("GET", "/accounts/{platform_account_id}/broker-fallback-policy"): "read",
    ("PATCH", "/accounts/{platform_account_id}/broker-fallback-policy"): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/broker-credential-resolution",
    ): "operator",
    (
        "GET",
        "/accounts/{platform_account_id}/connected-accounts/{connected_financial_account_id}/positions",
    ): "read",
    ("GET", "/accounts/{platform_account_id}/portfolio/current"): "read",
    ("GET", "/accounts/{platform_account_id}/portfolio/snapshots"): "read",
    ("GET", "/accounts/{platform_account_id}/portfolio/snapshot-history"): "read",
    ("GET", "/accounts/{platform_account_id}/portfolio/snapshot-history/at"): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/portfolio/snapshot-history/rebuild",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/portfolio/snapshot-history/maintenance",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/connected-accounts/{connected_financial_account_id}/sync",
    ): "operator",
    ("GET", "/accounts/{platform_account_id}/strategies"): "read",
    ("POST", "/accounts/{platform_account_id}/strategies"): "strategy_author",
    ("GET", "/accounts/{platform_account_id}/strategies/{strategy_id}/policy"): "read",
    (
        "PATCH",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/policy",
    ): "strategy_author",
    (
        "PATCH",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/draft",
    ): "strategy_author",
    (
        "PATCH",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/lifecycle",
    ): "strategy_author",
    (
        "GET",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/policy/history",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/alpaca/assets/validate",
    ): "strategy_author",
    ("POST", "/accounts/{platform_account_id}/backtests"): "strategy_author",
    ("GET", "/accounts/{platform_account_id}/backtests"): "read",
    ("POST", "/accounts/{platform_account_id}/trade-calls"): "strategy_author",
    ("GET", "/accounts/{platform_account_id}/trade-calls"): "read",
    ("GET", "/accounts/{platform_account_id}/trade-calls/{run_id}"): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/trade-calls/{run_id}/paper-preview",
    ): "strategy_author",
    ("POST", "/accounts/{platform_account_id}/scans"): "strategy_author",
    ("GET", "/accounts/{platform_account_id}/scans"): "read",
    ("GET", "/accounts/{platform_account_id}/scans/{scan_run_id}"): "read",
    ("GET", "/accounts/{platform_account_id}/trade-plans"): "read",
    ("GET", "/accounts/{platform_account_id}/trade-plans/{plan_id}"): "read",
    ("GET", "/accounts/{platform_account_id}/trade-plans/{plan_id}/events"): "read",
    ("POST", "/accounts/{platform_account_id}/plan-outcomes/runs"): "strategy_author",
    ("GET", "/accounts/{platform_account_id}/setup-calibration"): "read",
    ("GET", "/accounts/{platform_account_id}/jobs"): "read",
    ("GET", "/accounts/{platform_account_id}/jobs/{job_id}"): "read",
    ("GET", "/accounts/{platform_account_id}/automation-cycles"): "read",
    ("GET", "/accounts/{platform_account_id}/alerts"): "read",
    ("GET", "/accounts/{platform_account_id}/deployments"): "read",
    ("POST", "/accounts/{platform_account_id}/deployments"): "trader_approver",
    ("GET", "/accounts/{platform_account_id}/risk-policy"): "read",
    ("GET", "/accounts/{platform_account_id}/risk-checks"): "read",
    ("GET", "/accounts/{platform_account_id}/risk-overrides"): "read",
    ("POST", "/accounts/{platform_account_id}/risk-overrides"): "trader_approver",
    ("GET", "/accounts/{platform_account_id}/provider-requests"): "read",
    ("GET", "/accounts/{platform_account_id}/settings"): "read",
    ("PATCH", "/accounts/{platform_account_id}/settings"): "admin",
    ("GET", "/accounts/{platform_account_id}/supported-strategy-symbols"): "read",
    ("PATCH", "/accounts/{platform_account_id}/supported-strategy-symbols"): "admin",
    ("GET", "/accounts/{platform_account_id}/retention-policy"): "read",
    ("PATCH", "/accounts/{platform_account_id}/retention-policy"): "admin",
    ("GET", "/accounts/{platform_account_id}/release-gates"): "read",
    ("POST", "/accounts/{platform_account_id}/release-gates/sign-off"): "admin",
    ("GET", "/accounts/{platform_account_id}/pilot-enrollment"): "read",
    ("GET", "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}"): "read",
    ("POST", "/accounts/{platform_account_id}/pilot-enrollment/activate"): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/deactivate",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/expire",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/renew",
    ): "admin",
    ("GET", "/accounts/{platform_account_id}/backtests/{backtest_id}"): "read",
    ("GET", "/accounts/{platform_account_id}/backtests/{backtest_id}/trades"): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/backtests/{backtest_id}/equity-curve",
    ): "read",
    ("GET", "/accounts/{platform_account_id}/market-data/price-history"): "read",
    ("GET", "/accounts/{platform_account_id}/strategy-comparisons"): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/confidence-history",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/versions/{strategy_version_id}/evaluation",
    ): "reviewer",
    ("GET", "/accounts/{platform_account_id}/evaluations/{evaluation_id}"): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/decision/current",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/order-preview",
    ): "strategy_author",
    (
        "POST",
        "/accounts/{platform_account_id}/strategies/{strategy_id}/paper-orders",
    ): "trader_approver",
    ("GET", "/accounts/{platform_account_id}/paper-orders"): "read",
    ("GET", "/accounts/{platform_account_id}/paper-orders/{paper_order_id}"): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/reconcile",
    ): "operator",
    ("GET", "/accounts/{platform_account_id}/paper-order-recoveries"): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/retry",
    ): "operator",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/confirm",
    ): "trader_approver",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/cancel",
    ): "trader_approver",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/resolve",
    ): "trader_approver",
    ("GET", "/accounts/{platform_account_id}/execution-controls"): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/execution-controls/manual-orders",
    ): "trader_approver",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/cancel",
    ): "trader_approver",
    (
        "POST",
        "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/replace",
    ): "trader_approver",
    (
        "PATCH",
        "/accounts/{platform_account_id}/execution-controls/emergency-stop",
    ): "operator",
    ("GET", "/accounts/{platform_account_id}/performance/attribution"): "read",
    ("GET", "/accounts/{platform_account_id}/audit-events"): "auditor",
    ("POST", "/accounts/{platform_account_id}/notifications/send"): "admin",
    ("POST", "/accounts/{platform_account_id}/notifications/preview"): "admin",
    ("GET", "/accounts/{platform_account_id}/notifications/broadcasts"): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/notifications/broadcasts/{broadcast_id}",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/notifications/broadcasts/{broadcast_id}/cancel",
    ): "admin",
    ("POST", "/accounts/{platform_account_id}/service-principals"): "admin",
    ("GET", "/accounts/{platform_account_id}/service-principals"): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/service-principals/{service_principal_id}/rotate",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/service-principals/{service_principal_id}/pause",
    ): "admin",
    (
        "POST",
        "/accounts/{platform_account_id}/service-principals/{service_principal_id}/revoke",
    ): "admin",
    ("POST", "/accounts/{platform_account_id}/holdings-reviews"): "strategy_author",
    ("GET", "/accounts/{platform_account_id}/reposition-proposals"): "read",
    (
        "GET",
        "/accounts/{platform_account_id}/reposition-proposals/{proposal_id}",
    ): "read",
    (
        "POST",
        "/accounts/{platform_account_id}/reposition-proposals/{proposal_id}/paper-preview",
    ): "strategy_author",
}


def _route_key(route: APIRoute) -> tuple[str, str]:
    assert len(route.methods) == 1
    return next(iter(route.methods)), route.path


def _api_routes() -> dict[tuple[str, str], APIRoute]:
    return {
        _route_key(route): route for route in app.routes if isinstance(route, APIRoute)
    }


def _route_policy(route: APIRoute) -> str | None:
    account_dependencies = [
        dependency.call
        for dependency in route.dependant.dependencies
        if getattr(dependency.call, "__module__", None) == "app.rbac"
    ]
    if not account_dependencies:
        return None
    dependency = account_dependencies[0]
    if dependency.__name__ == "require_account_context":
        return "read"
    closure = dict(
        zip(
            dependency.__code__.co_freevars,
            dependency.__closure__ or (),
            strict=True,
        )
    )
    allowed_roles = closure["allowed_roles"].cell_contents
    if not allowed_roles:
        return "read"
    return allowed_roles[0].value


class RouteInventoryTests(unittest.TestCase):
    def test_domain_routers_import_without_app_main(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        api_root = repo_root / "apps" / "api"
        execution_policy_root = repo_root / "packages" / "execution-policy"
        market_signals_root = repo_root / "packages" / "market-signals"
        notifications_root = repo_root / "packages" / "notifications"
        portfolio_rules_root = repo_root / "packages" / "portfolio-rules"
        runtime_config_root = repo_root / "packages" / "runtime-config"
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join(
            (
                str(api_root),
                str(execution_policy_root),
                str(market_signals_root),
                str(notifications_root),
                str(portfolio_rules_root),
                str(runtime_config_root),
            )
        )
        module_imports = "; ".join(
            f"import app.routes.{module}" for module in DOMAIN_MODULES
        )

        result = subprocess.run(
            [sys.executable, "-c", module_imports],
            cwd=api_root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_route_inventory_matches_immutable_manifest(self) -> None:
        routes = _api_routes()

        self.assertEqual(set(routes), EXPECTED_ROUTES)
        self.assertEqual(len(routes), len(EXPECTED_ROUTES))

    def test_routes_are_registered_in_expected_domain_modules(self) -> None:
        routes = _api_routes()

        actual_modules = {
            key: (
                route.endpoint.__module__.removeprefix("app.routes.")
                if route.endpoint.__module__.startswith("app.routes.")
                else route.endpoint.__module__
            )
            for key, route in routes.items()
        }
        self.assertEqual(actual_modules, EXPECTED_ROUTE_MODULES)

    def test_routes_keep_exact_authorization_policy(self) -> None:
        routes = _api_routes()

        self.assertEqual(
            {key: _route_policy(route) for key, route in routes.items()},
            EXPECTED_AUTH_POLICY,
        )
