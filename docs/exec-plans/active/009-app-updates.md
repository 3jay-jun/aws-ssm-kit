# Setup and in-app updates

- Upgrade in the registered installation directory. Distinguish fresh installation, upgrade,
  reinstall and downgrade before replacing files. Reuse Setup's live-process check.
- Offer on-demand release checks for the fixed GitHub repository. Stable releases are the default
  and prereleases are opt-in for each check. Portable builds link to their ZIP, and installed builds
  use Setup. No changes to the profile database, stored settings, DPAPI, logs or S3 cache.
- Download a complete Setup to user-private storage. Verify its release SHA-256, Windows
  Authenticode status and packaged publisher certificate pin before handing it to Windows.
  Reuse the existing graceful application shutdown. If signing is unavailable, offer the public
  release page. Legacy installers and known active external processes remain subject to Setup's guard.
- Verify upgrade UI/guards with the existing Inno compiler, acceptance cases with offline
  Application/adapter/Qt tests, and run the repository check gate. Live signed-install verification
  requires an approved code-signing certificate and a disposable Windows VM.

## Implementation and evidence

- The in-place Setup path uses the previous uninstall registration and serializes Setup instances.
  It checks running processes before replacing application files. The app's upgrade handoff uses
  its existing RDS and S3 cleanup path and restores the UI if cleanup or Windows elevation fails.
- `./scripts/check.ps1` passed all gates with 768 tests passed and 1 skipped. The additional scoped
  secret scan of the new files also passed.
- `build-package.ps1 -VendorDirectory ./vendor/session-manager-plugin -Version 1.0.6`,
  `test-package.ps1 -ZipPath <candidate>`, `build-installer.ps1 -PackageDirectory ./build/package/aws-connect`
  and `test-installer.ps1 -SetupPath <candidate>` built and smoke-tested the local Windows candidates.
- A disposable Inno script compiled the actual version comparison functions and checked numeric
  upgrades, reinstall, downgrades, preview version ordering and build metadata. It stopped before
  the install stage and did not touch the existing installation.
- A second read-only Inno check used the actual product ID and detected the existing v1.0.5
  uninstall registration, its registered directory and the upgrade action for v1.0.6.
  The final Setup and ZIP in `.test-app-update-package` matched their SHA-256 sidecars.
- The packaged CLI exposed `update check`. A public v1.0.5 Windows Setup download matched its
  78,809,725-byte release record and SHA-256, preserved the Windows Internet zone and was blocked
  from in-app launch without a publisher pin. The Windows verifier accepted the signed vendor
  fixture's real public pin and rejected a different pin.
- Side effects are on-demand HTTPS requests to GitHub and a single staged Setup under the existing
  user data root. No schema, credentials, settings, listener, service or profile migration was added.
- No local approved code-signing key was found. Next delivery step is a signed Setup built with
  the approved certificate and an in-place update/UAC check on a disposable Windows 10/11 VM.

## v1.0.6 delivery

- The user approved publishing v1.0.6 as an unsigned public prerelease. Use the tagged GitHub
  Actions candidate and match both package hashes before publishing. Record the unsigned
  installer and the remaining Windows 10/11 VM verification in the release notes.
