"""Demo: pause at pending_approval, simulate a process restart by closing
and reopening the SQLite database, then approve + execute. Also shows
idempotent replay and timeout escalation."""
import os, tempfile, time
from workflow import ApprovalWorkflow

db = os.path.join(tempfile.mkdtemp(), "approvals.db")

print("== Process 1: create + submit, then 'crash' ==")
wf = ApprovalWorkflow(db, approval_timeout_seconds=60)
w = wf.create("Refund $250 to customer", {"amount": 250}, requester="agent-1",
              idempotency_key="create-refund-1")
wf.submit(w["id"], actor="agent-1", idempotency_key="submit-refund-1")
print("state before restart:", wf.get(w["id"])["state"])
wf.close()  # simulated restart: process ends, only the DB file survives

print("\n== Process 2: reopen DB, resume, approve, execute ==")
wf = ApprovalWorkflow(db, approval_timeout_seconds=60)
print("state after restart: ", wf.get(w["id"])["state"], "(resumed, not lost)")
wf.approve(w["id"], actor="manager-1", idempotency_key="approve-refund-1")
replay = wf.approve(w["id"], actor="manager-1", idempotency_key="approve-refund-1")
print("idempotent replay returned state:", replay["state"], "(no double-approve)")
wf.execute(w["id"], actor="system", idempotency_key="exec-refund-1")
print("final state:", wf.get(w["id"])["state"])

print("\n== Timeout escalation ==")
w2 = wf.create("Vendor payment $5000", {"amount": 5000}, requester="agent-2")
wf.submit(w2["id"], actor="agent-2")
escalated = wf.check_timeouts(now=time.time() + 3600, escalate_to="director")
print("escalated:", escalated, "-> state:", wf.get(w2["id"])["state"],
      "escalated_to:", wf.get(w2["id"])["escalated_to"])

print("\nAudit log:")
for e in wf.audit_log():
    print(f"  {e['workflow_id']} {e['from_state']} -> {e['to_state']} by {e['actor']}: {e['note']}")
wf.close()
