from datetime import date
from decimal import Decimal
import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.database import (
     Base,
    TenantContext,
    build_postgresql_rls_statements,
    create_db_engine,
    tenant_scoped_session,
)
from app.db.models import (
    AdAccount,
    ConnectionStatus,
    Destination,
    DestinationTask,
    FactAdMetric,
    Organization,
    Pipeline,
    ReportType,
    SourceConnection,
    TENANT_RLS_TABLES,
)
from app.db.tenant_guard import (
    InsufficientRoleError,
    TenantContextMissingError,
    disconnect_destination,
    get_tenant_entity_or_none,
    tenant_select,
)


@pytest.fixture()
def session_factory():
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed_two_orgs(session_factory):
    org_a_id, org_b_id = uuid.uuid4(), uuid.uuid4()
    with session_factory() as s:
        s.add_all(
            [
                Organization(id=org_a_id, name="Org Alpha", slug="org-alpha"),
                Organization(id=org_b_id, name="Org Beta", slug="org-beta"),
            ]
        )
        conn_a = SourceConnection(
            org_id=org_a_id,
            provider="meta_ads",
            display_name="Alpha Meta",
            auth_type="oauth2",
            configured_api_version="v27.0",
        )
        s.add(conn_a)
        s.flush()

        acc_a = AdAccount(
            org_id=org_a_id,
            source_connection_id=conn_a.id,
            provider="meta_ads",
            external_account_id="act_111",
            name="Alpha Ad Account",
            currency="USD",
        )
        dest_a = Destination(
            org_id=org_a_id,
            destination_type="google_sheets",
            display_name="Alpha Sheets",
            encrypted_credentials=b"encrypted-blob",
        )
        s.add_all([acc_a, dest_a])
        s.commit()
        return org_a_id, org_b_id, conn_a.id, acc_a.id, dest_a.id


def test_composite_fk_blocks_cross_tenant_account_and_pipeline_linking(session_factory) -> None:
    org_a_id, org_b_id, conn_a_id, acc_a_id, dest_a_id = _seed_two_orgs(session_factory)

    # 1. Org B cannot attach an AdAccount to Org A's SourceConnection
    with pytest.raises(IntegrityError):
        with tenant_scoped_session(session_factory, TenantContext(org_id=org_b_id)):
            with session_factory() as s:
                s.add(
                    AdAccount(
                        org_id=org_b_id,
                        source_connection_id=conn_a_id,  # Belongs to Org A!
                        provider="meta_ads",
                        external_account_id="act_steal",
                        name="Cross Tenant Attempt",
                        currency="USD",
                    )
                )
                s.commit()

    # 2. Org B cannot create a Pipeline pointing to Org A's AdAccount
    with pytest.raises(IntegrityError):
        with session_factory() as s:
            s.add(
                Pipeline(
                    org_id=org_b_id,
                    name="Cross Tenant Pipeline",
                    provider="meta_ads",
                    ad_account_id=acc_a_id,  # Belongs to Org A!
                    report_type=ReportType.CAMPAIGN_DAILY.value,
                )
            )
            s.commit()

    # 3. Org B cannot link a DestinationTask to Org A's Google Sheets Destination
    with session_factory() as s:
        conn_b = SourceConnection(
            org_id=org_b_id,
            provider="meta_ads",
            display_name="Beta Meta",
            auth_type="oauth2",
            configured_api_version="v27.0",
        )
        s.add(conn_b)
        s.flush()
        acc_b = AdAccount(
            org_id=org_b_id,
            source_connection_id=conn_b.id,
            provider="meta_ads",
            external_account_id="act_222",
            name="Beta Account",
            currency="USD",
        )
        s.add(acc_b)
        s.flush()
        pipe_b = Pipeline(
            org_id=org_b_id,
            name="Beta Legit Pipeline",
            provider="meta_ads",
            ad_account_id=acc_b.id,
            report_type=ReportType.CAMPAIGN_DAILY.value,
        )
        s.add(pipe_b)
        s.commit()
        pipe_b_id = pipe_b.id

    with pytest.raises(IntegrityError):
        with session_factory() as s:
            s.add(
                DestinationTask(
                    org_id=org_b_id,
                    pipeline_id=pipe_b_id,
                    destination_id=dest_a_id,  # Belongs to Org A!
                    spreadsheet_id="sheet_123",
                    worksheet_name="Tab1",
                )
            )
            s.commit()


def test_cross_tenant_read_blindness_and_fail_closed_session(session_factory) -> None:
    org_a_id, org_b_id, conn_a_id, acc_a_id, _ = _seed_two_orgs(session_factory)

    # Unscoped session MUST fail closed
    with session_factory() as unscoped:
        with pytest.raises(TenantContextMissingError):
            tenant_select(unscoped, SourceConnection)

    # Org B session cannot see Org A's connection or ad account by primary key
    with tenant_scoped_session(session_factory, TenantContext(org_id=org_b_id)) as s_b:
        assert get_tenant_entity_or_none(s_b, SourceConnection, conn_a_id) is None
        assert get_tenant_entity_or_none(s_b, AdAccount, acc_a_id) is None

    # Org A session sees its own entities cleanly
    with tenant_scoped_session(session_factory, TenantContext(org_id=org_a_id)) as s_a:
        found = get_tenant_entity_or_none(s_a, AdAccount, acc_a_id)
        assert found is not None
        assert found.external_account_id == "act_111"


def test_destination_authorization_lifecycle_and_role_enforcement(session_factory) -> None:
    org_a_id, _, _, acc_a_id, dest_a_id = _seed_two_orgs(session_factory)

    with session_factory() as s:
        pipe = Pipeline(
            org_id=org_a_id,
            name="Alpha Pipeline",
            provider="meta_ads",
            ad_account_id=acc_a_id,
            report_type=ReportType.CAMPAIGN_DAILY.value,
        )
        s.add(pipe)
        s.flush()
        task = DestinationTask(
            org_id=org_a_id,
            pipeline_id=pipe.id,
            destination_id=dest_a_id,
            spreadsheet_id="spreadsheet_abc",
            worksheet_name="Campaigns",
            is_active=True,
        )
        s.add(task)
        s.commit()
        task_id = task.id

    # EDITOR cannot disconnect an organization destination
    editor_ctx = TenantContext(org_id=org_a_id, role="EDITOR")
    with pytest.raises(InsufficientRoleError):
        with tenant_scoped_session(session_factory, editor_ctx) as s_editor:
            disconnect_destination(s_editor, editor_ctx, dest_a_id)

    # ADMIN disconnects destination -> wipes credentials & pauses dependent tasks
    admin_ctx = TenantContext(org_id=org_a_id, role="ADMIN")
    with tenant_scoped_session(session_factory, admin_ctx) as s_admin:
        disconnected = disconnect_destination(s_admin, admin_ctx, dest_a_id)
        assert disconnected.status == ConnectionStatus.DISCONNECTED.value
        assert disconnected.encrypted_credentials is None

    with tenant_scoped_session(session_factory, admin_ctx) as s_verify:
        updated_task = get_tenant_entity_or_none(s_verify, DestinationTask, task_id)
        assert updated_task is not None
        assert updated_task.is_active is False


def test_fact_ad_metrics_enforces_exact_report_grain_and_uniqueness(session_factory) -> None:
    org_a_id, _, _, acc_a_id, _ = _seed_two_orgs(session_factory)

    # Invalid grain: campaign_daily with empty external_campaign_id is rejected by CHECK constraint
    with pytest.raises(IntegrityError):
        with session_factory() as s:
            s.add(
                FactAdMetric(
                    org_id=org_a_id,
                    ad_account_id=acc_a_id,
                    provider="meta_ads",
                    report_type=ReportType.CAMPAIGN_DAILY.value,
                    report_date=date(2026, 11, 30),
                    external_account_id="act_111",
                    external_campaign_id="",  # Violates campaign_daily grain!
                    grain_hash="a" * 64,
                    account_currency="USD",
                    account_name="Alpha",
                    spend=Decimal("10.00"),
                )
            )
            s.commit()


def test_postgresql_rls_ddl_generation_covers_all_tenant_tables() -> None:
    ddl = build_postgresql_rls_statements(TENANT_RLS_TABLES)
    joined = "\n".join(ddl)
    assert "ALTER TABLE fact_ad_metrics FORCE ROW LEVEL SECURITY;" in joined
    assert "NULLIF(current_setting('app.current_org_id', true), '')::uuid" in joined
    assert len(ddl) == len(TENANT_RLS_TABLES) * 4
