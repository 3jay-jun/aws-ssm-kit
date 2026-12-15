# Security Rules

- Protect long-lived credentials and session tokens with Windows DPAPI.
- After a successful identity-verified STS refresh, export only the temporary credentials to the
  current user's standard AWS shared credentials file under both `[aws-connect-{profile_id}]` and
  `[default]`. Preserve unrelated profiles, replace the file atomically, apply current-user-only
  access, and treat any parse, write, replace, or ACL failure as a visible authentication failure.
  This plaintext export is the explicit interoperability exception to DPAPI-only persistence;
  never export the long-lived profile credentials.
- Protect each application data/log directory with a non-inherited Windows DACL containing one
  inheritable full-control ACE for the current user. A SQLite database/sidecar or managed log
  created later may carry that ACE as inherited, but its effective DACL must still contain no
  other trustee; existing DB/sidecar/log files, DPAPI entropy, and diagnostic archives are
  explicitly restricted to the same current-user-only access. Treat every ACL application failure
  as a typed, user-visible application failure; never continue with a broader effective DACL.
- Never hardcode or commit Access Keys, Secret Keys, Session Tokens, MFA codes, Secret values, or real customer resource IDs.
- Never expose secrets in AWS Connect launcher/helper arguments, logs, fixtures, snapshots,
  tracebacks, or default CLI/GUI output. The upstream Session Manager Plugin requires
  `StreamUrl` and `TokenValue` in its final invocation contract; keep that unavoidable,
  short-lived exposure at the Plugin boundary only and never serialize or log the raw argv.
- Transfer the Plugin invocation to the external terminal helper only through an in-memory
  named pipe. Authenticate each launch with an independent 256-bit key; put only its
  current-user DPAPI ciphertext in the helper command line and create no key file.
- Apply one central masking policy before serialization and logging.
- Execution history allows the non-sensitive `reason` metadata field for RDS `max_duration`
  termination; existing masking and length bounds still apply.
- Validate identity against the configured Account and IAM user before reusing a token.
- Keep an MFA-deferred feature callable only in bounded process memory with its representation
  suppressed. Never serialize, persist, or log the callable, its captured request, or MFA code;
  cancellation, expiry, invalid input, capacity rejection, and the single resume all remove the
  corresponding pending state.
- Use least-privilege, non-production profiles for explicitly approved AWS smoke tests.
- Do not perform IAM changes, live S3 deletion, RDS data modification, or other destructive AWS operations in automated tests. Stubber may verify an exact-key `DeleteObject` request without contacting AWS.
- Credential deletion and overwrite require an explicit user action and clear target identification.
- Legacy INI import is two-step: preview exposes metadata only and apply requires explicit
  confirmation. The source file is read-only input and is never rewritten or deleted; imported
  credentials cross directly into DPAPI-protected persistence and are not returned in result DTOs.
- Diagnostic export reapplies central masking even when a historical log predates the current
  masking rule. Export destinations inside the live log directory are rejected.
- Activity records use a fixed metadata schema (`feature`, `target`, `result`, message code,
  correlation/operation ID). Command arguments, credentials, MFA input, Secret/file contents,
  `StreamUrl`, and `TokenValue` are not accepted by that schema; managed-log reads reapply the
  central masking policy before values reach either presentation adapter.
- Secrets Manager operation results remain `repr=False`. Default CLI and GUI views mask sensitive
  names and all plain-string/scalar values; raw values cross the
  presentation boundary only after an explicit CLI reveal/update, timed GUI reveal, or RDS
  endpoint-copy action, local editor dialog, or explicit whole-value copy. Whole-value copy uses the
  shared conditional 30-second clipboard clearing and never logs content. GUI reveal is cleared after 30 seconds, and a new lookup or profile change
  discards the previous result.
- SQLite `saved_secrets` stores profile-scoped Secret names/ARNs, raw Value, lookup mode and optional
  relay instance ID. This is an explicit product exception: Value is plaintext protected only by
  the existing current-user-only database DACL, is never written to logs/diagnostics, and is omitted
  from object repr. GUI edits update SQLite only and never call PutSecretValue.
- RDS local endpoint copy exposes only `127.0.0.1:<local-port>` and uses the same conditional
  30-second clipboard clearing policy; it never copies the RDS host or credentials implicitly.
- RDS endpoint copy reads only top-level `host` and `port`, populates an unsaved editor, and never
  persists any other Secret field. Clipboard values never enter SQLite or logs.
- A production package requires an approved, checksummed upstream Session Manager Plugin plus its
  LICENSE and NOTICE. Synthetic plugin inputs remain visibly `TEST-ONLY` and cannot satisfy the
  release build gate.
- S3 never requires `ListBuckets`; an optional catalog request may populate the Bucket selector and
  permission failure must fall back to direct Bucket/Prefix input. Object browsing and exact-key
  overwrite preflight use `ListObjectsV2`. Upload is preview-only until explicit confirmation, and an existing key also
  requires explicit overwrite consent. Local file contents are streamed in memory and are never
  persisted to SQLite, logs, diagnostics, or default CLI/GUI output. Single-object deletion requires
  an exact selected key and confirmation; prefix recursion and batch deletion are not implemented.
  A user-requested download writes to a temporary file beside the chosen destination and atomically
  replaces it only after GetObject succeeds; failed partial files are removed before reporting error.
- EC2 start and reboot are explicit, confirmed operations scoped to one selected instance. The app
  never exposes StopInstances or TerminateInstances, and records only masked structured metadata.
- EC2-mediated Secret lookup is an explicit opt-in path, never an automatic permission fallback.
  It targets one Online managed node with a fixed command template and validated Secret identifier,
  disables S3/CloudWatch command output. The returned plaintext may enter the approved `saved_secrets`
  SQLite record but not logs, diagnostics, repr, displayed command arguments, or clipboard history.
- When `ssm:SendCommand` is denied, the user may explicitly open an
  `AWS-StartInteractiveCommand` session. The app passes only the same fixed, validated lookup and a
  platform-specific shell continuation so the terminal remains open after the value is printed.
  Plaintext stays in the external terminal and is never captured by the app; arbitrary commands and
  unvalidated Secret identifiers remain prohibited.
- Detailed activity records accept only bounded structured error fields. Technical text is centrally
  masked before write, re-masked after read, and re-masked before copy; arbitrary tracebacks, command
  arguments and response payloads are excluded from the schema.

- EC2 connection history adds only profile ID and Region to the existing allowlisted activity schema.
  A dedicated success event is written after an ordinary external shell launch succeeds; failures,
  arbitrary notices, and Secret command terminals never establish EC2 connection history.
  EC2 tags remain read-only response metadata and are not copied to activity logs or status messages.

- Secrets JSON presentation is read-only and recursively uses the shared sensitive-name policy,
  including password/secret/token/key substrings. Raw reveal is an explicit 30-second action;
  hide-all and profile/result changes immediately revoke both field and JSON exposure.
  Per-value and raw/JSON/key-value copies reuse conditional 30-second clipboard clearing.
- Saved Secret last_retrieved_at contains only a successful lookup timestamp; SQLite migration 9
  defaults legacy rows to NULL. Local editing does not claim a new AWS lookup occurred.

- S3 file rename requires source GetObject, destination PutObject, and source DeleteObject (and
  applicable KMS permissions). Destination replacement is forbidden; source ETag guards copy/delete.
  Copy can change ACL ownership/storage defaults according to bucket policy; versioned buckets retain
  older versions as normal. Rename never recursively deletes prefixes or performs batch deletion.

## Structured execution history (2026-09-18)

- SQLite execution events contain typed status/phase, bounded masked diagnostic text and an allowlisted metadata JSON object. Credentials, Secret responses and arbitrary exception payloads are not accepted by operation instrumentation.
- The common sanitizer applies before both sinks and after SQLite reads. Metadata is bounded to 8 KiB input and allowlists profile/region/instance/bucket/key/file size/ports/retry data; the shared sensitive-key policy still redacts key fields.
- AWS after-call observers retain only service, action and Request ID, never response payloads. Only explicit permission codes produce PERMISSION; network/timeouts remain separate. Required IAM actions use API-to-permission mapping where names differ.
- GUI detail copy uses only the sanitized DTO projection. Python diagnostic tracebacks remain available with central masking applied to formatted exception/stack text. No raw traceback is placed in SQLite.

## Application updates

- Release checks read the fixed public GitHub repository over HTTPS and send no AWS or
  profile information. Setup downloads are bounded, use only approved GitHub download hosts,
  and must match the release asset's SHA-256 and length.
- The app launches Setup only if Windows reports a valid embedded Authenticode signature
  and the certificate matches the SHA-256 pin packaged with the installed app. The file is
  locked and verified again immediately before elevation. Signing private keys stay outside
  the worktree and the application payload.
- Unsigned builds can check and download, and users can visit the official release page.
  The app cannot launch an unsigned or mismatched installer. Certificate rotation requires an
  independently verified Setup to establish the new pin before subsequent in-app installs.

## WinFsp runtime installation (2026-10-13)

Runtime commands accept no arbitrary executable, MSI path or download URL. Only the bundled payload
matching the compiled runtime metadata is installed after hash/signer verification. Paths passed to
PowerShell are stdin data; scripts are fixed and UTF-8 encoded. MSI parameters use Windows argument
quoting. Verification holds a read handle denying payload replacement until Installer finishes.
GUI and CLI call the same service, and only Windows Installer receives runas elevation. Runtime CLI
bypasses profile/AWS/DPAPI initialization. No credentials or real resource IDs enter build artifacts,
installation diagnostics or release evidence. Removing the app does not remove shared drivers or
user data. App/Setup code signing is outside this change; do not label them signed releases.
