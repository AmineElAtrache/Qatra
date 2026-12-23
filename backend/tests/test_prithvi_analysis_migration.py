from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
import re

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.domain.models import PrithviAnalysis


BACKEND_ROOT = Path(__file__).resolve().parents[1]
VERSIONS_DIR = BACKEND_ROOT / "alembic" / "versions"
MIGRATION_PATH = VERSIONS_DIR / "0007_prithvi_analyses.py"


def load_migration():
    spec = spec_from_file_location("phase_2_3_3_prithvi_migration", MIGRATION_PATH)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def capture_operations(function, dialect_name="postgresql"):
    output = StringIO()
    context = MigrationContext.configure(
        dialect_name=dialect_name,
        opts={"as_sql": True, "output_buffer": output},
    )
    with Operations.context(context):
        function()
    return output.getvalue()


def normalize_sql(sql):
    return re.sub(r"\s+", " ", sql).strip().rstrip(";")


def create_table_statement(sql):
    match = re.search(
        r"CREATE TABLE prithvi_analyses \(.*?^\);?$",
        sql,
        flags=re.DOTALL | re.MULTILINE,
    )
    assert match is not None
    return match.group(0)


def table_definition_lines(sql):
    body = create_table_statement(sql)
    inside = body[body.index("(") + 1:body.rfind(")")]
    return {
        normalize_sql(line.strip().rstrip(","))
        for line in inside.splitlines()
        if line.strip()
    }


def test_revision_identifier_parent_and_graph_have_one_head():
    migration = load_migration()
    assert migration.revision == "0007_prithvi_analyses"
    assert migration.down_revision == "0006_ask_metrics"

    config = Config()
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == ["0009_satellite_explanations"]
    revision = script.get_revision("0007_prithvi_analyses")
    assert revision.down_revision == "0006_ask_metrics"
    telegram_revision = script.get_revision("0008_telegram_account_linking")
    satellite_revision = script.get_revision("0009_satellite_explanations")
    assert telegram_revision.down_revision == revision.revision
    assert satellite_revision.down_revision == telegram_revision.revision
    revisions = list(script.walk_revisions())
    revision_ids = [item.revision for item in revisions]
    assert len(revision_ids) == len(set(revision_ids))
    assert "0006_ask_metrics" in revision_ids


def test_upgrade_table_ddl_matches_registered_model_postgresql():
    migration = load_migration()
    sql = capture_operations(migration.upgrade)
    model_sql = str(CreateTable(PrithviAnalysis.__table__).compile(dialect=postgresql.dialect()))
    assert table_definition_lines(sql) == table_definition_lines(model_sql)
    assert "CREATE TABLE prithvi_analyses" in sql
    assert sql.count("CREATE INDEX") == 4
    assert sql.count("CREATE TABLE") == 1
    assert "CREATE TABLE farmers" not in sql
    assert "CREATE TABLE plots" not in sql


def test_upgrade_contains_exact_model_indexes_in_both_offline_dialects():
    migration = load_migration()
    expected = {
        "ix_prithvi_analyses_plot_history": "(plot_id, created_at DESC, id DESC)",
        "ix_prithvi_analyses_requester_history": "(requester_id, created_at DESC, id DESC)",
        "ix_prithvi_analyses_submission_recovery": "(submission_status, created_at)",
        "ix_prithvi_analyses_remote_sync": "(technical_status, last_synced_at)",
    }
    for dialect in ("postgresql", "sqlite"):
        sql = capture_operations(migration.upgrade, dialect_name=dialect)
        for index_name, columns in expected.items():
            assert f"CREATE INDEX {index_name} ON prithvi_analyses {columns}" in sql
        assert sql.count("CREATE INDEX") == 4

    model_indexes = {index.name: str(CreateIndex(index).compile(dialect=postgresql.dialect()))
                     for index in PrithviAnalysis.__table__.indexes}
    for index_name, columns in expected.items():
        assert f"CREATE INDEX {index_name} ON prithvi_analyses {columns}" == model_indexes[index_name]


def test_migration_preserves_application_and_server_default_semantics():
    migration = load_migration()
    sql = capture_operations(migration.upgrade)
    model_columns = PrithviAnalysis.__table__.c

    assert model_columns["id"].default.arg.__name__ == "uuid4"
    assert model_columns["min_parcel_valid_pct"].default.arg == 90
    assert model_columns["min_context_valid_pct"].default.arg == 90
    assert model_columns["max_acquisitions"].default.arg == 20
    assert model_columns["submission_status"].default.arg == "pending"
    assert model_columns["sync_revision"].default.arg == 0
    assert model_columns["created_at"].server_default is not None
    assert model_columns["updated_at"].server_default is not None
    assert model_columns["sync_revision"].server_default.arg == "0"
    assert model_columns["updated_at"].onupdate is not None

    create_sql = create_table_statement(sql)
    for column_name in (
        "id", "min_parcel_valid_pct", "min_context_valid_pct", "max_acquisitions", "submission_status",
    ):
        line = next(line for line in create_sql.splitlines() if line.lstrip().startswith(f"{column_name} "))
        assert "DEFAULT" not in line
    assert "created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL" in create_sql
    assert "updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL" in create_sql
    assert "sync_revision INTEGER DEFAULT '0' NOT NULL" in create_sql
    # The migration contains no trigger. SQLAlchemy's onupdate expression is ORM-generated only.
    assert "TRIGGER" not in sql.upper()


def test_downgrade_drops_only_four_indexes_and_the_new_table():
    migration = load_migration()
    sql = capture_operations(migration.downgrade)
    assert sql.count("DROP INDEX") == 4
    assert sql.count("DROP TABLE") == 1
    assert "DROP INDEX ix_prithvi_analyses_remote_sync" in sql
    assert "DROP INDEX ix_prithvi_analyses_submission_recovery" in sql
    assert "DROP INDEX ix_prithvi_analyses_requester_history" in sql
    assert "DROP INDEX ix_prithvi_analyses_plot_history" in sql
    assert "DROP TABLE prithvi_analyses" in sql
    for unrelated in ("farmers", "plots", "recommendations", "messages", "ask_turns", "ask_metrics"):
        assert f"DROP TABLE {unrelated}" not in sql
    assert "CASCADE" not in sql.upper()


def test_migration_column_inventory_and_nullable_remote_uuid_match_model():
    migration = load_migration()
    sql = create_table_statement(capture_operations(migration.upgrade))
    expected_columns = set(PrithviAnalysis.__table__.c.keys())
    assert len(expected_columns) == 32
    definitions = table_definition_lines(sql)
    migration_columns = {
        definition.split(" ", 1)[0]
        for definition in definitions
        if not definition.startswith(("CONSTRAINT ", "FOREIGN KEY(", "PRIMARY KEY"))
    }
    assert migration_columns == expected_columns
    assert PrithviAnalysis.__table__.c["remote_analysis_id"].nullable
    assert "remote_analysis_id UUID" in sql
    assert "UNIQUE (remote_analysis_id)" in sql
    assert "FOREIGN KEY(plot_id) REFERENCES plots (id) ON DELETE RESTRICT" in sql
    assert "FOREIGN KEY(requester_id) REFERENCES farmers (id) ON DELETE RESTRICT" in sql
