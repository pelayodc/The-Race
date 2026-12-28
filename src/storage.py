import contextlib
import json
import os
import threading
from copy import deepcopy
from datetime import datetime, timezone


STATE_TABLES = {
    "summoners": "summoners",
    "matchData": "match_data",
    "matchTimelineData": "match_timeline_data",
    "soloChallenges": "solo_challenges",
}
_MISSING = object()
_STATE_WRITE_LOCK = 1_953_650_546
_sqlite_write_lock = threading.RLock()


class StateConflictError(RuntimeError):
    """A concurrent writer changed the same part of the state."""


class StateSnapshot(dict):
    """A mutable view that retains the baseline used to merge subsequent writes."""

    def __init__(self, state):
        super().__init__(state)
        self.mark_saved()

    def mark_saved(self):
        self.original = deepcopy(dict(self))


def changed_keys(original, proposed):
    return (key for key in original.keys() | proposed.keys()
            if original.get(key, _MISSING) != proposed.get(key, _MISSING))


def merge_state_value(original, proposed, current):
    if current == original or current == proposed:
        return proposed
    if isinstance(proposed, dict) and isinstance(current, dict):
        if original is _MISSING:
            original = {}
        if isinstance(original, dict):
            merged = current.copy()
            for key in changed_keys(original, proposed):
                value = merge_state_value(
                    original.get(key, _MISSING), proposed.get(key, _MISSING), current.get(key, _MISSING)
                )
                if value is _MISSING:
                    merged.pop(key, None)
                else:
                    merged[key] = value
            return merged
    raise StateConflictError("The same state entry changed concurrently. Reload state before retrying.")


def _is_sqlite(url=None):
    target_url = url if url is not None else database_url()
    return bool(target_url and target_url.lower().startswith("sqlite"))


def _write_guard(url=None):
    return _sqlite_write_lock if _is_sqlite(url) else contextlib.nullcontext()


def _lock_state_writes(connection):
    if _is_sqlite(str(connection.engine.url)):
        return
    from sqlalchemy import func, select

    connection.execute(select(func.pg_advisory_xact_lock(_STATE_WRITE_LOCK)))


def _dialect_insert(connection):
    if _is_sqlite(str(connection.engine.url)):
        from sqlalchemy.dialects.sqlite import insert
        return insert
    from sqlalchemy.dialects.postgresql import insert
    return insert


def _ensure_sqlite_directory(url):
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    db_path = parsed.database
    if db_path and db_path != ":memory:":
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)


_engine = None
_engine_url = None
_metadata = None
_tables = None
_initialized = False


def database_enabled():
    return bool(database_url())


def database_url():
    return os.getenv("DATABASE_URL")


def auto_migrate_json():
    return os.getenv("AUTO_MIGRATE_JSON", "true").lower() not in ["0", "false", "no"]


def _sqlalchemy():
    try:
        import sqlalchemy as sa
        if _is_sqlite():
            json_type = sa.JSON
        else:
            from sqlalchemy.dialects.postgresql import JSONB as json_type
    except ImportError as error:
        raise RuntimeError("DATABASE_URL is configured but SQLAlchemy/psycopg dependencies are not installed.") from error
    return sa, json_type


def _ensure_engine():
    global _engine, _engine_url, _metadata, _tables
    current_url = database_url()
    if _engine is not None:
        return _engine, _metadata, _tables

    sa, json_type = _sqlalchemy()
    sqlite_mode = _is_sqlite(current_url)
    if sqlite_mode:
        _ensure_sqlite_directory(current_url)
        _engine = sa.create_engine(
            current_url,
            connect_args={"timeout": 10, "check_same_thread": False},
        )

        @sa.event.listens_for(_engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=10000")
            cursor.close()
    else:
        _engine = sa.create_engine(
            current_url, pool_pre_ping=True, pool_timeout=10,
            connect_args={"connect_timeout": 10, "options": "-c statement_timeout=30000 -c lock_timeout=5000"},
        )

    id_type = sa.Integer if sqlite_mode else sa.BigInteger
    _engine_url = current_url
    _metadata = sa.MetaData()
    _tables = {
        "solo_challenges": sa.Table(
            "solo_challenges", _metadata,
            sa.Column("guild_id", sa.Text, primary_key=True),
            sa.Column("data", json_type, nullable=False),
        ),
        "summoners": sa.Table(
            "summoners", _metadata,
            sa.Column("full_name", sa.Text, primary_key=True),
            sa.Column("data", json_type, nullable=False),
        ),
        "match_data": sa.Table(
            "match_data", _metadata,
            sa.Column("match_id", sa.Text, primary_key=True),
            sa.Column("data", json_type, nullable=False),
        ),
        "match_timeline_data": sa.Table(
            "match_timeline_data", _metadata,
            sa.Column("match_id", sa.Text, primary_key=True),
            sa.Column("data", json_type, nullable=False),
        ),
        "runtime_state": sa.Table(
            "runtime_state", _metadata,
            sa.Column("key", sa.Text, primary_key=True),
            sa.Column("value", json_type, nullable=False),
        ),
        "audit_events": sa.Table(
            "audit_events", _metadata,
            sa.Column("id", id_type, primary_key=True, autoincrement=True),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
            sa.Column("event", sa.Text, nullable=False),
            sa.Column("actor_id", sa.Text, nullable=False),
            sa.Column("actor_name", sa.Text, nullable=False),
            sa.Column("status", sa.Text, nullable=False),
            sa.Column("summary", sa.Text, nullable=False),
            sa.Column("details", json_type, nullable=False),
        ),
    }
    return _engine, _metadata, _tables


def initialize_storage(json_file_path=None):
    global _initialized
    if not database_enabled() or _initialized:
        return

    engine, metadata, tables = _ensure_engine()
    metadata.create_all(engine)
    migrate_json_if_needed(json_file_path)
    _initialized = True


def _database_has_state(connection, tables):
    for table_name in ["summoners", "match_data", "match_timeline_data", "solo_challenges"]:
        table = tables[table_name]
        if connection.execute(table.select().limit(1)).first() is not None:
            return True
    return False


def migrate_json_if_needed(json_file_path=None):
    if not database_enabled() or not auto_migrate_json() or not json_file_path:
        return False
    if not os.path.exists(json_file_path):
        print(f"Skipping JSON migration because legacy state file was not found at {json_file_path}.")
        return False

    try:
        with open(json_file_path, "r", encoding="utf-8") as file:
            state = json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        print(f"Could not migrate JSON state from {json_file_path}: {error}")
        return False

    engine, _, tables = _ensure_engine()
    with _write_guard(), engine.begin() as connection:
        _lock_state_writes(connection)
        if _database_has_state(connection, tables):
            _insert_audit_event(connection, tables, "storage_json_migration_skipped", "info", "JSON migration skipped because database already contains state.", {})
            return False
        _replace_state(connection, tables, state)
        _insert_audit_event(connection, tables, "storage_json_migration_completed", "success", f"Imported legacy JSON state from {json_file_path}.", {"jsonFile": json_file_path})
    return True


def _insert_audit_event(connection, tables, event, status, summary, details, actor_id="system", actor_name="system", timestamp=None):
    connection.execute(tables["audit_events"].insert().values(
        timestamp=timestamp or datetime.now(timezone.utc),
        event=event,
        actor_id=str(actor_id),
        actor_name=str(actor_name),
        status=status,
        summary=summary,
        details=details or {},
    ))


def load_state(json_file_path=None):
    initialize_storage(json_file_path)
    engine, metadata, tables = _ensure_engine()
    state = {}
    conn_context = engine.connect() if _is_sqlite() else engine.connect().execution_options(isolation_level="REPEATABLE READ")
    with conn_context as connection:
        state["summoners"] = {
            row.full_name: row.data
            for row in connection.execute(tables["summoners"].select())
        }
        state["matchData"] = {
            row.match_id: row.data
            for row in connection.execute(tables["match_data"].select())
        }
        state["matchTimelineData"] = {
            row.match_id: row.data
            for row in connection.execute(tables["match_timeline_data"].select())
        }
        for row in connection.execute(tables["runtime_state"].select()):
            state[row.key] = row.value
    return StateSnapshot(state)


def update_runtime_value(key, default, change):
    """Mutate one runtime value without replacing unrelated state snapshots."""
    initialize_storage()
    engine, _, tables = _ensure_engine()
    table = tables["runtime_state"]
    with _write_guard(), engine.begin() as connection:
        _lock_state_writes(connection)
        insert = _dialect_insert(connection)
        connection.execute(insert(table).values(key=key, value=default).on_conflict_do_nothing())
        select_stmt = table.select().where(table.c.key == key)
        if not _is_sqlite(str(connection.engine.url)):
            select_stmt = select_stmt.with_for_update()
        value = connection.execute(select_stmt).one().value
        if isinstance(value, (dict, list)):
            value = deepcopy(value)
        result = change(value)
        connection.execute(table.update().where(table.c.key == key).values(value=value))
    return result


def save_state(state):
    initialize_storage()
    engine, _, tables = _ensure_engine()
    if isinstance(state, StateSnapshot):
        _save_state_changes(engine, tables, state)
        return
    with _write_guard(), engine.begin() as connection:
        _lock_state_writes(connection)
        _replace_state(connection, tables, state or {})


def _replace_state(connection, tables, state):
    insert = _dialect_insert(connection)

    for section, table_name in STATE_TABLES.items():
        if section == "soloChallenges":
            continue
        table = tables[table_name]
        key_column, value_column = table.columns
        connection.execute(table.delete())
        entries = state.get(section) or {}
        if entries:
            connection.execute(table.insert(), [{key_column.key: key, value_column.key: value}
                                                for key, value in entries.items()])
    runtime_table = tables["runtime_state"]
    connection.execute(runtime_table.delete())
    runtime_rows = [{"key": key, "value": value} for key, value in state.items() if key not in STATE_TABLES]
    if runtime_rows:
        connection.execute(runtime_table.insert(), runtime_rows)
    table = tables["solo_challenges"]
    for guild_id, document in (state.get("soloChallenges") or {}).items():
        statement = insert(table).values(guild_id=str(guild_id), data=document)
        connection.execute(statement.on_conflict_do_update(index_elements=[table.c.guild_id], set_={"data": statement.excluded.data}))


def _save_state_changes(engine, tables, state):
    with _write_guard(), engine.begin() as connection:
        _lock_state_writes(connection)
        insert = _dialect_insert(connection)
        sections = [
            (tables[table_name], state.original.get(key) or {}, state.get(key) or {})
            for key, table_name in STATE_TABLES.items()
        ]
        sections.append((
            tables["runtime_state"],
            {key: value for key, value in state.original.items() if key not in STATE_TABLES},
            {key: value for key, value in state.items() if key not in STATE_TABLES},
        ))
        for table, original, proposed in sections:
            key_column, value_column = table.columns
            for key in changed_keys(original, proposed):
                row = connection.execute(table.select().where(key_column == key)).first()
                current = row[1] if row is not None else _MISSING
                value = merge_state_value(original.get(key, _MISSING), proposed.get(key, _MISSING), current)
                if value is _MISSING:
                    connection.execute(table.delete().where(key_column == key))
                elif row is None:
                    connection.execute(insert(table).values({key_column: key, value_column: value}))
                elif value != current:
                    connection.execute(table.update().where(key_column == key).values({value_column: value}))
    state.mark_saved()


def export_state(json_file_path=None):
    if database_enabled():
        state = dict(load_state(json_file_path))
        engine, _, tables = _ensure_engine()
        with engine.connect() as connection:
            challenges = {row.guild_id: row.data for row in connection.execute(tables["solo_challenges"].select())}
        if challenges:
            state["soloChallenges"] = challenges
        return state
    if not json_file_path or not os.path.exists(json_file_path):
        return None
    with open(json_file_path, "r", encoding="utf-8") as file:
        return json.load(file)


def log_audit_event(entry):
    initialize_storage()
    engine, metadata, tables = _ensure_engine()
    timestamp = entry.get("timestamp")
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    with engine.begin() as connection:
        _insert_audit_event(
            connection,
            tables,
            entry.get("event", ""),
            entry.get("status", "info"),
            entry.get("summary", ""),
            entry.get("details", {}),
            entry.get("actorId", "system"),
            entry.get("actorName", "system"),
            timestamp,
        )


def read_audit_events_from_db(limit=None, status=None, event_contains=None):
    initialize_storage()
    sa, JSONB = _sqlalchemy()
    engine, metadata, tables = _ensure_engine()
    query = tables["audit_events"].select().order_by(tables["audit_events"].c.id)
    if status is not None:
        query = query.where(tables["audit_events"].c.status == status)
    if event_contains is not None:
        query = query.where(tables["audit_events"].c.event.ilike(f"%{event_contains}%"))
    if limit is not None:
        query = query.order_by(None).order_by(tables["audit_events"].c.id.desc()).limit(limit)
    with engine.begin() as connection:
        rows = list(connection.execute(query))
    if limit is not None:
        rows.reverse()
    return [
        {
            "timestamp": row.timestamp.isoformat(),
            "event": row.event,
            "actorId": row.actor_id,
            "actorName": row.actor_name,
            "status": row.status,
            "summary": row.summary,
            "details": row.details,
        }
        for row in rows
    ]
