# User review improvements

- Scope follows the accepted 16-item review. Prioritize profile identity, RDS stale results and cleanup, then S3 authentication refresh. Follow with onboarding, connection and transfer controls, diagnostics, and status copy.
- Reuse the GUI authentication coordinator, request generations, owned SSM lifecycle, settings store, WinFsp widget, and managed logs. Persist only RDS cleanup identifiers; never persist session credentials or raw diagnostics for this workflow.
- Acceptance covers cancelled profile switches, out-of-order responses, bounded exit and restart recovery, S3 work remaining intact on token refresh, and the 12 remaining visible improvements. Exercise with offline fakes and existing tests.

## Implementation

- 1–4. Commit a profile switch after successful authentication, discard stale RDS list/relay/endpoint responses, record and retry owned RDS session cleanup across restarts, and preserve S3 work on same-profile authentication updates. Local background Session Manager processes are bound to an existing Windows job object implementation. An AWS response remains necessary to confirm remote termination.
- 5–9. Add the first-profile entry point and save feedback, distinguish EC2 empty results, display active RDS tunnels and expiry across profiles, and navigate from ended EC2 sessions to the selected target.
- 10–13. Synchronize WinFsp readiness, expose masked diagnostics export and related log search, confirm a profile switch that affects pending S3 work, and expose download cancellation.
- 14–16. Expose optional MFA device configuration, show shutdown impact and progress, and display disconnected mount cache information.
- Migration 14 applies at normal startup and stores only the RDS session identity and ownership needed for recovery in the existing private SQLite database. Startup or reauthentication makes AWS calls only for eligible records with reusable credentials.

## Verification

- `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` → 738 passed, 1 skipped, 86.22% coverage. `.venv/Scripts/python.exe tools/verify_critical_coverage.py coverage.xml` → all five critical files passed.
- After adding the shutdown-failure and WinFsp synchronization tests, `.venv/Scripts/python.exe -m pytest tests/adapter/gui/test_ec2_rds.py tests/adapter/gui/test_winfsp_setup.py tests/adapter/gui/test_shell.py tests/adapter/gui/test_s3.py tests/unit/application/test_rds_tunnel_service.py tests/integration/infrastructure/test_sqlite_profile_store.py --no-cov -q -p no:cacheprovider` → 128 passed.
- A Windows process smoke check verified that the background child handle was signaled and its local port could be rebound after forcibly closing its owner. The test used a local socket and no AWS resources.
- `./scripts/verify-docs.ps1`, Ruff, mypy, `tools/architecture_check.py`, Bandit, scoped `git diff --check`, and `graft build` passed. `./scripts/check.ps1` stops at the lint-imports uv launcher because its script path cannot be canonicalized. `.venv/Scripts/python.exe -c 'from importlinter.cli import lint_imports; lint_imports()'` verified both import contracts directly.
- Next step for distribution is to rebuild the Windows Setup and Portable ZIP. An approved non-production AWS profile is needed to verify actual remote termination and restart reconciliation.

## 2026-12-14 re-review follow-up

- Item 2. A profile switch invalidates the pending RDS save-and-start action. The original save can finish, but it cannot change the new editor or start a tunnel after switching, including a switch back to the original profile.
- Item 6. The saved profile ID reaches the editor as soon as saving succeeds. The Save action stays disabled until the list refresh settles. A failed refresh keeps the saved ID so a later save updates the existing profile.
- `.venv/Scripts/python.exe -m pytest tests/adapter/gui/test_ec2_rds.py tests/adapter/gui/test_shell.py --no-cov -q -p no:cacheprovider` → 70 passed. Ruff lint/format, scoped mypy and `git diff --check` passed. The follow-up changes are limited to GUI callback and button state. Existing Windows distribution rebuild remains the next delivery step.

## Pre-push verification

- `.venv/Scripts/python.exe -m pytest --no-cov -q -p no:cacheprovider` → 744 passed, 1 skipped. `detect-secrets scan` flagged no staged feature files, and `git diff --cached --check` passed.

## 2026-12-14 P1 re-review fixes

- S3 deletion and download preserve the exact object key, including whitespace. Batch download
  encodes Windows filename edge spaces and periods and escapes literal percent signs to avoid
  ambiguous local names. Tests cover similarly named objects, prefix expansion, and local paths.
- GUI-managed RDS start publishes the running handle only after post-launch work succeeds. A
  failure uses the same local process and SSM cleanup as explicit stop. The existing journal
  retains written entries when termination cannot be confirmed for restart or reauthentication.
- `.venv/Scripts/python.exe -m pytest tests/unit/application/test_s3_service.py tests/unit/application/test_rds_tunnel_service.py tests/adapter/gui/test_s3.py tests/adapter/gui/test_ec2_rds.py tests/adapter/cli/test_s3_cli.py tests/adapter/cli/test_rds_cli.py tests/adapter/test_error_mapper_completeness.py tests/adapter/test_log_catalog_completeness.py --no-cov -q -p no:cacheprovider -rs` → 160 passed, 1 skipped (Windows symlink privilege). The nine regression cases that failed before the fix now pass.
- With `PYTHONPATH=src`, `./scripts/check.ps1` passed the documentation, Ruff, and architecture
  stages, then stopped at the existing uv import-linter launcher error. Re-running the import
  checker with `.venv/Scripts/python.exe -c 'from importlinter.cli import lint_imports; lint_imports()'`
  passed both contracts. Scoped mypy and Bandit passed.
- Next for distribution: rebuild the Setup and Portable ZIP. Live AWS termination verification
  requires an approved non-production profile.

## 2026-12-15 active tunnel and repeat upload follow-up

- The earlier P1 cases were already closed. This follow-up prioritizes two remaining findings:
  unintended replacement of an offline fixed RDS relay and recovery of a live S3 mount with
  transfer errors and unflushed data.
- Keep an offline fixed relay selected and preserve it when saving unrelated edits. Starting the
  tunnel requires an explicitly selected online relay. Only render the all-profile active list
  when it contains rows, with enough viewport height for the first row and no standalone heading.
- Adding a previously completed or skipped source creates a new queue attempt at 0%. The row's
  explicit re-upload action keeps the prior destination. Both paths run fresh preflight and still
  require overwrite confirmation for an existing remote key. Progress and completion only mutate
  the active sources.
- The mount recovery action uses the existing authenticated-operation coordinator to refresh the
  original profile before sending credentials to the existing mount's control channel. It does
  not first disconnect the mount or discard its pending cache. The routine adds no ports,
  processes, migrations, or credential storage.
- Focused Qt/application tests passed (7 cases covering active row visibility, fixed relays,
  JAR re-uploads, forced refresh, and mount recovery). The tests use fake AWS and rclone services.
- With `UV_PROJECT_ENVIRONMENT=.venv-release-v105`, `./scripts/check.ps1` passed
  (774 tests passed, 1 skipped, and critical branch coverage at 100%). Scoped
  `git diff --check` passed. Windows distribution would require a new build.

## 2026-12-16 screen review follow-up

- At 1024 × 720, Home uses two columns and puts the permission rows behind an expandable
  control. S3 keeps the bucket, path and transfer actions above the scrolling tables.
  Compact queue widths leave the status, progress and row actions visible.
- RDS shows Start or Stop beside connection copy. The connected state is shown inline and
  the active row reserves enough space for its controls. EC2, Secrets and S3 reuse the existing
  profile dialog and provide distinct prompts for query state and recovery.
- Updates shows release notes when a newer release is returned, with an explicit install or
  manual Setup action. Tables and controls distinguish focus from selection. Logs hide details
  without a selected row and provide one filter reset action when there are no results.
- Screen changes reuse the existing application services, installer verification and AWS
  operations. The work adds no database migration, process or network dependency.
- Qt captures and geometry checks confirmed the Home and S3 controls at 1024 × 720, S3 toolbar
  visibility after scrolling, the unobstructed RDS row, and both update dialog states. Home
  also returned to a four-column grid at 1424 × 894. All QA used local fixtures.
- `scripts/check.ps1` with `UV_PROJECT_ENVIRONMENT=.venv-release-v105` and the current `src`
  on `PYTHONPATH` passed with 775 tests passed and 1 skipped. Critical branch coverage and
  security checks passed.
- The user approved publishing v1.0.8 as a stable release after the tagged build passes
  automatic verification. Windows 10/11 manual VM verification was unavailable and is
  disclosed in the release notes for this version.
