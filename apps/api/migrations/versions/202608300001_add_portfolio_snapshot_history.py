"""Preserve append-only portfolio snapshot history and evidence.

Revision ID: 202608300001
Revises: 202608230001
Create Date: 2026-08-30 00:01:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202608300001"
down_revision: str | Sequence[str] | None = "202608230001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def now() -> sa.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    op.add_column(
        "connected_financial_accounts",
        sa.Column("last_snapshot_as_of", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "portfolio_snapshots",
        sa.Column("request_hash", sa.String(length=128)),
    )
    op.add_column(
        "portfolio_snapshots",
        sa.Column(
            "reconciliation_metadata",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "portfolio_snapshots",
        sa.Column("snapshot_hash", sa.String(length=128)),
    )
    op.add_column(
        "portfolio_snapshots",
        sa.Column("provider_observation_id", sa.String(length=200)),
    )

    op.execute(
        sa.text(
            """
            create function portfolio_snapshot_content_hash(snapshot jsonb)
            returns text
            immutable
            language sql
            as $$
              select 'v1-' || md5(
                (
                  snapshot
                  - 'id'
                  - 'as_of'
                  - 'sync_started_at'
                  - 'last_successful_refresh_at'
                  - 'request_metadata'
                  - 'transaction_evidence_watermark'
                  - 'provider_observation_id'
                  || jsonb_build_object(
                    'performance',
                    case
                      when jsonb_typeof(snapshot -> 'performance') = 'object'
                      then (snapshot -> 'performance')
                        - 'period_start'
                        - 'period_end'
                      else '{}'::jsonb
                    end,
                    'transaction_evidence',
                    coalesce(
                      (
                        select jsonb_agg(
                          item
                            - 'evaluated_period_start'
                            - 'evaluated_period_end'
                          order by ordinal
                        )
                        from jsonb_array_elements(
                          case
                            when jsonb_typeof(snapshot -> 'transaction_evidence') =
                              'array'
                            then snapshot -> 'transaction_evidence'
                            else '[]'::jsonb
                          end
                        ) with ordinality as evidence(item, ordinal)
                      ),
                      '[]'::jsonb
                    )
                  )
                )::text
              )
            $$
            """
        )
    )

    op.execute(
        sa.text(
            """
            update portfolio_snapshots
            set request_hash = md5(coalesce(request_metadata::text, '{}')),
                snapshot_hash = portfolio_snapshot_content_hash(snapshot_payload),
                provider_observation_id = nullif(
                  btrim(snapshot_payload ->> 'provider_observation_id'), ''
                ),
                reconciliation_metadata = jsonb_build_object(
                  'status', reconciliation_status,
                  'warnings', warnings,
                  'sync_errors', sync_errors
                )
            where request_hash is null
            """
        )
    )
    op.execute(
        sa.text(
            """
            update connected_financial_accounts account
            set last_snapshot_as_of = snapshot.as_of
            from portfolio_snapshots snapshot
            where snapshot.platform_account_id = account.platform_account_id
              and snapshot.connected_financial_account_id =
                  account.connected_financial_account_id
            """
        )
    )
    op.alter_column("portfolio_snapshots", "request_hash", nullable=False)
    op.alter_column("portfolio_snapshots", "snapshot_hash", nullable=False)

    op.create_table(
        "portfolio_snapshot_history_identities",
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column(
            "connected_financial_account_id",
            sa.String(length=160),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("provider_environment", sa.String(length=32), nullable=False),
        sa.Column("provider_observation_id", sa.String(length=200), nullable=False),
        sa.Column("snapshot_hash", sa.String(length=128), nullable=False),
        sa.Column("first_observation_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "platform_account_id",
            "connected_financial_account_id",
            "provider",
            "provider_environment",
            "provider_observation_id",
            "snapshot_hash",
            name="portfolio_snapshot_history_identity_pkey",
        ),
    )

    op.create_table(
        "portfolio_snapshot_history",
        sa.Column("id", sa.String(length=160), nullable=False),
        sa.Column("snapshot_id", sa.String(length=160), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column(
            "connected_financial_account_id",
            sa.String(length=160),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("provider_environment", sa.String(length=32), nullable=False),
        sa.Column("provider_observation_id", sa.String(length=200), nullable=False),
        sa.Column("provider_account_id", sa.String(length=160)),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("total_equity", sa.Numeric(20, 6), nullable=False),
        sa.Column("stock_market_value", sa.Numeric(20, 6), nullable=False),
        sa.Column("cash_balance", sa.Numeric(20, 6), nullable=False),
        sa.Column("buying_power", sa.Numeric(20, 6), nullable=False),
        sa.Column("cash_allocation_pct", sa.Numeric(8, 4), nullable=False),
        sa.Column("freshness_status", sa.String(length=32), nullable=False),
        sa.Column("reconciliation_status", sa.String(length=32), nullable=False),
        sa.Column("sync_status", sa.String(length=32), nullable=False),
        sa.Column("observation_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sync_started_at", sa.DateTime(timezone=True)),
        sa.Column("last_successful_refresh_at", sa.DateTime(timezone=True)),
        sa.Column("last_attempted_refresh_at", sa.DateTime(timezone=True)),
        sa.Column("account_nickname", sa.String(length=80), nullable=False),
        sa.Column("sync_error", sa.String(length=160)),
        sa.Column("request_hash", sa.String(length=128), nullable=False),
        sa.Column("request_metadata", jsonb(), nullable=False),
        sa.Column("warnings", jsonb(), nullable=False),
        sa.Column("sync_errors", jsonb(), nullable=False),
        sa.Column("reconciliation_metadata", jsonb(), nullable=False),
        sa.Column("broker_capabilities", jsonb(), nullable=False),
        sa.Column("provider_evidence", jsonb(), nullable=False),
        sa.Column("snapshot_hash", sa.String(length=128), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.PrimaryKeyConstraint(
            "id",
            "observation_at",
            name="portfolio_snapshot_history_pkey",
        ),
        sa.UniqueConstraint(
            "platform_account_id",
            "connected_financial_account_id",
            "provider",
            "provider_environment",
            "provider_observation_id",
            "observation_at",
            "snapshot_hash",
            name="portfolio_snapshot_history_observation_key",
        ),
        sa.CheckConstraint(
            "provider_environment in ('paper', 'live_read_only', 'manual')",
            name="portfolio_snapshot_history_environment_check",
        ),
        sa.CheckConstraint(
            "freshness_status in ('fresh', 'stale', 'incomplete', 'missing')",
            name="portfolio_snapshot_history_freshness_check",
        ),
        sa.CheckConstraint(
            "reconciliation_status in ('reconciled', 'unreconciled')",
            name="portfolio_snapshot_history_reconciliation_check",
        ),
        sa.CheckConstraint(
            "sync_status in ('succeeded', 'partial', 'failed')",
            name="portfolio_snapshot_history_sync_status_check",
        ),
        postgresql_partition_by="RANGE (observation_at)",
    )
    op.create_index(
        "portfolio_snapshot_history_platform_observation_idx",
        "portfolio_snapshot_history",
        ["platform_account_id", "observation_at"],
    )
    op.create_index(
        "portfolio_snapshot_history_account_observation_idx",
        "portfolio_snapshot_history",
        [
            "platform_account_id",
            "connected_financial_account_id",
            "observation_at",
            "sync_started_at",
        ],
    )
    op.create_index(
        "portfolio_snapshot_history_request_hash_idx",
        "portfolio_snapshot_history",
        ["platform_account_id", "request_hash"],
    )

    op.execute(
        sa.text(
            """
            create table portfolio_snapshot_history_before_2026_08
            partition of portfolio_snapshot_history
            for values from (minvalue) to ('2026-08-01 00:00:00+00')
            """
        )
    )
    op.execute(
        sa.text(
            """
            create table portfolio_snapshot_history_2026_08
            partition of portfolio_snapshot_history
            for values from ('2026-08-01 00:00:00+00')
                    to ('2026-09-01 00:00:00+00')
            """
        )
    )
    op.execute(
        sa.text(
            """
            create table portfolio_snapshot_history_2026_09
            partition of portfolio_snapshot_history
            for values from ('2026-09-01 00:00:00+00')
                    to ('2026-10-01 00:00:00+00')
            """
        )
    )
    op.execute(
        sa.text(
            """
            create table portfolio_snapshot_history_2026_10
            partition of portfolio_snapshot_history
            for values from ('2026-10-01 00:00:00+00')
            to ('2026-11-01 00:00:00+00')
            """
        )
    )
    op.execute(
        sa.text(
            """
            create table portfolio_snapshot_history_2026_11
            partition of portfolio_snapshot_history
            for values from ('2026-11-01 00:00:00+00')
                    to ('2026-12-01 00:00:00+00')
            """
        )
    )
    op.execute(
        sa.text(
            """
            create table portfolio_snapshot_history_default
            partition of portfolio_snapshot_history default
            """
        )
    )

    op.execute(
        sa.text(
            """
            insert into portfolio_snapshot_history_identities (
              platform_account_id, connected_financial_account_id,
              provider, provider_environment, provider_observation_id,
              snapshot_hash,
              first_observation_at
            )
            select
              s.platform_account_id,
              s.connected_financial_account_id,
              s.provider,
              s.provider_environment,
              coalesce(
                nullif(btrim(s.snapshot_payload ->> 'provider_observation_id'), ''),
                'capture:' || to_char(
                  s.as_of at time zone 'UTC',
                  'YYYY-MM-DD"T"HH24:MI:SS.US'
                ) || '+00:00'
              ),
              portfolio_snapshot_content_hash(s.snapshot_payload),
              s.as_of
            from portfolio_snapshots s
            on conflict (
              platform_account_id, connected_financial_account_id, provider,
              provider_environment, provider_observation_id, snapshot_hash
            ) do nothing
            """
        )
    )
    op.execute(
        sa.text(
            """
            insert into portfolio_snapshot_history (
              id, snapshot_id, platform_account_id,
              connected_financial_account_id, provider, provider_environment,
              provider_observation_id,
              provider_account_id, source, currency, total_equity,
              stock_market_value, cash_balance, buying_power,
              cash_allocation_pct, freshness_status, reconciliation_status,
              sync_status, observation_at, sync_started_at,
              last_successful_refresh_at, last_attempted_refresh_at,
              account_nickname, sync_error, request_hash, request_metadata,
              warnings, sync_errors, reconciliation_metadata,
              broker_capabilities, provider_evidence, snapshot_hash
            )
            select
              'legacy-' || md5(concat_ws('|', s.platform_account_id,
                                         s.connected_financial_account_id,
                                         s.id, s.as_of::text)),
              s.id,
              s.platform_account_id,
              s.connected_financial_account_id,
              s.provider,
              s.provider_environment,
              coalesce(
                nullif(btrim(s.snapshot_payload ->> 'provider_observation_id'), ''),
                'capture:' || to_char(
                  s.as_of at time zone 'UTC',
                  'YYYY-MM-DD"T"HH24:MI:SS.US'
                ) || '+00:00'
              ),
              s.provider_account_id,
              s.source,
              s.currency,
              s.total_equity,
              s.stock_market_value,
              s.cash_balance,
              s.buying_power,
              s.cash_allocation_pct,
              s.freshness_status,
              s.reconciliation_status,
              s.sync_status,
              s.as_of,
              s.sync_started_at,
              s.last_successful_refresh_at,
              coalesce(a.last_attempted_refresh_at, s.sync_started_at, s.as_of),
              coalesce(a.nickname, 'Connected Account'),
              a.sync_error,
              s.request_hash,
              s.request_metadata,
              s.warnings,
              s.sync_errors,
              s.reconciliation_metadata,
              coalesce(a.capabilities, '[]'::jsonb),
              jsonb_build_object(
                'holdings', s.snapshot_payload -> 'holdings',
                'orders', s.snapshot_payload -> 'orders',
                'performance', s.snapshot_payload -> 'performance',
                'transaction_evidence_status',
                    s.snapshot_payload -> 'transaction_evidence_status',
                'transaction_evidence',
                    s.snapshot_payload -> 'transaction_evidence',
                'transaction_evidence_limitations',
                    s.snapshot_payload -> 'transaction_evidence_limitations',
                'transaction_evidence_watermark',
                    s.snapshot_payload -> 'transaction_evidence_watermark'
              ),
              portfolio_snapshot_content_hash(s.snapshot_payload)
            from portfolio_snapshots s
            left join connected_financial_accounts a
              on a.platform_account_id = s.platform_account_id
             and a.connected_financial_account_id =
                 s.connected_financial_account_id
            on conflict (
              platform_account_id, connected_financial_account_id, provider,
              provider_environment, provider_observation_id,
              observation_at, snapshot_hash
            ) do nothing
            """
        )
    )
    op.execute(
        sa.text(
            """
            update portfolio_snapshots snapshot
            set updated_at = history.recorded_at
            from portfolio_snapshot_history history
            where history.snapshot_id = snapshot.id
            """
        )
    )
    op.execute(
        sa.text(
            """
            update connected_financial_accounts account
            set updated_at = history.recorded_at
            from portfolio_snapshot_history history
            where history.platform_account_id = account.platform_account_id
              and history.connected_financial_account_id =
                  account.connected_financial_account_id
            """
        )
    )

    op.execute(
        sa.text(
            """
            create function prevent_portfolio_snapshot_history_update()
            returns trigger
            language plpgsql
            set search_path = pg_catalog, public
            as $$
            begin
              if TG_OP = 'DELETE' and (
                coalesce(
                  current_setting('stakes.portfolio_history_maintenance', true),
                  'off'
                ) <> 'on'
                or current_user <> pg_get_userbyid(
                  (select relowner from pg_class where oid = TG_RELID)
                )
              ) then
                raise exception
                  'portfolio snapshot history deletes require the maintenance function';
              end if;
              if TG_OP = 'DELETE' then
                return OLD;
              end if;
              raise exception 'portfolio snapshot history is append-only';
            end;
            $$
            """
        )
    )
    op.execute(
        sa.text(
            """
            create trigger portfolio_snapshot_history_append_only
            before update or delete on portfolio_snapshot_history
            for each row
            execute function prevent_portfolio_snapshot_history_update()
            """
        )
    )
    op.execute(
        sa.text(
            """
            create trigger portfolio_snapshot_history_identity_append_only
            before update or delete on portfolio_snapshot_history_identities
            for each row
            execute function prevent_portfolio_snapshot_history_update()
            """
        )
    )
    op.execute(
        sa.text(
            """
            create function portfolio_snapshot_history_maintenance(
              requested_platform_account_id text,
              requested_cutoff timestamptz
            )
            returns integer
            language plpgsql
            security definer
            set search_path = pg_catalog, public
            as $$
            declare
              deleted_count integer;
            begin
              perform set_config(
                'stakes.portfolio_history_maintenance', 'on', true
              );
              delete from public.portfolio_snapshot_history history
              where history.platform_account_id = requested_platform_account_id
                and history.observation_at < requested_cutoff
                and not exists (
                  select 1
                  from public.portfolio_snapshots current
                  where current.platform_account_id = history.platform_account_id
                    and current.connected_financial_account_id =
                        history.connected_financial_account_id
                    and current.snapshot_hash = history.snapshot_hash
                );
              get diagnostics deleted_count = row_count;
              delete from public.portfolio_snapshot_history_identities identity
              where identity.platform_account_id = requested_platform_account_id
                and not exists (
                  select 1
                  from public.portfolio_snapshot_history history
                  where history.platform_account_id = identity.platform_account_id
                    and history.connected_financial_account_id =
                        identity.connected_financial_account_id
                    and history.provider = identity.provider
                    and history.provider_environment = identity.provider_environment
                    and history.provider_observation_id =
                        identity.provider_observation_id
                    and history.snapshot_hash = identity.snapshot_hash
                );
              return deleted_count;
            end;
            $$
            """
        )
    )
    op.execute(
        sa.text(
            """
            revoke all on function
              portfolio_snapshot_history_maintenance(text, timestamptz)
              from public
            """
        )
    )
    op.execute(
        sa.text(
            """
            create function portfolio_snapshot_history_ensure_partitions(
              requested_month timestamptz
            )
            returns integer
            language plpgsql
            security definer
            set search_path = pg_catalog, public
            as $$
            declare
              normalized_month timestamptz;
              partition_start timestamptz;
              partition_end timestamptz;
              partition_name text;
              month_offset integer;
              created_count integer := 0;
            begin
              if requested_month is null then
                raise exception 'requested partition month is required';
              end if;
              perform pg_advisory_xact_lock(
                hashtextextended('portfolio-snapshot-partitions', 0)
              );
              perform set_config(
                'stakes.portfolio_history_maintenance', 'on', true
              );
              normalized_month := date_trunc(
                'month', requested_month at time zone 'UTC'
              ) at time zone 'UTC';
              for month_offset in 0..3 loop
                partition_start := normalized_month
                  + (month_offset * interval '1 month');
                partition_end := partition_start + interval '1 month';
                partition_name := format(
                  'portfolio_snapshot_history_%s',
                  to_char(
                    partition_start at time zone 'UTC',
                    'YYYY_MM'
                  )
                );
                if to_regclass(format('public.%I', partition_name)) is null then
                  execute
                    'alter table public.portfolio_snapshot_history '
                    'detach partition '
                    'public.portfolio_snapshot_history_default';
                  execute format(
                    'create table public.%I partition of '
                    'public.portfolio_snapshot_history '
                    'for values from (%L) to (%L)',
                    partition_name,
                    partition_start,
                    partition_end
                  );
                  execute format(
                    'insert into public.%I '
                    'select * from public.portfolio_snapshot_history_default '
                    'where observation_at >= %L and observation_at < %L',
                    partition_name,
                    partition_start,
                    partition_end
                  );
                  execute format(
                    'delete from public.portfolio_snapshot_history_default '
                    'where observation_at >= %L and observation_at < %L',
                    partition_start,
                    partition_end
                  );
                  execute
                    'alter table public.portfolio_snapshot_history '
                    'attach partition '
                    'public.portfolio_snapshot_history_default default';
                  created_count := created_count + 1;
                end if;
              end loop;
              return created_count;
            end;
            $$
            """
        )
    )
    op.execute(
        sa.text(
            """
            revoke all on function
              portfolio_snapshot_history_ensure_partitions(timestamptz)
              from public
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            drop trigger if exists portfolio_snapshot_history_append_only
            on portfolio_snapshot_history
            """
        )
    )
    op.execute(
        sa.text(
            """
            drop trigger if exists portfolio_snapshot_history_identity_append_only
            on portfolio_snapshot_history_identities
            """
        )
    )
    op.execute(
        sa.text(
            "drop function if exists prevent_portfolio_snapshot_history_update()"
        )
    )
    op.execute(
        sa.text(
            "drop function if exists "
            "portfolio_snapshot_history_maintenance(text, timestamptz)"
        )
    )
    op.execute(
        sa.text(
            "drop function if exists "
            "portfolio_snapshot_history_ensure_partitions(timestamptz)"
        )
    )
    op.execute(
        sa.text(
            "drop function if exists portfolio_snapshot_content_hash(jsonb)"
        )
    )
    op.drop_index(
        "portfolio_snapshot_history_request_hash_idx",
        table_name="portfolio_snapshot_history",
    )
    op.drop_index(
        "portfolio_snapshot_history_account_observation_idx",
        table_name="portfolio_snapshot_history",
    )
    op.drop_index(
        "portfolio_snapshot_history_platform_observation_idx",
        table_name="portfolio_snapshot_history",
    )
    op.drop_table("portfolio_snapshot_history")
    op.drop_table("portfolio_snapshot_history_identities")
    op.drop_column("portfolio_snapshots", "snapshot_hash")
    op.drop_column("portfolio_snapshots", "provider_observation_id")
    op.drop_column("portfolio_snapshots", "reconciliation_metadata")
    op.drop_column("portfolio_snapshots", "request_hash")
    op.drop_column("connected_financial_accounts", "last_snapshot_as_of")
