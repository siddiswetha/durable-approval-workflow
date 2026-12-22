import sys, tempfile, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from workflow import ApprovalWorkflow, IllegalTransition, NotFound

class TestWorkflow(unittest.TestCase):
    def setUp(self):
        self.db = str(Path(tempfile.mkdtemp()) / "test.db")
        self.wf = ApprovalWorkflow(self.db, approval_timeout_seconds=60)
    def tearDown(self): self.wf.close()
    def _pending(self):
        w = self.wf.create("Refund", {"amount": 10}, "agent")
        self.wf.submit(w["id"], "agent"); return w["id"]
    def test_happy_path(self):
        wid = self._pending()
        self.assertEqual(self.wf.approve(wid, "mgr")["state"], "approved")
        self.assertEqual(self.wf.execute(wid, "system")["state"], "executed")
    def test_reject_path_is_terminal(self):
        wid = self._pending()
        self.assertEqual(self.wf.reject(wid, "mgr", "no budget")["state"], "rejected")
        with self.assertRaises(IllegalTransition): self.wf.execute(wid, "system")
    def test_illegal_transitions(self):
        w = self.wf.create("X", {}, "agent")
        with self.assertRaises(IllegalTransition): self.wf.approve(w["id"], "mgr")
        with self.assertRaises(IllegalTransition): self.wf.execute(w["id"], "system")
        wid = self._pending(); self.wf.approve(wid, "mgr"); self.wf.execute(wid, "system")
        with self.assertRaises(IllegalTransition): self.wf.approve(wid, "mgr")
    def test_resume_after_restart(self):
        wid = self._pending(); self.wf.close()
        self.wf = ApprovalWorkflow(self.db, approval_timeout_seconds=60)  # reopen = restart
        self.assertEqual(self.wf.get(wid)["state"], "pending_approval")
        self.assertEqual(self.wf.approve(wid, "mgr")["state"], "approved")
    def test_idempotency_replay(self):
        w1 = self.wf.create("Refund", {}, "agent", idempotency_key="k1")
        w2 = self.wf.create("Refund", {}, "agent", idempotency_key="k1")
        self.assertEqual(w1["id"], w2["id"])  # no duplicate workflow
        self.wf.submit(w1["id"], "agent", idempotency_key="k2")
        a1 = self.wf.approve(w1["id"], "mgr", idempotency_key="k3")
        a2 = self.wf.approve(w1["id"], "mgr", idempotency_key="k3")  # replay, not error
        self.assertEqual(a1["state"], a2["state"])
        approves = [e for e in self.wf.audit_log(w1["id"]) if e["to_state"] == "approved"]
        self.assertEqual(len(approves), 1)  # applied exactly once
    def test_timeout_escalation(self):
        wid = self._pending()
        self.assertEqual(self.wf.check_timeouts(now=time.time() + 30), [])
        self.assertEqual(self.wf.check_timeouts(now=time.time() + 3600, escalate_to="director"), [wid])
        wf = self.wf.get(wid)
        self.assertEqual((wf["state"], wf["escalated_to"]), ("escalated", "director"))
        self.assertEqual(self.wf.approve(wid, "director")["state"], "approved")
    def test_audit_log_complete(self):
        wid = self._pending(); self.wf.approve(wid, "mgr"); self.wf.execute(wid, "system")
        states = [e["to_state"] for e in self.wf.audit_log(wid)]
        self.assertEqual(states, ["draft", "pending_approval", "approved", "executed"])
    def test_not_found(self):
        with self.assertRaises(NotFound): self.wf.get("nope")

if __name__ == "__main__": unittest.main()
