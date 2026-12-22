# Durable Approval Workflow

A human-approval workflow whose state survives process restarts: pause at
`pending_approval`, kill the process, reopen the database, and resume exactly
where it left off.

## What it does
State machine (illegal transitions raise `IllegalTransition`):
```
draft ─► pending_approval ─► approved ─► executed
                    │    └─► rejected (terminal)
                    └─(timeout)─► escalated ─► approved / rejected
```
- **Durable**: all state in SQLite (Python stdlib). No in-memory state to lose.
- **Pause/resume**: the demo creates + submits a workflow, closes the DB
  (simulated crash/restart), reopens it, and approves + executes.
- **Idempotency keys**: every mutating call accepts a key; replaying the same
  key returns the original result without re-applying the transition or
  duplicating audit entries — safe retries for agents/clients.
- **Audit log**: every transition recorded with actor, note, and timestamp.
- **Timeout/escalation**: `check_timeouts()` escalates approvals pending
  longer than the configured timeout to a named approver.

## Architecture
```
create ─► submit ─► [pending_approval — durable in SQLite] ─► approve/reject ─► execute
                              │  ▲ process may restart any time here
                              └─ timeout ─► escalated ─► approve/reject
```
Single file, Python 3 standard library only. No API keys, no pip installs.

## Run
```bash
python3 demo.py                          # restart-resume + idempotency + escalation
python3 -m unittest discover -s tests -v # 8 tests
```

## Measured results (real)
- Unit tests: **8 passing** — happy path, reject-is-terminal, illegal
  transitions, resume-after-restart (close + reopen DB), idempotent replay
  (exactly one `approved` audit entry after duplicate approve), timeout
  escalation, complete audit trail, not-found handling.
- Demo output confirms: state `pending_approval` before and after restart,
  idempotent replay returns `approved` without double-applying, final state
  `executed`, and a second workflow escalated to `director` after timeout.

## Limitations
- Synthetic personal project; not production, not deployed.
- Single-node SQLite — no distributed locking, multi-writer concurrency, or
  exactly-once execution of external side effects (execution itself is a
  state transition here, not a real payment/action).
- Timeout escalation is pull-based (`check_timeouts()` must be called), not a
  background scheduler.
- No authentication/authorisation of approvers; actor names are caller-supplied.

## License
MIT — Swetha Siddi
