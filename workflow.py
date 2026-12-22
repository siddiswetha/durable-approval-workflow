"""Durable approval workflow (stdlib only, SQLite-persisted).

State machine: draft -> pending_approval -> approved -> executed
                                          -> rejected
               pending_approval --(timeout)--> escalated -> approved/rejected

Durability: all state lives in SQLite, so a workflow paused at
pending_approval resumes exactly where it left off after a process restart
(proved in demo/tests by closing and reopening the database).
Idempotency: every mutating call takes an idempotency key; replaying the
same key returns the original result without re-applying the transition.
Audit: every transition is appended to an audit log table.
"""
from __future__ import annotations
import sqlite3, time, uuid, json

TRANSITIONS = {
    "draft": {"pending_approval"},
    "pending_approval": {"approved", "rejected", "escalated"},
    "escalated": {"approved", "rejected"},
    "approved": {"executed"},
    "rejected": set(),
    "executed": set(),
}

class IllegalTransition(Exception): pass
class NotFound(Exception): pass

class ApprovalWorkflow:
    def __init__(self, db_path, approval_timeout_seconds=3600):
        self.db_path = str(db_path)
        self.timeout = approval_timeout_seconds
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS workflows(
                id TEXT PRIMARY KEY, title TEXT, payload TEXT, state TEXT,
                requester TEXT, approver TEXT, escalated_to TEXT,
                created_at REAL, updated_at REAL, submitted_at REAL);
            CREATE TABLE IF NOT EXISTS audit_log(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT,
                from_state TEXT, to_state TEXT, actor TEXT, note TEXT, ts REAL);
            CREATE TABLE IF NOT EXISTS idempotency_keys(
                key TEXT PRIMARY KEY, workflow_id TEXT, action TEXT, result TEXT, ts REAL);
        """)
        self.conn.commit()

    def close(self): self.conn.close()
    def __enter__(self): return self
    def __exit__(self, *a): self.close()

    # -- internals --
    def _get(self, wid):
        row = self.conn.execute("SELECT * FROM workflows WHERE id=?", (wid,)).fetchone()
        if row is None: raise NotFound(wid)
        return dict(row)
    def _replay(self, key):
        if key is None: return None
        row = self.conn.execute("SELECT result FROM idempotency_keys WHERE key=?", (key,)).fetchone()
        return json.loads(row["result"]) if row else None
    def _record_key(self, key, wid, action, result):
        if key is not None:
            self.conn.execute("INSERT INTO idempotency_keys VALUES (?,?,?,?,?)",
                              (key, wid, action, json.dumps(result), time.time()))
    def _transition(self, wid, to_state, actor, note="", idempotency_key=None, extra=None):
        replay = self._replay(idempotency_key)
        if replay is not None: return replay
        wf = self._get(wid); frm = wf["state"]
        if to_state not in TRANSITIONS[frm]:
            raise IllegalTransition(f"{frm} -> {to_state} is not allowed")
        now = time.time()
        sets = {"state": to_state, "updated_at": now}
        if to_state == "pending_approval": sets["submitted_at"] = now
        if extra: sets.update(extra)
        cols = ", ".join(f"{k}=?" for k in sets)
        self.conn.execute(f"UPDATE workflows SET {cols} WHERE id=?", (*sets.values(), wid))
        self.conn.execute("INSERT INTO audit_log(workflow_id,from_state,to_state,actor,note,ts) VALUES (?,?,?,?,?,?)",
                          (wid, frm, to_state, actor, note, now))
        result = self._get(wid)
        self._record_key(idempotency_key, wid, to_state, result)
        self.conn.commit()
        return result

    # -- public API --
    def create(self, title, payload, requester, idempotency_key=None):
        replay = self._replay(idempotency_key)
        if replay is not None: return replay
        wid = uuid.uuid4().hex[:12]; now = time.time()
        self.conn.execute("INSERT INTO workflows VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (wid, title, json.dumps(payload), "draft", requester, None, None, now, now, None))
        self.conn.execute("INSERT INTO audit_log(workflow_id,from_state,to_state,actor,note,ts) VALUES (?,?,?,?,?,?)",
                          (wid, None, "draft", requester, "created", now))
        result = self._get(wid)
        self._record_key(idempotency_key, wid, "create", result)
        self.conn.commit()
        return result
    def submit(self, wid, actor, idempotency_key=None):
        return self._transition(wid, "pending_approval", actor, "submitted for approval", idempotency_key)
    def approve(self, wid, actor, idempotency_key=None):
        return self._transition(wid, "approved", actor, "approved", idempotency_key, {"approver": actor})
    def reject(self, wid, actor, reason="", idempotency_key=None):
        return self._transition(wid, "rejected", actor, reason or "rejected", idempotency_key, {"approver": actor})
    def execute(self, wid, actor, idempotency_key=None):
        return self._transition(wid, "executed", actor, "executed", idempotency_key)
    def check_timeouts(self, now=None, escalate_to="manager"):
        """Escalate pending approvals older than the timeout. Returns escalated ids."""
        now = now if now is not None else time.time()
        rows = self.conn.execute(
            "SELECT id FROM workflows WHERE state='pending_approval' AND submitted_at IS NOT NULL AND ? - submitted_at > ?",
            (now, self.timeout)).fetchall()
        escalated = []
        for r in rows:
            self._transition(r["id"], "escalated", "system",
                             f"no decision within {self.timeout}s; escalated to {escalate_to}",
                             extra={"escalated_to": escalate_to})
            escalated.append(r["id"])
        return escalated
    def get(self, wid): return self._get(wid)
    def audit_log(self, wid=None):
        if wid:
            rows = self.conn.execute("SELECT * FROM audit_log WHERE workflow_id=? ORDER BY seq", (wid,))
        else:
            rows = self.conn.execute("SELECT * FROM audit_log ORDER BY seq")
        return [dict(r) for r in rows]
