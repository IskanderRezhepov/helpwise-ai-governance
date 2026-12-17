"""Append decisions within the same transaction as the ticket change."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_VERSION = MODEL_NAME + "@c9745ed1d9f207416be6d2e6f8de32d1f16199bf"


def now():
    return datetime.now(timezone.utc).isoformat()


def init(conn):
    conn.executescript("""
        INSERT OR IGNORE INTO settings VALUES ('audit_key', hex(randomblob(32)));
        CREATE TABLE IF NOT EXISTS decision_audit_log (
            decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT, subject_hash TEXT, ticket_hash TEXT, model_version TEXT,
            input_hash TEXT, event_type TEXT, output TEXT, confidence REAL,
            reason TEXT, review_status TEXT, reviewer TEXT, retention_date TEXT,
            previous_hash TEXT, entry_hash TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS audit_update BEFORE UPDATE ON decision_audit_log
        BEGIN SELECT RAISE(ABORT, 'append only'); END;
        CREATE TRIGGER IF NOT EXISTS audit_delete BEFORE DELETE ON decision_audit_log
        BEGIN SELECT RAISE(ABORT, 'append only'); END;
    """)


def pseudonym(conn, kind, value):
    key = conn.execute("SELECT value FROM settings WHERE key='audit_key'").fetchone()[0]
    return hmac.new(key.encode(), f"{kind}:{value}".encode(), "sha256").hexdigest()


def digest(fields):
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def append(conn, ticket_id, event, output, reason, review_status, reviewer=None):
    ticket = conn.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    last = conn.execute(
        "SELECT decision_id,entry_hash FROM decision_audit_log ORDER BY decision_id DESC LIMIT 1"
    ).fetchone()
    timestamp = datetime.now(timezone.utc)
    fields = dict(
        decision_id=last[0] + 1 if last else 1,
        previous_hash=last[1] if last else "0" * 64,
        created_at=timestamp.isoformat(),
        retention_date=(timestamp + timedelta(days=90)).date().isoformat(),
        subject_hash=pseudonym(conn, "user", ticket["user_id"]),
        ticket_hash=pseudonym(conn, "ticket", ticket_id),
        input_hash=pseudonym(conn, "input", ticket["description"]),
        model_version=MODEL_VERSION, event_type=event, output=output,
        confidence=ticket["similarity"], reason=reason, review_status=review_status,
        reviewer=reviewer,
    )
    fields["entry_hash"] = digest(fields)
    columns = ",".join(fields)
    params = ",".join(":" + key for key in fields)
    conn.execute(f"INSERT INTO decision_audit_log ({columns}) VALUES ({params})", fields)


def verify(conn):
    previous = "0" * 64
    for row in conn.execute("SELECT * FROM decision_audit_log ORDER BY decision_id"):
        fields = dict(row)
        stored = fields.pop("entry_hash")
        if fields["previous_hash"] != previous or stored != digest(fields):
            return False
        previous = stored
    return True
