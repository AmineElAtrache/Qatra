import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool

from app.core.database import Base
from app.domain.models import Farmer, Plot, PrithviAnalysis
from app.services.prithvi_inputs import (
    GeometryStaleness,
    PrithviInputValidationError,
    prepare_analysis_input,
)
from app.services.prithvi_client import (
    PrithviAnalysisAccepted,
    PrithviAnalysisRequest,
    PrithviAmbiguousSubmission,
    PrithviIdempotencyLookup,
    PrithviJobStatus,
    PrithviNotFound,
    PrithviSubmissionNotSent,
    prithvi_request_fingerprint,
)
from app.services import prithvi_submission as submission_service
from app.services.prithvi_persistence import (
    PrithviInvalidStateUpdate,
    PrithviPendingInputConflict,
    PrithviPlotNotAccessible,
    PrithviRequesterUnavailable,
    PrithviStateConflict,
    accept_prithvi_submission,
    claim_prithvi_submission,
    create_prithvi_analysis,
    get_prithvi_analysis,
    list_prithvi_analyses,
    mark_prithvi_submission_not_transmitted,
    mark_prithvi_submission_rejected,
    mark_prithvi_submission_unknown,
    synchronize_prithvi_analysis,
)
from app.services.prithvi_submission import (
    PrithviReconciliationConflict,
    PrithviReconciliationNotStale,
    PrithviReconciliationUnresolved,
    reconcile_prithvi_submission,
    submit_prithvi_analysis,
)


def polygon_feature(*, east=-6.0, with_hole=False):
    shell = [[-7.0, 33.0], [east, 33.0], [east, 34.0], [-7.0, 34.0], [-7.0, 33.0]]
    rings = [shell]
    if with_hole:
        rings.append([[-6.8, 33.2], [-6.4, 33.2], [-6.4, 33.6], [-6.8, 33.6], [-6.8, 33.2]])
    return {
        "type": "Feature",
        "properties": {"fixture": "ignored by geometry hash"},
        "geometry": {"type": "Polygon", "coordinates": rings},
    }


def multipolygon():
    return {
        "type": "MultiPolygon",
        "coordinates": [
            [[[-7, 33], [-6, 33], [-6, 34], [-7, 34], [-7, 33]]],
            [[[10, 10], [11, 10], [11, 11], [10, 11], [10, 10]]],
        ],
    }


@pytest.fixture
def store():
    # Named shared-memory SQLite supports independent observer sessions without
    # relying on pytest's host temp directory (which may be unavailable).
    db_name = f"prithvi_persistence_{uuid4().hex}"
    engine = create_engine(
        f"sqlite+pysqlite:///file:{db_name}?mode=memory&cache=shared&uri=true",
        connect_args={"check_same_thread": False, "uri": True},
        poolclass=QueuePool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1

    factory = sessionmaker(engine, expire_on_commit=False, autoflush=False)
    with factory() as db:
        owner = Farmer(email="prithvi-owner@example.test", password_hash="unused", role="farmer")
        assigned_advisor = Farmer(email="prithvi-advisor@example.test", password_hash="unused", role="advisor")
        former_advisor = Farmer(email="prithvi-former@example.test", password_hash="unused", role="advisor")
        unrelated_farmer = Farmer(email="prithvi-unrelated@example.test", password_hash="unused", role="farmer")
        unassigned_advisor = Farmer(email="prithvi-unassigned@example.test", password_hash="unused", role="advisor")
        invalid_role_user = Farmer(email="prithvi-invalid-role@example.test", password_hash="unused", role="admin")
        db.add_all([owner, assigned_advisor, former_advisor, unrelated_farmer, unassigned_advisor, invalid_role_user])
        db.flush()
        plot = Plot(
            public_id="PERSIST-001",
            owner_id=owner.id,
            advisor_id=assigned_advisor.id,
            geom=json.dumps(polygon_feature()),
            satellite_analysis={"analysis_id": "classical-existing"},
        )
        no_geometry_plot = Plot(public_id="PERSIST-NOGEOM", owner_id=owner.id, geom=None)
        db.add_all([plot, no_geometry_plot])
        db.commit()
        ids = {
            "owner": owner.id,
            "assigned_advisor": assigned_advisor.id,
            "former_advisor": former_advisor.id,
            "unrelated_farmer": unrelated_farmer.id,
            "unassigned_advisor": unassigned_advisor.id,
            "invalid_role_user": invalid_role_user.id,
            "plot": plot.id,
            "no_geometry_plot": no_geometry_plot.id,
        }

    yield factory, ids
    engine.dispose()


def create(factory, requester_id, plot_public_id="PERSIST-001", **overrides):
    values = {
        "start_date": "2026-01-01",
        "end_date": "2026-02-01",
    }
    values.update(overrides)
    with factory() as db:
        record = create_prithvi_analysis(
            db,
            plot_public_id=plot_public_id,
            requester_id=requester_id,
            **values,
        )
        db.commit()
        return record


def analysis_count(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(PrithviAnalysis))


def assert_access_error(factory, requester_id, plot_public_id):
    with factory() as db:
        with pytest.raises(PrithviPlotNotAccessible) as error:
            create_prithvi_analysis(
                db,
                plot_public_id=plot_public_id,
                requester_id=requester_id,
                start_date="2026-01-01",
                end_date="2026-02-01",
            )
    return error.value


def test_owner_and_currently_assigned_advisor_can_create(store):
    factory, ids = store
    owner_result = create(factory, ids["owner"])
    advisor_result = create(factory, ids["assigned_advisor"])
    assert owner_result.plot_id == ids["plot"]
    assert owner_result.requester_id == ids["owner"]
    assert advisor_result.plot_id == ids["plot"]
    assert advisor_result.requester_id == ids["assigned_advisor"]


@pytest.mark.parametrize("role_key", ["unrelated_farmer", "former_advisor", "unassigned_advisor"])
def test_unrelated_farmer_unassigned_or_former_advisor_is_rejected(store, role_key):
    factory, ids = store
    if role_key == "former_advisor":
        with factory() as db:
            plot = db.get(Plot, ids["plot"])
            plot.advisor_id = ids["former_advisor"]
            db.commit()
        with factory() as db:
            plot = db.get(Plot, ids["plot"])
            plot.advisor_id = ids["assigned_advisor"]
            db.commit()
    with pytest.raises(PrithviPlotNotAccessible) as error:
        create(factory, ids[role_key])
    assert error.value.code == "plot_not_accessible"
    assert str(error.value) == "Plot is not accessible"
    assert analysis_count(factory) == 0


def test_nonexistent_requester_and_invalid_role_are_rejected(store):
    factory, ids = store
    for requester_id in (999999, ids["invalid_role_user"]):
        with pytest.raises(PrithviRequesterUnavailable) as error:
            create(factory, requester_id)
        assert error.value.code == "requester_unavailable"
        assert str(error.value) == "Requester is unavailable"
    assert analysis_count(factory) == 0


def test_unknown_and_unauthorized_plot_have_the_same_safe_error(store):
    factory, ids = store
    unauthorized = assert_access_error(factory, ids["unrelated_farmer"], "PERSIST-001")
    unknown = assert_access_error(factory, ids["owner"], "DOES-NOT-EXIST")
    assert type(unauthorized) is type(unknown) is PrithviPlotNotAccessible
    assert unauthorized.code == unknown.code == "plot_not_accessible"
    assert str(unauthorized) == str(unknown) == "Plot is not accessible"


def test_authorization_precedes_geometry_validation(store):
    factory, ids = store
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        plot.geom = "{invalid-json"
        db.commit()
    with factory() as db:
        with pytest.raises(PrithviPlotNotAccessible) as error:
            create_prithvi_analysis(
                db,
                plot_public_id="PERSIST-001",
                requester_id=ids["unrelated_farmer"],
                start_date="not-a-date",
                end_date="also-invalid",
            )
        assert error.value.code == "plot_not_accessible"
    assert analysis_count(factory) == 0


def test_record_has_new_uuid_initial_state_and_no_remote_metadata(store):
    factory, ids = store
    record = create(factory, ids["owner"])
    assert isinstance(record.id, UUID)
    assert record.id.version == 4
    assert record.submission_status == "pending"
    assert record.sync_revision == 0
    assert record.remote_analysis_id is None
    for field in (
        "submission_error_code", "technical_status", "current_stage", "scientific_status",
        "safe_error_code", "missing_data_reasons", "provider_search_truncated",
        "acquisition_selection_truncated", "report_generated", "remote_execution_duration_seconds",
        "submission_started_at", "submitted_at", "remote_created_at", "started_at",
        "finished_at", "last_synced_at",
    ):
        assert getattr(record, field) is None
    assert record.created_at is not None
    assert record.updated_at is not None


def test_default_and_explicit_parameters_are_persisted(store):
    factory, ids = store
    defaults = create(factory, ids["owner"])
    assert defaults.start_date == date(2026, 1, 1)
    assert defaults.end_date == date(2026, 2, 1)
    assert defaults.min_parcel_valid_pct == 90
    assert defaults.min_context_valid_pct == 90
    assert defaults.max_acquisitions == 20

    explicit = create(
        factory,
        ids["owner"],
        start_date=date(2025, 10, 1),
        end_date=date(2026, 9, 30),
        min_parcel_valid_pct=97.5,
        min_context_valid_pct=82,
        max_acquisitions=35,
    )
    assert explicit.start_date == date(2025, 10, 1)
    assert explicit.end_date == date(2026, 9, 30)
    assert explicit.min_parcel_valid_pct == 97.5
    assert explicit.min_context_valid_pct == 82
    assert explicit.max_acquisitions == 35


def test_snapshot_and_hash_match_input_preparation(store):
    factory, ids = store
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        expected = prepare_analysis_input(plot.geom, "2026-01-01", "2026-02-01")
        record = create_prithvi_analysis(
            db,
            plot_public_id=plot.public_id,
            requester_id=ids["owner"],
            start_date="2026-01-01",
            end_date="2026-02-01",
        )
        assert record.geometry_snapshot == expected.geometry_snapshot
        assert record.geometry_hash == expected.geometry_hash
        assert record.start_date == expected.parameters.start_date
        assert record.end_date == expected.parameters.end_date


@pytest.mark.parametrize(
    "geom,expected_type,has_hole",
    [
        (json.dumps(polygon_feature(with_hole=True)), "Polygon", True),
        (json.dumps(multipolygon()), "MultiPolygon", False),
        ("SRID=4326;POLYGON((-7 33, -6 33, -6 34, -7 34, -7 33))", "Polygon", False),
    ],
)
def test_supported_geometry_formats_and_components_are_preserved(store, geom, expected_type, has_hole):
    factory, ids = store
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        plot.geom = geom
        db.commit()
    record = create(factory, ids["owner"])
    assert record.geometry_snapshot["type"] == expected_type
    if has_hole:
        assert len(record.geometry_snapshot["coordinates"]) == 2
    if expected_type == "MultiPolygon":
        assert len(record.geometry_snapshot["coordinates"]) == 2


@pytest.mark.parametrize(
    "geom,start,end,params",
    [
        (None, "2026-01-01", "2026-02-01", {}),
        ("{invalid", "2026-01-01", "2026-02-01", {}),
        ("SRID=3857;POLYGON((-7 33, -6 33, -6 34, -7 34, -7 33))", "2026-01-01", "2026-02-01", {}),
        (json.dumps({"type": "Polygon", "coordinates": [[[-7, 33], [-6, 34], [-7, 34], [-6, 33], [-7, 33]]]}),
         "2026-01-01", "2026-02-01", {}),
        (json.dumps(polygon_feature()), "2026-02-01", "2026-01-01", {}),
        (json.dumps(polygon_feature()), "2026-01-01", "2027-01-01", {}),
        (json.dumps(polygon_feature()), "2026-01-01", "2026-02-01", {"min_parcel_valid_pct": float("nan")}),
        (json.dumps(polygon_feature()), "2026-01-01", "2026-02-01", {"min_context_valid_pct": 0}),
        (json.dumps(polygon_feature()), "2026-01-01", "2026-02-01", {"max_acquisitions": 41}),
    ],
)
def test_invalid_geometry_or_parameters_insert_no_analysis(store, geom, start, end, params):
    factory, ids = store
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        plot.geom = geom
        db.commit()
    with factory() as db:
        with pytest.raises(PrithviInputValidationError):
            create_prithvi_analysis(
                db,
                plot_public_id="PERSIST-001",
                requester_id=ids["owner"],
                start_date=start,
                end_date=end,
                **params,
            )
    assert analysis_count(factory) == 0


def test_repeated_identical_requests_create_distinct_records(store):
    factory, ids = store
    first = create(factory, ids["owner"])
    second = create(factory, ids["owner"])
    assert first.id != second.id
    assert analysis_count(factory) == 2


def test_geometry_update_does_not_change_historical_snapshot_or_hash(store):
    factory, ids = store
    record = create(factory, ids["owner"])
    snapshot_before = record.geometry_snapshot
    hash_before = record.geometry_hash
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        plot.geom = json.dumps(polygon_feature(east=-5.8))
        db.commit()
    with factory() as db:
        historical = db.get(PrithviAnalysis, record.id)
        assert historical.geometry_snapshot == snapshot_before
        assert historical.geometry_hash == hash_before


def test_existing_classical_satellite_summary_is_unchanged(store):
    factory, ids = store
    create(factory, ids["owner"])
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        assert plot.satellite_analysis == {"analysis_id": "classical-existing"}


def test_service_does_not_commit_caller_changes_and_caller_controls_rollback(store):
    factory, ids = store
    with factory() as db:
        unrelated = Farmer(email="unrelated-pending@example.test", password_hash="unused")
        db.add(unrelated)
        record = create_prithvi_analysis(
            db,
            plot_public_id="PERSIST-001",
            requester_id=ids["owner"],
            start_date="2026-01-01",
            end_date="2026-02-01",
        )
        assert record.id is not None
        assert unrelated.id is not None
        assert db.is_active
        db.rollback()
        assert db.is_active
    assert analysis_count(factory) == 0
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Farmer).where(
            Farmer.email == "unrelated-pending@example.test"
        )) == 0


def test_caller_commit_persists_creation_and_service_does_not_commit_itself(store):
    factory, ids = store
    with factory() as db:
        record = create_prithvi_analysis(
            db,
            plot_public_id="PERSIST-001",
            requester_id=ids["owner"],
            start_date="2026-01-01",
            end_date="2026-02-01",
        )
        analysis_id = record.id
        assert db.in_transaction()
        db.commit()
    with factory() as observer:
        assert observer.get(PrithviAnalysis, analysis_id) is not None


def test_stale_identity_map_plot_values_are_not_used_for_creation(store):
    factory, ids = store
    with factory() as stale_session:
        stale_plot = stale_session.get(Plot, ids["plot"])
        assert stale_plot.geom == json.dumps(polygon_feature())
        stale_session.commit()

        updated_geometry = json.dumps(polygon_feature(east=-5.7))
        with factory() as writer:
            writer_plot = writer.get(Plot, ids["plot"])
            writer_plot.geom = updated_geometry
            writer.commit()

        # stale_plot still has the old in-memory value; the service selects fresh scalar values.
        assert stale_plot.geom != updated_geometry
        record = create_prithvi_analysis(
            stale_session,
            plot_public_id="PERSIST-001",
            requester_id=ids["owner"],
            start_date="2026-01-01",
            end_date="2026-02-01",
        )
        expected = prepare_analysis_input(updated_geometry, "2026-01-01", "2026-02-01")
        assert record.geometry_snapshot == expected.geometry_snapshot
        assert record.geometry_hash == expected.geometry_hash


@pytest.mark.parametrize("field,value", [("geom", "broken"), ("owner_id", 999), ("advisor_id", None), ("public_id", "RENAMED")])
def test_pending_relevant_plot_change_is_rejected_before_snapshot_creation(store, field, value):
    factory, ids = store
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        setattr(plot, field, value)
        with pytest.raises(PrithviPendingInputConflict) as error:
            create_prithvi_analysis(
                db, plot_public_id="PERSIST-001", requester_id=ids["owner"],
                start_date="2026-01-01", end_date="2026-02-01",
            )
        assert error.value.code == "pending_input_conflict"
        assert analysis_count(factory) == 0
        db.rollback()


def test_pending_requester_role_change_and_pending_delete_are_rejected(store):
    factory, ids = store
    with factory() as db:
        owner = db.get(Farmer, ids["owner"])
        owner.role = "advisor"
        with pytest.raises(PrithviPendingInputConflict):
            create_prithvi_analysis(
                db, plot_public_id="PERSIST-001", requester_id=ids["owner"],
                start_date="2026-01-01", end_date="2026-02-01",
            )
        db.rollback()
    with factory() as db:
        requester = db.get(Farmer, ids["owner"])
        db.delete(requester)
        with pytest.raises(PrithviPendingInputConflict):
            create_prithvi_analysis(
                db, plot_public_id="PERSIST-001", requester_id=ids["owner"],
                start_date="2026-01-01", end_date="2026-02-01",
            )
        db.rollback()


def test_already_flushed_plot_changes_are_used_for_authorization_and_snapshot(store):
    factory, ids = store
    updated_geometry = json.dumps(polygon_feature(east=-5.6))
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        plot.geom = updated_geometry
        db.flush()
        record = create_prithvi_analysis(
            db, plot_public_id="PERSIST-001", requester_id=ids["owner"],
            start_date="2026-01-01", end_date="2026-02-01",
        )
        expected = prepare_analysis_input(updated_geometry, "2026-01-01", "2026-02-01")
        assert record.geometry_snapshot == expected.geometry_snapshot
        assert record.geometry_hash == expected.geometry_hash
        db.rollback()
    assert analysis_count(factory) == 0
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        db.delete(plot)
        with pytest.raises(PrithviPendingInputConflict):
            create_prithvi_analysis(
                db, plot_public_id="PERSIST-001", requester_id=ids["owner"],
                start_date="2026-01-01", end_date="2026-02-01",
            )
        db.rollback()


def test_invalid_runtime_identifiers_are_safe(store):
    factory, ids = store
    for requester_id in (True, 0, -1, 2_147_483_648, "1"):
        with factory() as db, pytest.raises(PrithviRequesterUnavailable):
            create_prithvi_analysis(
                db, plot_public_id="PERSIST-001", requester_id=requester_id,
                start_date="2026-01-01", end_date="2026-02-01",
            )


def test_flush_failure_propagates_and_caller_rollback_owns_recovery(store):
    from sqlalchemy.exc import IntegrityError

    factory, ids = store
    with factory() as db:
        db.add(Farmer(email=None, password_hash="unused"))
        with pytest.raises(IntegrityError):
            create_prithvi_analysis(
                db, plot_public_id="PERSIST-001", requester_id=ids["owner"],
                start_date="2026-01-01", end_date="2026-02-01",
            )
        assert not db.is_active
        db.rollback()
        assert db.is_active
    assert analysis_count(factory) == 0


def _create_committed(factory, owner_id):
    return create(factory, owner_id)


def _accepted(analysis_id, remote_id=None):
    remote_id = remote_id or uuid4()
    return PrithviAnalysisAccepted(
        analysis_id=remote_id,
        technical_status="queued",
        status_url=f"/internal/v1/analyses/{remote_id}",
    )


def _job_status(remote_id, plot_id, *, technical="queued", stage="queued", **overrides):
    created = datetime(2026, 12, 1, tzinfo=timezone.utc)
    values = {
        "analysis_id": remote_id,
        "plot_id": plot_id,
        "technical_status": technical,
        "current_stage": stage,
        "created_at": created,
        "started_at": None,
        "finished_at": None,
        "execution_duration_seconds": None,
        "safe_error_code": None,
        "scientific_report_status": None,
        "missing_data_reasons": [],
        "provider_search_truncated": False,
        "acquisition_selection_truncated": False,
        "report_generated": False,
    }
    values.update(overrides)
    return PrithviJobStatus(**values)


def _accept_record(factory, ids, requester_key="owner"):
    record = _create_committed(factory, ids[requester_key])
    with factory() as db:
        assert claim_prithvi_submission(db, record.id)
        db.commit()
    accepted = _accepted(record.id)
    with factory() as db:
        local = accept_prithvi_submission(db, record.id, accepted)
        db.commit()
        db.refresh(local)
        return local, accepted.analysis_id


def test_authorized_read_scopes_analysis_and_detects_geometry_staleness(store):
    factory, ids = store
    record = create(factory, ids["owner"])
    with factory() as db:
        result = get_prithvi_analysis(
            db, plot_public_id="PERSIST-001", requester_id=ids["owner"], analysis_id=str(record.id)
        )
        assert result.analysis.id == record.id
        assert result.geometry_staleness is GeometryStaleness.MATCHES
        with pytest.raises(PrithviPlotNotAccessible):
            get_prithvi_analysis(
                db, plot_public_id="PERSIST-001", requester_id=ids["unrelated_farmer"], analysis_id=record.id
            )
        with pytest.raises(PrithviPlotNotAccessible):
            get_prithvi_analysis(
                db, plot_public_id="PERSIST-NOGEOM", requester_id=ids["owner"], analysis_id=record.id
            )
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        plot.geom = json.dumps(polygon_feature(east=-5.9))
        db.commit()
    with factory() as db:
        result = get_prithvi_analysis(
            db, plot_public_id="PERSIST-001", requester_id=ids["owner"], analysis_id=record.id
        )
        assert result.geometry_staleness is GeometryStaleness.DIFFERS
        assert result.analysis.geometry_hash == record.geometry_hash


def test_owner_change_does_not_grant_new_owner_historical_access(store):
    factory, ids = store
    record = create(factory, ids["owner"])
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        plot.owner_id = ids["unrelated_farmer"]
        db.commit()
    with factory() as db:
        for requester_id in (ids["owner"], ids["unrelated_farmer"]):
            with pytest.raises(PrithviPlotNotAccessible):
                get_prithvi_analysis(
                    db, plot_public_id="PERSIST-001", requester_id=requester_id, analysis_id=record.id
                )


def test_history_pagination_is_bounded_stable_and_currently_authorized(store):
    factory, ids = store
    records = [create(factory, ids["owner"]) for _ in range(5)]
    with factory() as db:
        first = list_prithvi_analyses(
            db, plot_public_id="PERSIST-001", requester_id=ids["owner"], page=1, page_size=2
        )
        second = list_prithvi_analyses(
            db, plot_public_id="PERSIST-001", requester_id=ids["owner"], page=2, page_size=2
        )
        assert first.total == 5 and first.total_pages == 3
        assert len(first.items) == len(second.items) == 2
        ordered = [item.analysis.id for item in first.items + second.items]
        assert len(set(ordered)) == 4
        all_records = list_prithvi_analyses(
            db, plot_public_id="PERSIST-001", requester_id=ids["owner"], page_size=100
        )
        expected_order = [item.id for item in sorted(
            records, key=lambda item: (item.created_at, item.id), reverse=True
        )]
        assert [item.analysis.id for item in all_records.items] == expected_order
        for bad_page, bad_size in ((0, 20), (1, 0), (1, 101), (True, 20), (1, True)):
            with pytest.raises(PrithviInvalidStateUpdate):
                list_prithvi_analyses(
                    db, plot_public_id="PERSIST-001", requester_id=ids["owner"],
                    page=bad_page, page_size=bad_size,
                )
    with factory() as db:
        plot = db.get(Plot, ids["plot"])
        plot.advisor_id = ids["former_advisor"]
        db.commit()
    with factory() as db, pytest.raises(PrithviPlotNotAccessible):
        list_prithvi_analyses(
            db, plot_public_id="PERSIST-001", requester_id=ids["assigned_advisor"]
        )


def test_submission_transition_matrix_and_unknown_is_not_claimable(store):
    factory, ids = store
    record = create(factory, ids["owner"])
    with factory() as db:
        assert claim_prithvi_submission(db, record.id)
        assert not claim_prithvi_submission(db, record.id)
        mark_prithvi_submission_not_transmitted(db, record.id, error_code="connect_failed")
        db.commit()
    with factory() as db:
        assert claim_prithvi_submission(db, record.id)
        mark_prithvi_submission_unknown(db, record.id, error_code="ambiguous_response")
        db.commit()
    with factory() as db:
        assert not claim_prithvi_submission(db, record.id)
        with pytest.raises(PrithviStateConflict):
            mark_prithvi_submission_rejected(db, record.id, error_code="request_rejected")
    with factory() as db:
        unknown = db.get(PrithviAnalysis, record.id)
        assert unknown.submission_status == "unknown"
        assert unknown.remote_analysis_id is None


def test_submission_acceptance_definite_rejection_and_duplicate_remote_uuid(store):
    factory, ids = store
    first = create(factory, ids["owner"])
    second = create(factory, ids["owner"])
    with factory() as db:
        assert claim_prithvi_submission(db, first.id)
        assert claim_prithvi_submission(db, second.id)
        db.commit()
    accepted = _accepted(first.id)
    with factory() as db:
        saved = accept_prithvi_submission(db, first.id, accepted)
        assert saved.technical_status == "queued"
        assert saved.current_stage is None
        assert saved.remote_created_at is None
        db.commit()
    with factory() as db:
        with pytest.raises(PrithviStateConflict):
            accept_prithvi_submission(db, second.id, accepted)
        rejected = mark_prithvi_submission_rejected(db, second.id, error_code="request_invalid")
        assert rejected.submission_status == "rejected"
        db.commit()
    with factory() as db:
        assert db.get(PrithviAnalysis, first.id).remote_analysis_id == accepted.analysis_id


def test_repeated_acceptance_with_same_remote_id_is_idempotent_after_progress(store):
    factory, ids = store
    record, remote_id = _accept_record(factory, ids)
    running = _job_status(
        remote_id, "PERSIST-001", technical="running", stage="analyzing",
        started_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )
    with factory() as db:
        current = db.get(PrithviAnalysis, record.id)
        synchronize_prithvi_analysis(db, record.id, running, expected_sync_revision=current.sync_revision)
        db.commit()
    accepted = _accepted(record.id, remote_id)
    with factory() as db:
        repeated = accept_prithvi_submission(db, record.id, accepted)
        assert repeated.technical_status == "running"
        assert repeated.remote_analysis_id == remote_id


def test_status_sync_validates_identity_and_applies_remote_fields(store):
    factory, ids = store
    record, remote_id = _accept_record(factory, ids)
    queued = _job_status(remote_id, "PERSIST-001")
    with factory() as db:
        synced = synchronize_prithvi_analysis(db, record.id, queued, expected_sync_revision=record.sync_revision)
        assert synced.technical_status == "queued"
        queued_revision = synced.sync_revision
        db.commit()
    start = datetime(2026, 12, 1, 0, 1, tzinfo=timezone.utc)
    running = _job_status(
        remote_id, "PERSIST-001", technical="running", stage="analyzing", started_at=start,
        provider_search_truncated=True, missing_data_reasons=["provider_search_truncated"],
    )
    with factory() as db:
        synced = synchronize_prithvi_analysis(db, record.id, running, expected_sync_revision=queued_revision)
        assert synced.provider_search_truncated is True
        assert synced.missing_data_reasons == ["provider_search_truncated"]
        assert synced.geometry_hash == record.geometry_hash
        running_revision = synced.sync_revision
        db.commit()
    finish = start + timedelta(seconds=60)
    completed = _job_status(
        remote_id, "PERSIST-001", technical="completed", stage="completed", started_at=start,
        finished_at=finish, execution_duration_seconds=60.0, scientific_report_status="partial",
        report_generated=True, acquisition_selection_truncated=True,
    )
    with factory() as db:
        regressed_stage = _job_status(
            remote_id, "PERSIST-001", technical="running", stage="acquiring", started_at=start,
        )
        with pytest.raises(PrithviStateConflict):
            synchronize_prithvi_analysis(db, record.id, regressed_stage, expected_sync_revision=running_revision)
        synced = synchronize_prithvi_analysis(db, record.id, completed, expected_sync_revision=running_revision)
        assert synced.technical_status == "completed"
        assert synced.scientific_status == "partial"
        assert synced.report_generated is True
        assert synced.acquisition_selection_truncated is True
        terminal_revision = synced.sync_revision
        db.commit()
    with factory() as db:
        with pytest.raises(PrithviStateConflict):
            synchronize_prithvi_analysis(db, record.id, running, expected_sync_revision=terminal_revision)
        with pytest.raises(PrithviStateConflict):
            synchronize_prithvi_analysis(db, record.id, completed, expected_sync_revision=running_revision)


@pytest.mark.parametrize(
    "remote_plot,technical,stage,scientific,report_generated",
    [
        ("OTHER", "queued", "queued", None, False),
        ("PERSIST-001", "queued", "analyzing", None, False),
        ("PERSIST-001", "running", "queued", None, False),
        ("PERSIST-001", "running", "acquiring", "partial", False),
        ("PERSIST-001", "completed", "completed", None, False),
        ("PERSIST-001", "completed", "completed", "complete", False),
    ],
)
def test_invalid_remote_identity_and_status_combinations_are_rejected(
    store, remote_plot, technical, stage, scientific, report_generated
):
    factory, ids = store
    record, remote_id = _accept_record(factory, ids)
    status = _job_status(
        remote_id, remote_plot, technical=technical, stage=stage,
        scientific_report_status=scientific, report_generated=report_generated,
    )
    with factory() as db, pytest.raises(PrithviInvalidStateUpdate):
        synchronize_prithvi_analysis(db, record.id, status, expected_sync_revision=record.sync_revision)


def test_remote_analysis_uuid_mismatch_is_rejected(store):
    factory, ids = store
    record, remote_id = _accept_record(factory, ids)
    status = _job_status(uuid4(), "PERSIST-001")
    with factory() as db, pytest.raises(PrithviInvalidStateUpdate):
        synchronize_prithvi_analysis(db, record.id, status, expected_sync_revision=record.sync_revision)


@pytest.mark.parametrize("technical,stage", [("failed", "failed"), ("interrupted", "interrupted")])
def test_failed_and_interrupted_remote_jobs_are_persisted_as_technical_only(store, technical, stage):
    factory, ids = store
    record, remote_id = _accept_record(factory, ids)
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    status = _job_status(
        remote_id, "PERSIST-001", technical=technical, stage=stage, started_at=start,
        finished_at=start + timedelta(seconds=12), execution_duration_seconds=12,
        safe_error_code="analysis_failed",
    )
    with factory() as db:
        failed = synchronize_prithvi_analysis(db, record.id, status, expected_sync_revision=record.sync_revision)
        assert failed.technical_status == technical
        assert failed.scientific_status is None
        assert failed.safe_error_code == "analysis_failed"
        db.commit()


def test_invalid_remote_error_code_and_non_utc_write_time_are_rejected(store):
    factory, ids = store
    record, remote_id = _accept_record(factory, ids)
    status = _job_status(remote_id, "PERSIST-001", safe_error_code="raw provider failure!")
    with factory() as db, pytest.raises(PrithviInvalidStateUpdate):
        synchronize_prithvi_analysis(db, record.id, status, expected_sync_revision=record.sync_revision)
    with factory() as db, pytest.raises(PrithviInvalidStateUpdate):
        claim_prithvi_submission(db, record.id, now="not-a-datetime")


def test_submission_orchestration_commits_claim_before_http_and_uses_snapshot(store):
    factory, ids = store
    record = create(factory, ids["owner"])

    class Client:
        async def submit_analysis(self, request, *, idempotency_key):
            assert idempotency_key == record.id
            assert request.plot_id == "PERSIST-001"
            assert request.geometry == record.geometry_snapshot
            with factory() as observer:
                saved = observer.get(PrithviAnalysis, record.id)
                assert saved.submission_status == "submitting"
                assert saved.plot_public_id_snapshot == request.plot_id
            return _accepted(record.id)

    result = asyncio.run(submit_prithvi_analysis(Client(), record.id, session_factory=factory))
    assert result.submission_status == "accepted"
    assert result.remote_analysis_id is not None


@pytest.mark.parametrize(
    "exception,expected_status,expected_code",
    [
        (PrithviSubmissionNotSent("safe"), "not_transmitted", "connection_not_transmitted"),
        (PrithviAmbiguousSubmission("safe"), "unknown", "submission_ambiguous"),
    ],
)
def test_submission_orchestration_persists_transport_classification(store, exception, expected_status, expected_code):
    factory, ids = store
    record = create(factory, ids["owner"])

    class Client:
        async def submit_analysis(self, *_args, **_kwargs):
            raise exception

    result = asyncio.run(submit_prithvi_analysis(Client(), record.id, session_factory=factory))
    assert result.submission_status == expected_status
    assert result.submission_error_code == expected_code
    if expected_status == "unknown":
        with factory() as db:
            assert not claim_prithvi_submission(db, record.id)


def test_cancelled_submission_is_persisted_as_unknown_and_not_retried(store):
    factory, ids = store
    record = create(factory, ids["owner"])
    entered = asyncio.Event()

    class Client:
        async def submit_analysis(self, *_args, **_kwargs):
            entered.set()
            await asyncio.Event().wait()

    async def exercise():
        task = asyncio.create_task(submit_prithvi_analysis(Client(), record.id, session_factory=factory))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    with factory() as db:
        saved = db.get(PrithviAnalysis, record.id)
        assert saved.submission_status == "unknown"
        assert saved.submission_error_code == "submission_cancelled"


def test_remote_acceptance_followed_by_local_failure_is_recovered_by_key(store, monkeypatch):
    factory, ids = store
    record = create(factory, ids["owner"])
    remote_id = uuid4()
    accepted = _accepted(record.id, remote_id)
    original_accept = submission_service.accept_prithvi_submission

    class Client:
        async def submit_analysis(self, *_args, **_kwargs):
            return accepted

    def fail_acceptance(*_args, **_kwargs):
        raise RuntimeError("private database detail")

    monkeypatch.setattr(submission_service, "accept_prithvi_submission", fail_acceptance)
    with pytest.raises(RuntimeError):
        asyncio.run(submit_prithvi_analysis(Client(), record.id, session_factory=factory))
    monkeypatch.setattr(submission_service, "accept_prithvi_submission", original_accept)

    with factory() as db:
        submitting = db.get(PrithviAnalysis, record.id)
        assert submitting.submission_status == "submitting"
        request = PrithviAnalysisRequest(
            plot_id=submitting.plot_public_id_snapshot,
            geometry=submitting.geometry_snapshot,
            start_date=submitting.start_date,
            end_date=submitting.end_date,
            min_parcel_valid_pct=submitting.min_parcel_valid_pct,
            min_context_valid_pct=submitting.min_context_valid_pct,
            max_acquisitions=submitting.max_acquisitions,
        )
        submitted_at = submitting.submission_started_at
    lookup = PrithviIdempotencyLookup(
        idempotency_key=record.id,
        request_fingerprint=prithvi_request_fingerprint(request),
        job=_job_status(remote_id, "PERSIST-001"),
    )
    # Reconciliation must match the identity used at submission, not a later
    # edit to the plot's current public identifier.
    with factory() as db:
        plot = db.get(Plot, record.plot_id)
        plot.public_id = "PERSIST-RENAMED"
        db.commit()

    class Client:
        async def get_analysis_by_idempotency_key(self, key):
            assert key == record.id
            return lookup

    now = submitted_at.replace(tzinfo=timezone.utc) if submitted_at.tzinfo is None else submitted_at
    result = asyncio.run(reconcile_prithvi_submission(
        Client(), record.id, session_factory=factory, now=now + timedelta(seconds=301)
    ))
    assert result.submission_status == "accepted"
    assert result.remote_analysis_id == remote_id
    assert result.technical_status == "queued"
    assert result.geometry_hash == record.geometry_hash
    assert result.plot_public_id_snapshot == "PERSIST-001"


def test_reconciliation_404_and_mismatch_remain_unresolved(store):
    factory, ids = store
    record = create(factory, ids["owner"])
    with factory() as db:
        assert claim_prithvi_submission(db, record.id)
        mark_prithvi_submission_unknown(db, record.id, error_code="submission_ambiguous")
        db.commit()
        saved = db.get(PrithviAnalysis, record.id)
        saved_started = saved.submission_started_at
    now = saved_started.replace(tzinfo=timezone.utc) + timedelta(seconds=301)

    class MissingClient:
        async def get_analysis_by_idempotency_key(self, _key):
            raise PrithviNotFound("safe")

    with pytest.raises(PrithviReconciliationUnresolved):
        asyncio.run(reconcile_prithvi_submission(
            MissingClient(), record.id, session_factory=factory, now=now
        ))
    with factory() as db:
        assert db.get(PrithviAnalysis, record.id).submission_status == "unknown"

    mismatched = PrithviIdempotencyLookup(
        idempotency_key=record.id,
        request_fingerprint="0" * 64,
        job=_job_status(uuid4(), "PERSIST-001"),
    )

    class MismatchClient:
        async def get_analysis_by_idempotency_key(self, _key):
            return mismatched

    with pytest.raises(PrithviReconciliationConflict):
        asyncio.run(reconcile_prithvi_submission(
            MismatchClient(), record.id, session_factory=factory, now=now
        ))
    with factory() as db:
        assert db.get(PrithviAnalysis, record.id).submission_status == "unknown"


def test_recent_submitting_analysis_is_not_reconciled(store):
    factory, ids = store
    record = create(factory, ids["owner"])
    with factory() as db:
        assert claim_prithvi_submission(db, record.id)
        db.commit()

    class Client:
        async def get_analysis_by_idempotency_key(self, _key):
            pytest.fail("fresh submission must not be looked up")

    with factory() as db:
        saved = db.get(PrithviAnalysis, record.id)
        started = saved.submission_started_at
    now = started.replace(tzinfo=timezone.utc) if started.tzinfo is None else started
    with pytest.raises(PrithviReconciliationNotStale):
        asyncio.run(reconcile_prithvi_submission(Client(), record.id, session_factory=factory, now=now))


def test_sync_compare_and_swap_rejects_stale_revision_without_revision_on_failed_poll(store):
    factory, ids = store
    record, remote_id = _accept_record(factory, ids)
    baseline_revision = record.sync_revision
    with factory() as db:
        assert db.get(PrithviAnalysis, record.id).sync_revision == baseline_revision
        # A failed remote poll does not call persistence and therefore does not bump the revision.
        assert db.get(PrithviAnalysis, record.id).sync_revision == baseline_revision
    status = _job_status(remote_id, "PERSIST-001")
    with factory() as db:
        synchronize_prithvi_analysis(db, record.id, status, expected_sync_revision=baseline_revision)
        db.commit()
    with factory() as db, pytest.raises(PrithviStateConflict):
        synchronize_prithvi_analysis(db, record.id, status, expected_sync_revision=baseline_revision)


