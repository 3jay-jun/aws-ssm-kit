# Reliability Rules

- S3 mount stop resets failed connections when no owned filesystem remains: stop the owned
  child, wait for drive removal, release its lease/control secret, and remove only clean
  recovery metadata. Dirty/unknown cache and its target binding survive for reconnect.
  An unowned cache is disconnected (not a connection error); another owner's lease remains
  an error. Edit, delete, and profile deletion still reject pending cache. Complete shutdown
  may preserve recovery cache once owned processes/drives have stopped; retained cache alone
  never blocks exit. Failure to stop a live owned connection still blocks exit.
- Every long-running operation exposes explicit state, progress, cancellation, and ownership.
- `AuthenticatedOperationCoordinator` is the Application-layer SSOT for EC2, RDS, Secrets,
  and S3 recovery: MFA resumes the exact original request at most once after successful refresh.
- Pending MFA challenges and their in-memory callables are capped at 128. After expired entries
  are swept, a full coordinator rejects only the new request with
  `auth.operation.capacity_exceeded`; it never invalidates an existing user dialog. A profile
  with reusable credentials bypasses challenge capacity.
- Token refresh is serialized per profile within a process and rechecks reusable credentials
  inside that profile lock, so concurrent requests issue STS at most once. Different profiles
  retain independent refresh locks and can proceed in parallel.
- Expired, malformed, undecryptable, or identity-mismatched cached sessions are disposable:
  delete the bad row and enter the normal MFA flow instead of terminating the feature.
- `AuthenticationService.status()` is an expiry-only local projection for GUI startup and never
  decrypts credentials or calls AWS. If an authenticated feature nevertheless returns
  `auth.mfa_required`, that feature result is authoritative: the shared coordinator explicitly
  discards only the cached temporary session and creates an MFA challenge. Protected long-lived
  profile credentials remain unchanged, and the original feature request resumes exactly once.
- SQLite uses a busy timeout, short transactions, and versioned migrations.
- Migration 13 adds tunnel duration with NOT NULL DEFAULT 12 and a 1/8/12/24 CHECK.
  RDS lifetime begins at each successful plugin launch. Only the deadline is held in memory;
  restart does not restore running state. GUI polls all owned profiles every 2 seconds and
  compares the UTC clock, including elapsed sleep time. Normal scheduling tolerance is about
  2 seconds, plus process/EndSession cleanup latency. No extra scheduler thread is introduced.
- RDS poll, manual stop and shutdown serialize ownership/cleanup with the same lock. A terminal
  snapshot is returned once; subsequent explicit stop of an absent operation remains not-found.
  Bounded CLI foreground waits reuse the managed process terminate/kill helper, then EndSession.
  Unbounded EC2 foreground execution is unchanged. Clean expiration returns `max_duration` and
  records stop metadata `reason=max_duration`; cleanup failures retain their typed errors.
- Check local port availability before starting the Session Manager Plugin.
- On cancel, failure, or normal exit, owned plugin processes and SSM sessions are cleaned up.
- If a GUI-managed RDS start fails after launching the plugin, stop the owned process and end
  the SSM session before returning the error. Keep the pending cleanup record when termination
  cannot be confirmed so the existing recovery path can retry it.
- A managed SSM runner retains temporary credentials only while its process is running. Launch or
  progress-observer failure reclaims the process and AWS session; poll, natural exit, explicit stop,
  and `EndSession` failure return one terminal snapshot and then remove all owned state. When more
  than one boundary fails, the first typed error remains authoritative and later cleanup failures
  are appended only as diagnostics.
- EC2 external sessions and GUI-owned RDS tunnels preserve the caller's single `OperationContext`
  identity, progress reporter, and cancellation token. Their public coordinators return one flat
  `OperationResult` whose value is a handle/result DTO, never another `OperationResult`.
- EC2 external terminal sessions transfer ownership to the user after the helper reports the
  real Plugin PID; GUI shutdown does not terminate them. GUI-owned RDS tunnels remain subject
  to `stop_all`, which attempts every owned tunnel even when an earlier cleanup fails.
  RDS port-forwarding Plugin processes use CREATE_NO_WINDOW with detached stdio.
  Closing the GUI to tray keeps tunnels alive; explicit quit waits for in-flight starts
  (cancelling pending MFA), then invokes the existing process/SSM cleanup for all profiles.
- The external terminal helper lets the already-started Plugin receive console `Ctrl+C` but ignores
  that signal itself, so interrupting a remote foreground command does not close the EC2 shell.
- Profile deletion queries both EC2 and RDS ownership sources before confirmation. Active deletion
  requires an explicit stop-and-delete choice, attempts both cleanup groups even if the first one
  fails, and never removes the profile when observation or cleanup is incomplete.
- External terminal handshake failures close the named-pipe listener and connection, stop the
  dispatch process when possible, and cause the untransferred AWS session to be ended.
- Retry only typed retryable failures; never retry authentication or permission failures blindly.
- A feature failure must not terminate unrelated GUI functions.
- `ListSecrets` is an optional, explicit metadata operation. Permission or network failure leaves
  direct name/ARN input and `GetSecretValue` available, so catalog access cannot gate lookup.
- EC2 inventory joins paginated EC2 and SSM responses by instance ID. Missing or stale SSM metadata is
  represented as Offline/Unknown; EC2 permission failure preserves the legacy SSM Online fallback.
- EC2 StartInstances and RebootInstances are asynchronous. After DryRun authorization and explicit
  confirmation, one request is issued, duplicate actions are blocked, and bounded polling reports
  convergence or a timeout that clearly states AWS may still be completing the request.
- SSM Run Command Secret lookup polls eventual-consistency states with a bounded timeout and supports
  cancellation. Failed, TimedOut, Cancelled and DeliveryTimedOut results become typed errors; no state
  is treated as success until one successful invocation yields a bounded output.
- The explicit Secret terminal fallback is tracked by the existing external EC2 session lifecycle.
  StartSession/document/plugin failures remain typed errors and show the required permission or
  manual recovery guidance without changing the current profile or Secret result.
- Optional S3 Bucket catalog failure changes only the selector to direct input and never disables
  saved locations, object listing, overwrite preflight or upload.
- S3 batch download expands selected prefixes with paginated listing, removes nested duplicate keys,
  preserves relative paths, and rejects destination traversal before transfer. Each file uses a
  uniquely named adjacent temporary file, commits only after GetObject succeeds, and
  removes partial files on failure or cancellation.
- S3 deletion and downloads use the exact selected object key. For local batch download paths,
  encode leading and trailing ASCII spaces as `%20`, trailing periods as `%2E`, and literal
  percent signs as `%25` so these names remain distinct on Windows.
- Correlation IDs connect user-visible errors and masked diagnostic logs.
- Log destination and level are versioned SQLite settings shared by GUI and CLI. Reconfiguration
  must install the new rotating handler successfully before the setting is committed, so an
  unwritable destination cannot strand the next process in a broken state.
- Application logs rotate at a bounded size/count. Diagnostic ZIP export copies only managed log
  files and reapplies the central masking policy while streaming every exported line.
- Recent-log views resolve only the configured log directory, accept fixed managed filenames,
  and cap file count, bytes read, field length, and returned rows. Missing, corrupt, or unreadable
  files are skipped without taking down the CLI or GUI.
- Portable executables always write mutable state below the per-user data directory; the extracted
  application directory is treated as read-only.
- S3 files at or above 16 MiB use explicit multipart upload with 8 MiB parts and one in-flight part,
  bounding transfer memory independently of file size. Cancellation is cooperative at part
  boundaries; cancel or any post-create failure attempts `AbortMultipartUpload` before returning.
  An abort failure is appended to the typed diagnostic cause without replacing the original error.
- S3 progress identifies the current final target URI. GUI shutdown waits for the owned upload's
  cancellation result, including multipart abort completion, before closing the application.
- S3 upload MFA cancellation clears both the pending authenticated operation and GUI task handle;
  a later GUI shutdown must therefore complete immediately rather than waiting on a finished task.
- S3 folder upload rejects symbolic links, preserves source-relative paths, and de-duplicates target
  keys before transfer. `SKIP_EXISTING` rechecks each target and transfers only absent keys, matching
  `aws s3 sync --no-overwrite` semantics without requiring an AWS CLI process.
- S3 transfer failures are never retried automatically. An explicit user retry creates a fresh
  operation and multipart upload, resets progress to zero, and reruns exact-key preflight so a
  previous partial success cannot be overwritten without renewed consent.

- S3 download preflight reports existing local files for explicit overwrite/skip/cancel. Default skip rechecks before transfer. Atomic commit refuses replacement unless overwrite was approved for an existing preflight target; newly appearing targets require another confirmation. Direct CLI downloads also refuse implicit replacement.
- Local upload previews run through GuiTaskRunner and use image downsampling (104×72 target, at most 20 MiB input and 16 million pixels). Unsupported or unreadable images retain type icons; metadata errors are shown on the card. Clearing/rebuilding cards cancels queued previews and ignores stale results.

- S3 per-item upload events supplement aggregate byte events; completion is emitted only after the
  gateway succeeds, so later failure cannot erase already completed rows. Retry uses fresh preflight.
- S3 rename uses CopyObject with destination IfNoneMatch and source CopySourceIfMatch, followed by
  DeleteObject IfMatch. This is not atomic: delete failure preserves both objects and surfaces a
  dedicated partial-completion error. Single-copy rename is limited to 5 GiB. No automatic retry.
  API contracts: [CopyObject](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/copy_object.html),
  [DeleteObject](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/delete_object.html).
- S3 GUI rejects stale listing/catalog/preflight results after navigation/profile changes. Queue
  mutation is blocked during preflight/transfer, and shutdown prevents a late preflight from uploading.

## RDS shutdown and recovery

- Full GUI exit stops app-owned local RDS processes, checks their local ports, and attempts every owned SSM session. Windows jobs close owned background processes when the app exits. External EC2 terminals retain their individual ownership.
- TerminateSession uses bounded SDK timeouts and a retry for transient failures. The GUI records RDS cleanup errors and completes exit. The private SQLite store holds profile identity, region, and the session ID until termination is confirmed. On launch and authentication, cleanup checks the original profile identity and retries with reusable credentials. Remote completion requires a response from AWS.

## SQLite execution history (2026-09-18)

- `execution_logs` is the primary GUI history source; file parsing is only a legacy compatibility API, not the production data source. Existing files are not imported or used to infer successful operations.
- Migration 10 adds indexed history. WAL, the existing 5-second busy timeout and short transactions preserve concurrent worker access. Current-user DACLs cover DB/WAL/SHM files.
- Retention is 30 days and at most 10,000 rows, enforced on insert; queries also exclude expired rows. File size/count rotation remains unchanged.
- Logging executes on the existing use-case workers. No queue, background daemon, or shutdown flush protocol is added. Progress bytes are not persisted; start, completion, cancellation, retry and meaningful diagnostics are.
- SQL filters run before LIMIT. Dates use the local day boundary, stored timestamps use UTC, query values are bound parameters.
- MFA rebind preserves correlation ID; individual operation IDs remain available for SQLite/file tracing.

- EC2 Terminal host reports CTRL_CLOSE_EVENT over authenticated local IPC before Windows
  closes the console. A bare pipe EOF remains failure 252; arbitrary nonzero plugin exits
  are not normalized. Native handler registration failure reclaims the plugin and reports 252.
- Successful external session exit plus a failed TerminateSession cleanup preserves a
  SUCCEEDED session with a separate warning. Other process/status failures remain errors;
  native/RDS managed-session cleanup policy is unchanged. EC2 records each reaped outcome once.
- EC2 startup polling uses existing asynchronous listing every 5 seconds, bounded to 10 minutes;
  it stops at running+SSM Online, errors, timeout, or profile/region changes.

## Offline WinFsp installation (2026-10-13)

One application runtime service is shared by GUI and runtime CLI, composed independently of profile
DB/DPAPI/AWS initialization. Native file version and registry driver type determine readiness.
Existing doctor ready semantics remain; core_ready and feature readiness distinguish optional mounting.
Pinned MSI hash and Authenticode signer are checked while holding a deny-write/delete file handle.
A machine mutex prevents duplicate installation, and live rclone processes defer shared-driver changes.
Only msiexec is elevated. COM is initialized on the installing worker. The GUI continues observing
long installs, defers complete quit, and never terminates Installer. Reboot markers use boot identity;
elevated Setup records a machine marker, an ordinary caller records a per-user runtime marker.
Profiles, logs and recovery caches are preserved across app upgrade/uninstall; shared WinFsp is retained.
Production publication requires exact candidate hashes, two-OS manual evidence and protected approval.
