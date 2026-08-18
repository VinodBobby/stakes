import json
import unittest

from app.schwab_validation import build_schwab_capability_report


class SchwabCapabilityReportTests(unittest.TestCase):
    def test_report_covers_the_required_workflow(self) -> None:
        report = build_schwab_capability_report()

        self.assertEqual(report.provider, "schwab")
        self.assertEqual(report.environment, "live")
        self.assertEqual(report.pilot_decision, "no_go")
        self.assertEqual(
            {finding.operation for finding in report.findings},
            {
                "oauth connection and account discovery",
                "balances and positions",
                "quotes and market data",
                "order submission",
                "order status and fills",
                "cancel and replace",
                "rate and error behavior",
            },
        )

    def test_report_distinguishes_adapter_support_from_pilot_readiness(self) -> None:
        findings = {
            finding.operation: finding
            for finding in build_schwab_capability_report().findings
        }

        self.assertEqual(
            findings["oauth connection and account discovery"].status,
            "supported",
        )
        self.assertEqual(findings["balances and positions"].status, "supported")
        self.assertEqual(findings["order submission"].status, "partial")
        self.assertEqual(findings["order status and fills"].status, "partial")
        self.assertEqual(findings["cancel and replace"].status, "partial")
        self.assertIn(
            "Schwab provides no paper-trading",
            " ".join(build_schwab_capability_report().limitations),
        )

    def test_serialized_report_contains_no_secret_material(self) -> None:
        serialized = json.dumps(build_schwab_capability_report().as_dict())

        for secret in ("access-token", "refresh-token", "app-secret", "client-secret"):
            self.assertNotIn(secret, serialized)
