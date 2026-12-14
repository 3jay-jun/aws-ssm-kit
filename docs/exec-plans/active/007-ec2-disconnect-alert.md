# EC2 terminal disconnect alert

## Outcome and scope
- Show a persistent Korean OK alert when an external EC2 terminal ends, including idle expiry.
- Reuse Application session snapshots and the existing 2-second GUI poll. No AWS preference,
  keepalive, reconnect, CLI, session ownership, timeout, database or dependency changes.
- Authorities: [product](../../product-specs/aws-connect.md), [design](../../DESIGN.md),
  [frontend](../../FRONTEND.md), [reliability](../../RELIABILITY.md).

## Decisions and acceptance
- SSOT search: graft map/ask/skeleton and rg `reap_external_sessions`, `_sessions_loaded`,
  `QMessageBox`, `timeout`. Existing reaper supplies each terminal outcome once.
- Chosen: existing Qt QMessageBox with asynchronous open; persistent until acknowledgement.
  Alternative: new process monitor adds redundant lifecycle ownership and threads; rejected.
- Alert all profiles even when another profile/page is selected. Group outcomes from one poll.
  Running sessions do not alert; polling cannot overlap and resumes after a failed request.
- Show generic connection-ended copy: plugin exit status cannot prove idle timeout versus
  user exit or network failure. Normal exits also alert. No speculative timeout classification.
- Failures/warnings reuse the central GUI error mapper in this single alert, rather than
  opening an additional error dialog; raw diagnostic causes remain excluded.
- Existing Application recording/cleanup remains authoritative; no extra AWS calls or ports.
  UI side effects: a modal confirmation dialog and taskbar attention, without blocking workers.

## Progress and verification
- [x] Inspect Python 3.12 / PySide6 code, active plans, authorities and dirty tree.
- [x] Implement alert and serialized polling using existing lifecycle.
- [x] Fake-backed GUI regression tests, full suite, targeted security and diff checks.
- [x] Run scripts/check.ps1 and record repository-wide blockers below.
- [ ] Move to completed after the unrelated repository-wide gates pass.

## Next step
Source implementation is complete. Preserve unrelated Korean history edits (active plan 006).
After its formatting/import-order and Bandit false-positive fixes settle, rerun scripts/check.ps1
and move this plan to completed. No real AWS tests were run. Deployment EXE must be rebuilt.

## Verification evidence — 2026-10-20
- `.venv/Scripts/python.exe -m pytest tests/adapter/gui/test_ec2_rds.py --no-cov -q --basetemp=.test-ec2-alert -o cache_dir=.test-cache-ec2-alert`
  -> **34 passed**. Covers normal/failed exit, warning copy, grouped alerts across profiles,
  hidden page, acknowledgement, no repeated alert, running sessions and serialized poll recovery.
- `.venv/Scripts/python.exe -m pytest --basetemp=.test-ec2-alert-full -o cache_dir=.test-cache-ec2-alert-full *> .ec2-alert-tests.log`
  -> **711 passed, 1 skipped; coverage 86.19%**. No real AWS execution.
- `.venv/Scripts/python.exe tools/verify_critical_coverage.py coverage.xml` after the full suite
  -> passed, 5 critical files at 100%.
- `.venv/Scripts/python.exe -m ruff check src/aws_connect/presentation/gui/ec2_rds.py tests/adapter/gui/test_ec2_rds.py`
  and `-m ruff format --check` for the same files -> passed.
- `.venv/Scripts/python.exe -m mypy` -> 101 source files passed;
  `.venv/Scripts/python.exe tools/architecture_check.py` -> passed;
  `.venv/Scripts/lint-imports.exe` -> 2 contracts kept.
- `.venv/Scripts/detect-secrets.exe scan src/aws_connect/presentation/gui/ec2_rds.py tests/adapter/gui/test_ec2_rds.py docs/exec-plans/active/007-ec2-disconnect-alert.md`
  -> `.ec2-alert-secrets.json`, **0 findings**.
- `.venv/Scripts/python.exe -m bandit -q src/aws_connect/presentation/gui/ec2_rds.py`
  -> passed. Full `-m bandit -q -r src` -> exit 1: existing/concurrent
  `log_messages.py` B105 flags Korean display copy under the `secret` dictionary key.
  This alert implementation adds no secret handling; the unrelated file is preserved.
- `./scripts/check.ps1 *> .ec2-alert-check.log` -> exit 1 at format in concurrently edited
  `errors.py` and `log_messages.py`; documentation and generated-document checks passed first.
  Later `-m ruff format --check src tests tools` -> **188 files formatted** after outside edits.
  Latest `-m ruff check src tests tools --output-format concise` -> exit 1 only for I001 at
  `src/aws_connect/presentation/gui/logs.py:3` (unrelated import order). Full gate is not claimed passed.
- `.venv/Scripts/python.exe -m pip_audit *> .ec2-alert-audit.log` -> initial sandbox run
  failed PyPI DNS; network-approved rerun -> exit 0. See log for the editable local package exclusion.
- `graft build` -> exit 0, graph refreshed; scoped `git diff --check` -> exit 0.
- Side effects: persistent Qt alert/taskbar attention only; no new process, port, dependency,
  timer or AWS request. Existing poll requests are now serialized. No database migration.
