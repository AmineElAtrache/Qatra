from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateIndex, CreateTable

from app.core.database import Base
from app.domain.models import Farmer, Plot, PrithviAnalysis


@pytest.fixture
def store():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1

    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as db:
        farmer = Farmer(email="model-owner@example.test", password_hash="unused")
        db.add(farmer)
        db.flush()
        plot = Plot(public_id="MODEL-1", owner_id=farmer.id)
        db.add(plot)
        db.commit()
        ids = (farmer.id, plot.id)

    yield factory, ids
    engine.dispose()


def make_analysis(ids, **overrides):
    requester_id, plot_id = ids
    values = {
        "plot_id": plot_id,
        "plot_public_id_snapshot": "MODEL-1",
        "requester_id": requester_id,
        "geometry_snapshot": {
            "type": "Feature",
            "properties": {},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[-7.0, 33.0], [-7.0, 34.0], [-6.0, 34.0], [-7.0, 33.0]]],
            },
        },
        "geometry_hash": "a" * 64,
        "start_date": date(2026, 1, 1),
        "end_date": date(2026, 2, 1),
    }
    values.update(overrides)
    return PrithviAnalysis(**values)


def save(factory, record):
    with factory() as db:
        db.add(record)
        db.commit()
        db.refresh(record)
    return record


def assert_integrity_error(factory, record):
    with factory() as db:
        db.add(record)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def accepted_values(remote_id=None, **overrides):
    values = {
        "submission_status": "accepted",
        "remote_analysis_id": remote_id or uuid4(),
        "technical_status": "queued",
    }
    values.update(overrides)
    return values


def test_model_is_registered_with_expected_schema_and_named_objects():
    assert Base.metadata.tables["prithvi_analyses"] is PrithviAnalysis.__table__
    columns = PrithviAnalysis.__table__.c
    expected = {
        "id", "plot_id", "requester_id", "remote_analysis_id", "geometry_snapshot", "geometry_hash",
        "plot_public_id_snapshot",
        "start_date", "end_date", "min_parcel_valid_pct", "min_context_valid_pct", "max_acquisitions",
        "submission_status", "submission_error_code", "technical_status", "current_stage",
        "scientific_status", "safe_error_code", "missing_data_reasons", "provider_search_truncated",
        "acquisition_selection_truncated", "report_generated", "remote_execution_duration_seconds",
        "created_at", "updated_at", "submission_started_at", "submitted_at", "remote_created_at",
        "started_at", "finished_at", "last_synced_at", "sync_revision",
    }
    assert set(columns.keys()) == expected
    assert len(columns) == 32
    assert columns["id"].primary_key
    assert not columns["geometry_snapshot"].nullable
    assert not columns["geometry_hash"].nullable
    assert columns["remote_analysis_id"].nullable
    assert columns["submission_error_code"].nullable
    assert columns["missing_data_reasons"].nullable
    assert columns["created_at"].type.timezone
    assert columns["updated_at"].type.timezone
    assert len(columns["plot_id"].foreign_keys) == 1
    assert len(columns["requester_id"].foreign_keys) == 1
    plot_fk = next(iter(columns["plot_id"].foreign_keys))
    requester_fk = next(iter(columns["requester_id"].foreign_keys))
    assert sum(len(column.foreign_keys) for column in columns) == 2
    assert plot_fk.ondelete == "RESTRICT"
    assert plot_fk.target_fullname == "plots.id"
    assert requester_fk.ondelete == "RESTRICT"
    assert requester_fk.target_fullname == "farmers.id"

    checks = {constraint.name for constraint in PrithviAnalysis.__table__.constraints
              if constraint.__class__.__name__ == "CheckConstraint"}
    assert len(checks) == 18
    assert checks == {
        "ck_prithvi_analyses_submission_status",
        "ck_prithvi_analyses_technical_status",
        "ck_prithvi_analyses_current_stage",
        "ck_prithvi_analyses_scientific_status",
        "ck_prithvi_analyses_date_order",
        "ck_prithvi_analyses_parcel_valid_pct",
        "ck_prithvi_analyses_context_valid_pct",
        "ck_prithvi_analyses_max_acquisitions",
        "ck_prithvi_analyses_geometry_hash_length",
        "ck_prithvi_analyses_sync_revision",
        "ck_prithvi_analyses_remote_duration_nonnegative",
        "ck_prithvi_analyses_submission_remote_id",
        "ck_prithvi_analyses_accepted_has_technical_status",
        "ck_prithvi_analyses_technical_requires_acceptance",
        "ck_prithvi_analyses_stage_requires_technical_status",
        "ck_prithvi_analyses_scientific_requires_completion",
        "ck_prithvi_analyses_submission_timestamp_order",
        "ck_prithvi_analyses_remote_timestamp_order",
    }
    uniques = {constraint.name for constraint in PrithviAnalysis.__table__.constraints
               if constraint.__class__.__name__ == "UniqueConstraint"}
    assert uniques == {"uq_prithvi_analyses_remote_analysis_id"}
    index_names = {index.name for index in PrithviAnalysis.__table__.indexes}
    expected_indexes = {
        "ix_prithvi_analyses_plot_history",
        "ix_prithvi_analyses_requester_history",
        "ix_prithvi_analyses_submission_recovery",
        "ix_prithvi_analyses_remote_sync",
    }
    assert len(index_names) == 4
    assert index_names == expected_indexes

    before = (
        tuple(sorted(checks)), tuple(sorted(uniques)), tuple(sorted(index_names)),
        len(columns["plot_id"].foreign_keys), len(columns["requester_id"].foreign_keys),
    )
    # Repeat inspection to ensure these assertions do not consume/mutate metadata.
    _ = {constraint.name for constraint in PrithviAnalysis.__table__.constraints}
    after = (
        tuple(sorted(c.name for c in PrithviAnalysis.__table__.constraints
                     if c.__class__.__name__ == "CheckConstraint")),
        tuple(sorted(c.name for c in PrithviAnalysis.__table__.constraints
                     if c.__class__.__name__ == "UniqueConstraint")),
        tuple(sorted(index.name for index in PrithviAnalysis.__table__.indexes)),
        len(columns["plot_id"].foreign_keys), len(columns["requester_id"].foreign_keys),
    )
    assert after == before


def test_sqlite_and_postgresql_ddl_compile_without_database_connection():
    table = PrithviAnalysis.__table__
    sqlite_sql = str(CreateTable(table).compile(dialect=create_engine("sqlite://").dialect))
    postgres_sql = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert "CREATE TABLE prithvi_analyses" in sqlite_sql
    assert "CREATE TABLE prithvi_analyses" in postgres_sql
    assert "UUID" in postgres_sql
    assert "FOREIGN KEY(plot_id) REFERENCES plots (id) ON DELETE RESTRICT" in postgres_sql
    assert "FOREIGN KEY(requester_id) REFERENCES farmers (id) ON DELETE RESTRICT" in postgres_sql
    assert "FOREIGN KEY(plot_id) REFERENCES plots (id) ON DELETE RESTRICT" in sqlite_sql
    assert "FOREIGN KEY(requester_id) REFERENCES farmers (id) ON DELETE RESTRICT" in sqlite_sql
    check_names = {
        constraint.name for constraint in table.constraints
        if constraint.__class__.__name__ == "CheckConstraint"
    }
    for name in check_names:
        assert f"CONSTRAINT {name} CHECK" in sqlite_sql
        assert f"CONSTRAINT {name} CHECK" in postgres_sql
    assert "CONSTRAINT uq_prithvi_analyses_remote_analysis_id UNIQUE (remote_analysis_id)" in sqlite_sql
    assert "CONSTRAINT uq_prithvi_analyses_remote_analysis_id UNIQUE (remote_analysis_id)" in postgres_sql

    expected_index_sql = {
        "ix_prithvi_analyses_plot_history": "(plot_id, created_at DESC, id DESC)",
        "ix_prithvi_analyses_requester_history": "(requester_id, created_at DESC, id DESC)",
        "ix_prithvi_analyses_submission_recovery": "(submission_status, created_at)",
        "ix_prithvi_analyses_remote_sync": "(technical_status, last_synced_at)",
    }
    for index in table.indexes:
        assert len(index.expressions) == len(expected_index_sql[index.name].strip("()").split(", "))
        for dialect in (postgresql.dialect(), create_engine("sqlite://").dialect):
            ddl = str(CreateIndex(index).compile(dialect=dialect))
            assert "CREATE INDEX" in ddl
            assert expected_index_sql[index.name] in ddl


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"submission_status": "submitting"},
        {"submission_status": "not_transmitted", "submission_error_code": "connect_failed"},
        {"submission_status": "rejected", "submission_error_code": "queue_full"},
        {"submission_status": "unknown", "submission_error_code": "submission_ambiguous"},
        accepted_values(),
        accepted_values(current_stage=None, remote_created_at=None, report_generated=None),
        accepted_values(technical_status="running", current_stage="analyzing"),
        accepted_values(technical_status="completed", current_stage="completed", scientific_status="complete"),
        accepted_values(technical_status="completed", current_stage="completed", scientific_status="partial"),
        accepted_values(
            technical_status="completed", current_stage="completed", scientific_status="unavailable",
            report_generated=False,
        ),
        accepted_values(technical_status="failed", current_stage="failed", safe_error_code="analysis_failed"),
        accepted_values(technical_status="interrupted", current_stage="interrupted", safe_error_code="service_restarted"),
    ],
)
def test_valid_submission_and_remote_lifecycle_records_persist(store, overrides):
    factory, ids = store
    record = save(factory, make_analysis(ids, **overrides))
    assert isinstance(record.id, UUID)
    if "id" not in overrides:
        assert record.id.version == 4
    assert record.min_parcel_valid_pct == 90
    assert record.min_context_valid_pct == 90
    assert record.max_acquisitions == 20
    assert record.created_at is not None
    assert record.updated_at is not None


def test_duplicate_local_and_remote_uuids_are_rejected_but_remote_nulls_are_allowed(store):
    factory, ids = store
    local_id = uuid4()
    save(factory, make_analysis(ids, id=local_id))
    assert_integrity_error(factory, make_analysis(ids, id=local_id))

    save(factory, make_analysis(ids))
    save(factory, make_analysis(ids))
    remote_id = uuid4()
    save(factory, make_analysis(ids, **accepted_values(remote_id)))
    assert_integrity_error(factory, make_analysis(ids, **accepted_values(remote_id)))


@pytest.mark.parametrize(
    "overrides",
    [
        {"plot_id": 999999},
        {"requester_id": 999999},
    ],
)
def test_missing_foreign_keys_are_rejected(store, overrides):
    factory, ids = store
    assert_integrity_error(factory, make_analysis(ids, **overrides))


def test_plot_deletion_is_restricted(store):
    factory, ids = store
    save(factory, make_analysis(ids))
    with factory() as db:
        plot = db.get(Plot, ids[1])
        db.delete(plot)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_requester_delete_restriction_is_caused_by_prithvi_foreign_key(store):
    factory, ids = store
    with factory() as db:
        requester = Farmer(email="analysis-only-requester@example.test", password_hash="unused")
        db.add(requester)
        db.commit()
        requester_id = requester.id

    save(factory, make_analysis(ids, requester_id=requester_id))
    with factory() as db:
        requester = db.get(Farmer, requester_id)
        db.delete(requester)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    with factory() as db:
        analysis = db.scalar(
            select(PrithviAnalysis).where(PrithviAnalysis.requester_id == requester_id)
        )
        db.delete(analysis)
        db.commit()
        requester = db.get(Farmer, requester_id)
        db.delete(requester)
        db.commit()
        assert db.get(Farmer, requester_id) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"min_parcel_valid_pct": 100, "min_context_valid_pct": 100, "max_acquisitions": 2},
        {"min_parcel_valid_pct": 0.000001, "min_context_valid_pct": 0.000001, "max_acquisitions": 40},
    ],
)
def test_quality_and_acquisition_boundaries_are_valid(store, overrides):
    factory, ids = store
    record = save(factory, make_analysis(ids, **overrides))
    assert record.min_parcel_valid_pct == overrides["min_parcel_valid_pct"]
    assert record.min_context_valid_pct == overrides["min_context_valid_pct"]
    assert record.max_acquisitions == overrides["max_acquisitions"]


def test_default_submission_status_and_sync_revision(store):
    factory, ids = store
    record = save(factory, make_analysis(ids))
    assert record.submission_status == "pending"
    assert record.sync_revision == 0


def test_populated_remote_metadata_persists(store):
    factory, ids = store
    remote_created = datetime(2026, 4, 1, 10, 0, tzinfo=timezone.utc)
    remote_started = datetime(2026, 4, 1, 10, 1, tzinfo=timezone.utc)
    remote_finished = datetime(2026, 4, 1, 10, 2, tzinfo=timezone.utc)
    record = save(
        factory,
        make_analysis(
            ids,
            **accepted_values(
                technical_status="completed",
                current_stage="completed",
                scientific_status="partial",
                safe_error_code="partial_acquisition_window",
                missing_data_reasons=["limited_scene_coverage"],
                provider_search_truncated=True,
                acquisition_selection_truncated=False,
                report_generated=True,
                remote_execution_duration_seconds=61.25,
                remote_created_at=remote_created,
                started_at=remote_started,
                finished_at=remote_finished,
                last_synced_at=datetime(2026, 4, 1, 10, 3, tzinfo=timezone.utc),
                sync_revision=3,
            ),
        ),
    )
    with factory() as db:
        loaded = db.get(PrithviAnalysis, record.id)
        assert loaded.technical_status == "completed"
        assert loaded.current_stage == "completed"
        assert loaded.scientific_status == "partial"
        assert loaded.safe_error_code == "partial_acquisition_window"
        assert loaded.missing_data_reasons == ["limited_scene_coverage"]
        assert loaded.provider_search_truncated is True
        assert loaded.acquisition_selection_truncated is False
        assert loaded.report_generated is True
        assert loaded.remote_execution_duration_seconds == 61.25
        assert loaded.sync_revision == 3


@pytest.mark.parametrize(
    "overrides",
    [
        {"start_date": date(2026, 2, 2), "end_date": date(2026, 2, 1)},
        {"min_parcel_valid_pct": 0},
        {"min_parcel_valid_pct": 100.01},
        {"min_context_valid_pct": 0},
        {"min_context_valid_pct": 101},
        {"max_acquisitions": 1},
        {"max_acquisitions": 41},
        {"geometry_hash": "a" * 63},
        {"geometry_hash": "a" * 65},
        {"sync_revision": -1},
        {"remote_execution_duration_seconds": -0.001},
        {"submission_status": "queued"},
        {"technical_status": "waiting"},
        {"current_stage": "downloading"},
        {"scientific_status": "unknown"},
        {"submission_status": "accepted"},
        {"remote_analysis_id": uuid4()},
        {"submission_status": "accepted", "remote_analysis_id": uuid4()},
        {"technical_status": "queued"},
        {"current_stage": "queued"},
        {"scientific_status": "complete"},
        accepted_values(technical_status="queued", scientific_status="partial"),
        accepted_values(technical_status="running", scientific_status="complete"),
        accepted_values(technical_status="failed", scientific_status="unavailable"),
        accepted_values(technical_status="interrupted", scientific_status="complete"),
    ],
)
def test_database_rejects_invalid_values_and_nullable_state_combinations(store, overrides):
    factory, ids = store
    assert_integrity_error(factory, make_analysis(ids, **overrides))


@pytest.mark.parametrize(
    "overrides",
    [
        {"submission_started_at": datetime(2026, 1, 2, tzinfo=timezone.utc),
         "submitted_at": datetime(2026, 1, 1, tzinfo=timezone.utc)},
        {"started_at": datetime(2026, 1, 2, tzinfo=timezone.utc),
         "finished_at": datetime(2026, 1, 1, tzinfo=timezone.utc)},
    ],
)
def test_database_rejects_invalid_timestamp_order(store, overrides):
    factory, ids = store
    assert_integrity_error(factory, make_analysis(ids, **overrides))


def test_json_dates_nullable_metadata_and_uuid_round_trip_across_sessions(store):
    factory, ids = store
    geometry = {
        "type": "Feature", "properties": {"source": "test"},
        "geometry": {
            "type": "MultiPolygon",
            "coordinates": [
                [
                    [[0, 0], [4, 0], [4, 4], [0, 0]],
                    [[1, 1], [2, 1], [1, 2], [1, 1]],
                ],
                [[[10, 10], [11, 10], [10, 11], [10, 10]]],
            ],
        },
    }
    analysis_id = uuid4()
    remote_id = uuid4()
    saved = save(
        factory,
        make_analysis(
            ids, id=analysis_id, geometry_snapshot=geometry,
            start_date=date(2026, 3, 1), end_date=date(2026, 3, 31),
            missing_data_reasons=None, **accepted_values(remote_id),
        ),
    )
    with factory() as db:
        loaded = db.get(PrithviAnalysis, analysis_id)
        assert loaded.id == analysis_id
        assert loaded.remote_analysis_id == remote_id
        assert loaded.geometry_snapshot == geometry
        assert loaded.start_date == date(2026, 3, 1)
        assert loaded.end_date == date(2026, 3, 31)
        assert loaded.missing_data_reasons is None
        assert loaded.current_stage is None
        assert loaded.remote_created_at is None
        assert loaded.report_generated is None
        assert loaded.plot.id == ids[1]
        assert loaded.requester.id == ids[0]
    assert saved.id == analysis_id


def test_required_geometry_python_none_is_sql_null_and_rejected(store):
    factory, ids = store
    assert_integrity_error(factory, make_analysis(ids, geometry_snapshot=None))


def test_history_order_is_stable_by_created_at_then_uuid(store):
    factory, ids = store
    created = datetime(2026, 5, 1, tzinfo=timezone.utc)
    ids_to_save = sorted([uuid4(), uuid4(), uuid4()])
    for analysis_id in ids_to_save:
        save(factory, make_analysis(ids, id=analysis_id, created_at=created))
    with factory() as db:
        results = db.scalars(
            select(PrithviAnalysis)
            .where(PrithviAnalysis.plot_id == ids[1])
            .order_by(PrithviAnalysis.created_at.desc(), PrithviAnalysis.id.desc())
        ).all()
        assert [item.id for item in results] == list(reversed(ids_to_save))


