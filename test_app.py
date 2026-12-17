import sqlite3

import pytest

import app
import audit
import review
from app import retrieve as real_retrieve


def auth(name):
    token = next(token for token, actor in app.TOKENS.items() if actor == name)
    return {"Authorization": f"Bearer {token}"}


ALICE = auth("student-001")
BOB = auth("student-002")
STAFF = auth("reviewer")
ISSUE = "My university VPN disconnects repeatedly."


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DATABASE", tmp_path / "test.db")
    monkeypatch.setattr(app, "retrieve", lambda text: (1, .91))
    monkeypatch.setattr(review.random, "random", lambda: .5)
    app.app.config["TESTING"] = True
    app.init_db()
    return app.app.test_client()


def submit(client, headers=ALICE, text=ISSUE):
    response = client.post("/api/tickets", headers=headers, json={"description": text})
    assert response.status_code == 201
    return response.json


def queue(client):
    return client.get("/api/review-queue", headers=STAFF).json["items"]


def test_smoke(client):
    assert b"AI matches tickets" in client.get("/").data
    assert client.get("/health").json["ai_recommendations_enabled"]
    assert client.post("/api/tickets", headers=ALICE, json={}).status_code == 400


def test_audit_integrity(client):
    assert submit(client)["article"]["id"] == 1
    submit(client)
    with app.db() as conn:
        assert audit.verify(conn)
        first, second = conn.execute("SELECT * FROM decision_audit_log ORDER BY decision_id")
        assert second["previous_hash"] == first["entry_hash"]
        assert first["confidence"] == .91 and first["output"] == "article:1"
        assert first["model_version"] == audit.MODEL_VERSION
        assert first["retention_date"] > first["created_at"]
        assert first["input_hash"] and first["ticket_hash"] != second["ticket_hash"]
        assert ISSUE not in str(dict(first)) and "student-001" not in str(dict(first))
        for sql in ("INSERT OR REPLACE INTO decision_audit_log SELECT * FROM decision_audit_log",
                    "UPDATE decision_audit_log SET reason='fake'", "DELETE FROM decision_audit_log"):
            with pytest.raises(sqlite3.IntegrityError, match="append only"):
                conn.execute(sql)
        conn.execute("DROP TRIGGER audit_update")
        conn.execute("UPDATE decision_audit_log SET output='fake' WHERE decision_id=1")
        assert not audit.verify(conn)


@pytest.mark.parametrize("reason", ["low_similarity", "model_unavailable", "article_unavailable"])
def test_safe_routing(client, monkeypatch, reason):
    def retrieve(text):
        if reason == "model_unavailable":
            raise RuntimeError()
        return (1, .69) if reason == "low_similarity" else (999, .99)

    monkeypatch.setattr(app, "retrieve", retrieve)
    ticket = submit(client)
    assert ticket["article"] is None and ticket["status"] == "escalated"
    assert queue(client)[0]["reason"] == reason


@pytest.mark.parametrize("outcome", ["failed", "contested"])
def test_feedback_escalates(client, outcome):
    submit(client)
    assert not queue(client)
    result = client.post("/api/tickets/1/feedback", headers=ALICE, json={"outcome": outcome})
    assert result.json["status"] == "escalated"
    assert queue(client)[0]["reason"] == outcome


@pytest.mark.parametrize("decision", ["confirm", "override"])
def test_spot_check_and_review(client, monkeypatch, decision):
    monkeypatch.setattr(review.random, "random", lambda: .049)
    assert submit(client)["article"]
    assert queue(client)[0]["reason"] == "spot_check"
    path = "/api/review-queue/1/decide"
    for data in ({"reason": "Checked"}, {"decision": decision, "reason": "  "},
                 {"decision": "invalid", "reason": "Checked"}):
        assert client.post(path, headers=STAFF, json=data).status_code == 400
    data = {"decision": decision, "reason": "Checked VPN instructions"}
    assert client.post(path, headers=ALICE, json=data).status_code == 403
    assert client.post(path, headers=STAFF, json=data).status_code == 200
    assert client.post(path, headers=STAFF, json=data).status_code == 409
    assert not queue(client)
    log = client.get("/api/audit/1", headers=STAFF).json
    entry = log["entries"][-1]
    assert log["chain_valid"] and entry["output"] == decision
    assert entry["reviewer"] == "reviewer" and entry["reason"] == data["reason"]
    assert entry["review_status"] == "reviewed"


def test_private_export(client, monkeypatch):
    monkeypatch.setattr(review.random, "random", lambda: 0)
    submit(client)
    submit(client, BOB, "Private printer issue for Bob")
    path = "/api/users/student-001/export"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=BOB).status_code == 403
    assert client.get("/api/audit/1", headers=BOB).status_code == 403
    assert client.get("/api/review-queue", headers=ALICE).status_code == 403
    feedback = "/api/tickets/1/feedback"
    assert client.post(feedback, headers=BOB, json={"outcome": "failed"}).status_code == 404
    client.post(feedback, headers=ALICE, json={"outcome": "failed"})
    assert len(queue(client)) == 2
    client.post("/api/review-queue/1/decide", headers=STAFF,
                json={"decision": "resolved", "reason": "Fixed profile"})
    data = client.get(path, headers=ALICE).json
    assert len(data["tickets"]) == len(data["review_history"]) == 1
    assert data["feedback"] == [{"ticket_id": 1, "outcome": "failed"}]
    assert data["review_history"][0]["reviewer_decision"] == "resolved"
    history = data["decision_history"]
    assert [row["event_type"] for row in history] == ["ai_recommendation", "feedback", "human_review"]
    assert all(row["ticket_hash"] == data["tickets"][0]["ticket_hash"] for row in history)
    assert "student-002" not in str(data) and "Private printer" not in str(data)


@pytest.mark.parametrize("metric,value", [("accuracy", .74), ("wrong_high_confidence", .11),
                                          ("escalation", .41), ("feedback_coverage", .59)])
def test_alarm_limits(metric, value):
    limits = dict(accuracy=.75, wrong_high_confidence=.10, escalation=.40, feedback_coverage=.60)
    assert not app.metric_alarms(limits)
    limits[metric] = value
    assert app.metric_alarms(limits)[0].startswith(metric)


def test_degradation_and_recovery(client, monkeypatch):
    assert client.post("/api/demo/evaluate", headers=STAFF).json["degraded"]
    with monkeypatch.context() as patch:
        patch.setattr(app, "retrieve", lambda text: pytest.fail("AI should be disabled"))
        assert submit(client)["article"] is None
        assert queue(client)[0]["reason"] == "degraded_mode"
    assert client.post("/api/demo/recover", headers=ALICE).status_code == 403
    client.post("/api/demo/recover", headers=STAFF)
    assert submit(client)["article"]


def test_retrieval_uses_only_approved_articles(client, monkeypatch):
    class Encoder:
        def encode(self, texts, normalize_embeddings):
            assert normalize_embeddings
            if texts == [ISSUE]:
                return app.np.array([[1., 0.]])
            assert len(texts) == 5
            return app.np.array([[1., 0.]] + [[0., 1.]] * 4)

    with app.db() as conn:
        conn.execute("UPDATE articles SET approved=0 WHERE id=1")
    monkeypatch.setattr(app, "_model", Encoder())
    monkeypatch.setattr(app, "_vectors", None)
    monkeypatch.setattr(app, "_article_ids", None)
    assert real_retrieve(ISSUE) == (2, 1.0)
