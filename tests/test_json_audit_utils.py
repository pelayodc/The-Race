import json
from types import SimpleNamespace

from utils import auditUtils, jsonUtils


def test_json_write_and_read_round_trip(tmp_path, no_database):
    path = tmp_path / "nested" / "state.json"
    payload = {"botLanguage": "es", "summoners": {"Test#EUW": {"score": 420}}}

    jsonUtils.writeToJsonFile(str(path), payload)

    assert jsonUtils.openJsonFile(str(path)) == payload


def test_json_handles_missing_corrupt_and_unserializable(tmp_path, no_database):
    missing = tmp_path / "does_not_exist.json"
    assert jsonUtils.openJsonFile(str(missing)) is None

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{invalid json", encoding="utf-8")
    assert jsonUtils.openJsonFile(str(corrupt)) is None

    target = tmp_path / "bad_write.json"
    jsonUtils.writeToJsonFile(str(target), {"bad": object()})
    assert not target.exists()


def test_audit_log_filters_and_trims(tmp_path, monkeypatch, no_database):
    audit_path = tmp_path / "audit.jsonl"
    monkeypatch.setattr(auditUtils, "AUDIT_LOG_PATH", str(audit_path))

    assert auditUtils.read_audit_events() == []
    auditUtils.trim_audit_log(max_events=2)

    auditUtils.log_event("event_one", status="info", summary="First")
    auditUtils.log_event("riot_error", status="error", summary="Second")
    auditUtils.log_event("event_three", status="info", summary="Third")

    # Inject a corrupt line to make sure readers skip it cleanly.
    with audit_path.open("a", encoding="utf-8") as file:
        file.write("{broken\n")

    assert len(auditUtils.read_audit_events()) == 3
    assert len(auditUtils.read_audit_events(status="error")) == 1
    assert len(auditUtils.read_audit_events(event_contains="RIOT")) == 1
    assert [e["event"] for e in auditUtils.read_audit_events(limit=2)] == ["riot_error", "event_three"]
    assert [e["event"] for e in auditUtils.recent_error_events(limit=5)] == ["riot_error"]

    auditUtils.trim_audit_log(max_events=2)
    assert len(audit_path.read_text(encoding="utf-8").splitlines()) == 2


def test_interaction_actor_handles_present_and_missing_author():
    assert auditUtils.interaction_actor(SimpleNamespace(author=None)) == {
        "actorId": "system",
        "actorName": "system",
    }
    actor = auditUtils.interaction_actor(
        SimpleNamespace(author=SimpleNamespace(id=123, display_name="PlayerOne"))
    )
    assert actor == {"actorId": "123", "actorName": "PlayerOne"}
