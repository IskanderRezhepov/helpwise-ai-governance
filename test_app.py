import json
import app as helpwise


def setup_function(_):
    # Each test uses a clean temporary DB configured by pytest via env in CI/local shell.
    helpwise.init_db()
    helpwise.set_degraded(False)
    with helpwise.db() as conn:
        for table in ["decision_audit_log", "review_queue", "tickets", "evaluations", "alerts"]:
            conn.execute(f"DELETE FROM {table}")


def test_metric_alarms():
    good = dict(accuracy=.9, wrong_high_confidence=.05, escalation=.2, feedback_coverage=.9)
    assert helpwise.metric_alarms(good) == []
    bad = dict(accuracy=.6, wrong_high_confidence=.2, escalation=.5, feedback_coverage=.5)
    assert len(helpwise.metric_alarms(bad)) == 4


def test_decision_audit_log_records_ai_recommendation(monkeypatch):
    monkeypatch.setattr(helpwise, "retrieve", lambda _: (1, .91))
    with helpwise.app.test_client() as client:
        created = client.post("/api/tickets", json={"user_id": "u1", "description": "My VPN disconnects again and again"})
        assert created.status_code == 201
        ticket_id = created.json["ticket_id"]
        audit = client.get(f"/api/audit/{ticket_id}")
        assert audit.status_code == 200
        assert len(audit.json["entries"]) == 1
        entry = audit.json["entries"][0]
        assert entry["event_type"] == "ai_recommendation"
        assert entry["output"] == "solution_suggested"
        assert entry["model_version"] == helpwise.MODEL_NAME
        assert entry["subject_hash"] != "u1"


def test_human_review_queue_receives_uncertain_case(monkeypatch):
    monkeypatch.setattr(helpwise, "retrieve", lambda _: (1, .40))
    with helpwise.app.test_client() as client:
        created = client.post("/api/tickets", json={"user_id": "u2", "description": "Something strange happens when I connect to campus VPN"})
        assert created.status_code == 201
        assert created.json["status"] == "escalated"
        queue = client.get("/api/review-queue").json
        assert queue["count"] == 1
        item = queue["items"][0]
        assert item["reason"] == "low_similarity"

        reviewed = client.post(
            f"/api/review-queue/{item['id']}/decide",
            json={"decision": "needs_more_info", "reviewer": "tech-anna", "reason": "Need VPN client version"},
        )
        assert reviewed.status_code == 200
        with helpwise.db() as conn:
            row = conn.execute("SELECT * FROM review_queue WHERE id=?", (item["id"],)).fetchone()
            assert row["status"] == "reviewed"
            assert row["reviewer_reason"] == "Need VPN client version"


def test_data_export_returns_all_user_operational_data(monkeypatch):
    monkeypatch.setattr(helpwise, "retrieve", lambda _: (1, .92))
    with helpwise.app.test_client() as client:
        created = client.post("/api/tickets", json={"user_id": "student-77", "description": "University VPN disconnects every few minutes"})
        assert created.status_code == 201

        export = client.get("/api/users/student-77/export")
        assert export.status_code == 200
        assert export.json["format"] == "JSON"
        assert len(export.json["tickets"]) == 1
        assert len(export.json["decision_history"]) >= 1
        assert export.json["tickets"][0]["user_id"] == "student-77"


def test_degraded_mode_routes_to_human(monkeypatch):
    monkeypatch.setattr(helpwise, "retrieve", lambda _: (1, .99))
    helpwise.set_degraded(True)
    with helpwise.app.test_client() as client:
        result = client.post("/api/tickets", json={"user_id": "u3", "description": "My VPN fails whenever I open the client"})
        assert result.status_code == 201
        assert result.json["status"] == "escalated"
        queue = client.get("/api/review-queue").json
        assert queue["items"][0]["reason"] == "degraded_mode"


def test_missing_description_returns_400():
    with helpwise.app.test_client() as client:
        assert client.post("/api/tickets", json={"user_id": "u4", "description": "VPN"}).status_code == 400
