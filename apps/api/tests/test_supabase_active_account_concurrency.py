import os
import threading
import unittest

import psycopg


@unittest.skipUnless(
    os.getenv("STAKES_SUPABASE_CONCURRENCY_DATABASE_URL")
    and os.getenv("STAKES_SUPABASE_CONCURRENCY_USER_ID")
    and os.getenv("STAKES_SUPABASE_CONCURRENCY_ACCOUNT_ID"),
    "requires a dedicated Supabase Postgres fixture",
)
class SupabaseActiveAccountConcurrencyTests(unittest.TestCase):
    def test_switch_serializes_against_membership_revocation(self) -> None:
        database_url = os.environ["STAKES_SUPABASE_CONCURRENCY_DATABASE_URL"]
        user_id = os.environ["STAKES_SUPABASE_CONCURRENCY_USER_ID"]
        account_id = os.environ["STAKES_SUPABASE_CONCURRENCY_ACCOUNT_ID"]
        result: list[BaseException | None] = []

        with psycopg.connect(database_url) as revocation_connection:
            with revocation_connection.cursor() as cursor:
                cursor.execute(
                    """
                    select id
                    from public.account_memberships
                    where supabase_user_id = %s
                      and platform_account_id = %s
                      and status = 'active'
                    order by id
                    for update
                    """,
                    (user_id, account_id),
                )
                self.assertIsNotNone(cursor.fetchone())

            def switch_account() -> None:
                try:
                    with psycopg.connect(database_url) as switch_connection:
                        with switch_connection.cursor() as cursor:
                            cursor.execute(
                                """
                                select *
                                from public.set_active_platform_account(%s, %s)
                                """,
                                (user_id, account_id),
                            )
                            cursor.fetchall()
                        switch_connection.rollback()
                    result.append(None)
                except BaseException as error:  # pragma: no cover - integration path
                    result.append(error)

            switch_thread = threading.Thread(target=switch_account)
            switch_thread.start()

            with revocation_connection.cursor() as cursor:
                cursor.execute(
                    """
                    update public.account_memberships
                    set status = 'disabled'
                    where supabase_user_id = %s
                      and platform_account_id = %s
                      and status = 'active'
                    """,
                    (user_id, account_id),
                )
            revocation_connection.commit()

        switch_thread.join(timeout=5)
        self.assertFalse(switch_thread.is_alive(), "switch RPC did not finish")
        self.assertEqual(len(result), 1)
        self.assertIsNotNone(result[0])
        self.assertIn("PLATFORM_ACCOUNT_NOT_ALLOWED", str(result[0]))

        with psycopg.connect(database_url) as cleanup_connection:
            with cleanup_connection.cursor() as cursor:
                cursor.execute(
                    """
                    update public.account_memberships
                    set status = 'active'
                    where supabase_user_id = %s
                      and platform_account_id = %s
                      and status = 'disabled'
                    """,
                    (user_id, account_id),
                )
            cleanup_connection.commit()
