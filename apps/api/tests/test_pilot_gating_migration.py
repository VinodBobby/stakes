import importlib.util
import unittest
from pathlib import Path
from unittest.mock import Mock


def _load_migration():
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "202608220002_close_pilot_gating_parity.py"
    )
    spec = importlib.util.spec_from_file_location("pilot_gating_migration", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load pilot gating migration")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


class PilotGatingMigrationTests(unittest.TestCase):
    def test_upgrade_enforces_tenant_consistent_transition_foreign_key(self) -> None:
        migration = _load_migration()
        migration.op = Mock()

        migration.upgrade()

        migration.op.create_unique_constraint.assert_any_call(
            "pilot_enrollments_account_id_id_key",
            "pilot_enrollments",
            ["platform_account_id", "id"],
        )
        migration.op.create_foreign_key.assert_called_once_with(
            "pilot_enrollment_transitions_account_enrollment_fk",
            "pilot_enrollment_transitions",
            "pilot_enrollments",
            ["platform_account_id", "enrollment_id"],
            ["platform_account_id", "id"],
            ondelete="CASCADE",
        )


if __name__ == "__main__":
    unittest.main()
