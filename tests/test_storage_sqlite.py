import json

import pytest

from conftest import reset_storage_module


@pytest.fixture
def sqlite_storage(tmp_path, monkeypatch):
    db_path = tmp_path / "nested" / "therace.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("AUTO_MIGRATE_JSON", "true")
    storage = reset_storage_module()
    yield storage, db_path
    reset_storage_module()


def test_sqlite_creates_directory_and_round_trips_state(sqlite_storage):
    storage, db_path = sqlite_storage
    state = {
        "botLanguage": "es",
        "summoners": {"Alpha#EUW": {"score": 500, "tier": "GOLD", "rank": "I"}},
        "matchData": {"EUW1_1": {"info": {"gameDuration": 1800}}},
        "matchTimelineData": {"EUW1_1": {"info": {"frames": []}}},
        "soloChallenges": {"123": {"status": "active"}},
    }

    storage.save_state(state)
    assert db_path.exists()

    loaded = storage.load_state()
    assert loaded["botLanguage"] == "es"
    assert loaded["summoners"]["Alpha#EUW"]["score"] == 500
    assert loaded["matchData"]["EUW1_1"]["info"]["gameDuration"] == 1800
    assert loaded["matchTimelineData"]["EUW1_1"]["info"]["frames"] == []

    exported = storage.export_state()
    assert exported["soloChallenges"]["123"]["status"] == "active"


def test_sqlite_snapshot_merge_and_conflict_detection(sqlite_storage):
    storage, _ = sqlite_storage
    storage.save_state({
        "botLanguage": "en",
        "summoners": {"A#EUW": {"score": 100}, "B#EUW": {"score": 200}},
        "runtime": 10,
    })

    snap1 = storage.load_state()
    snap2 = storage.load_state()

    # Non-overlapping edits merge cleanly
    snap1["summoners"]["A#EUW"]["score"] = 150
    storage.save_state(snap1)

    snap2["summoners"]["B#EUW"]["score"] = 250
    snap2["runtime"] = 20
    storage.save_state(snap2)

    final = storage.load_state()
    assert final["summoners"]["A#EUW"]["score"] == 150
    assert final["summoners"]["B#EUW"]["score"] == 250
    assert final["runtime"] == 20

    # Overlapping conflicting edit raises StateConflictError
    conflict_a = storage.load_state()
    conflict_b = storage.load_state()
    conflict_a["botLanguage"] = "fr"
    storage.save_state(conflict_a)
    conflict_b["botLanguage"] = "es"
    with pytest.raises(storage.StateConflictError):
        storage.save_state(conflict_b)


def test_sqlite_update_runtime_value_and_delete_key(sqlite_storage):
    storage, _ = sqlite_storage
    storage.save_state({"botLanguage": "en", "summoners": {"Keep#EUW": {"score": 1}}})

    result = storage.update_runtime_value(
        "soloQueueSubscriptions",
        {},
        lambda value: value.setdefault("10", []).append("20") or value,
    )
    assert result == {"10": ["20"]}
    assert storage.load_state()["soloQueueSubscriptions"] == {"10": ["20"]}

    snap = storage.load_state()
    del snap["summoners"]["Keep#EUW"]
    storage.save_state(snap)
    assert storage.load_state()["summoners"] == {}


def test_sqlite_migrate_json_imports_once_and_skips_non_empty(sqlite_storage, tmp_path):
    storage, _ = sqlite_storage
    legacy = tmp_path / "data.json"
    legacy.write_text(
        json.dumps({
            "botLanguage": "pt",
            "summoners": {"Legacy#EUW": {"score": 300}},
        }),
        encoding="utf-8",
    )

    loaded = storage.load_state(str(legacy))
    assert loaded["botLanguage"] == "pt"
    assert loaded["summoners"]["Legacy#EUW"]["score"] == 300

    # Subsequent migration attempts skip because DB already has state
    assert storage.migrate_json_if_needed(str(legacy)) is False
    events = storage.read_audit_events_from_db()
    names = [event["event"] for event in events]
    assert "storage_json_migration_completed" in names
    assert "storage_json_migration_skipped" in names


def test_sqlite_audit_events_logging_and_filtering(sqlite_storage):
    storage, _ = sqlite_storage
    storage.log_audit_event({"event": "alpha_event", "status": "info", "summary": "First", "actorId": "1", "actorName": "Alice"})
    storage.log_audit_event({"event": "riot_api_error", "status": "error", "summary": "429", "actorId": "system", "actorName": "system", "details": {"code": 429}})
    storage.log_audit_event({"event": "omega_event", "status": "info", "summary": "Last", "actorId": "2", "actorName": "Bob"})

    assert len(storage.read_audit_events_from_db()) == 3
    assert [e["event"] for e in storage.read_audit_events_from_db(status="error")] == ["riot_api_error"]
    assert [e["event"] for e in storage.read_audit_events_from_db(event_contains="RIOT")] == ["riot_api_error"]
    assert [e["event"] for e in storage.read_audit_events_from_db(limit=2)] == ["riot_api_error", "omega_event"]
