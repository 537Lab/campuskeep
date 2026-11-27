# Release acceptance checklist

Use this checklist before publishing a release or telling users the full workflow is ready. The current package is still being prepared; items marked pending are not guaranteed by the presence of source code or an offline test alone.

The separate [public-release security gate](../PUBLIC_RELEASE_CHECKLIST.md) is mandatory before making the repository public. The [data invariants](../DATA_INVARIANTS.md) and [Canvas Connector specification](../CANVAS_SYNC_SPEC.md) govern freshness and API behavior.

## Repository and distribution

- [ ] Confirm a clean, separately initialized public repository and review the exact staged Git tree.
- [ ] Scan the entire source tree and all Git history for credentials, personal paths, account/tenant IDs, private course data, email, recordings, logs, local databases, WAL/SHM files, generated validation fixtures, binaries, and cached data.
- [ ] Ensure `.gitignore` covers databases and journals, `.env`, Keychain/rclone config, model caches, local course files, recordings, transcripts, logs, exports, temporary upload files, and build products.
- [ ] Keep the first supported install macOS-first and source-based. Do not include a personally signed/prebuilt `.app`, rclone binary, model weights, user database, or personal Keychain data.
- [ ] Publish a license and supported Python/macOS version range; document third-party packages and licenses.
- [ ] Build and test from a fresh clone and a new empty data directory, not from the developer's existing installation.

## Canvas API and local-data boundaries

- [ ] Use synthetic Canvas fixtures for pagination, interrupted discovery, partial endpoints, HTTP 401/403/404/429/5xx, redirects, cross-origin links, malformed JSON, and expired credentials.
- [ ] Verify only HTTPS Canvas origins receive a Canvas Authorization header. Cross-origin downloads and redirects must never receive it.
- [ ] Verify secret-bearing URLs/response fields are scrubbed before snapshots, logs, generated summaries, cloud exports, and error messages.
- [ ] Verify course discovery follows the current user's enrollment and course states without hard-coded course IDs or semesters.
- [ ] Verify a failed endpoint, a partial list, or a missing course in an incomplete discovery run cannot create a deletion/missing conclusion.
- [ ] Verify only a successful complete source list may set `first_missing`; preserve prior local objects/files and write `unknown` when the cause cannot be proven.
- [ ] Verify old course data remains readable across term changes, withdrawal, completed/concluded courses, and later re-enrollment.
- [ ] Verify new/changed files are downloaded completely and checksummed, and user edits or existing course folders are never overwritten or removed.
- [ ] Confirm Canvas API policy/terms and each institution's local rules are documented.

## Source freshness, backup, and integrity

- [ ] Show source timestamps and per-endpoint `last_success` separately from index generation, summary generation, and upload time.
- [ ] A new index timestamp must never make stale Canvas data look fresh. Failed endpoints must show the last successful observation and a visible stale/attention state.
- [ ] Check freshness behavior at boundaries (for example, immediately below and above the configured stale threshold) and after a failed refresh.
- [ ] Back up the local database, raw snapshots, downloaded files, notes, `assistant_shared` user-exported classroom bundles, and user settings without copying credentials.
- [ ] Verify SQLite integrity and file hashes after a sync and after backup; simulate interruption during database writes and file downloads.
- [ ] Verify `--include-files` captures `assistant_shared` user-exported bundles and `--include-recordings` captures the configured original-recording directory without modifying source files.
- [ ] Perform one restore into a disposable directory and verify history, notes, user files, classroom bundles, and UI access.
- [ ] Verify upgrades replace only program files and never delete the data directory; verify uninstall and reset are separate, explicit operations.

## Integrations

- [ ] Confirm local-only mode exits successfully and shows a clear `disabled_local_only` cloud state.
- [ ] Confirm a cloud publish failure does not turn successful local Canvas collection into missing/empty data or delete remote files.
- [ ] Test local-folder export separately from remote rclone upload; do not label a local copy as a verified remote upload.
- [ ] For Google Drive or OneDrive via rclone, log in with a test account, upload one synthetic uniquely named file, perform remote checksum/readback, and record the remote state.
- [ ] Connect the same test drive separately to ChatGPT (or the current supported assistant app), then search and open that unique test file. Only this satisfies connector read-access acceptance; provider upload/checksum alone does not.
- [ ] Test cloud-token expiration/revocation and network failure while confirming the local library keeps working.
- [ ] Leave email disabled until a generic OAuth flow, least-privilege read-only scope, configurable mailbox query, local-only body cache, and no-mail-cloud-publish behavior are all tested.
- [ ] Leave AI providers disabled by default. For each supported provider, test an explicit consent path, Keychain secret retrieval, network/model error handling, per-content caching, content-version invalidation, budget limits, and redacted logs with synthetic text.
- [ ] Verify native Reminders build and permissions locally; test create/update/complete/remove and readback, including failure and reauthorization. No prebuilt personal-signed binary should be shipped.
- [ ] Verify ASR is actually distributable/configurable: document engine/model licenses, hardware support, model download location, offline behavior, pause/resume, source-hash identity, and transcript-as-unverified output. Do not claim transcription works until one synthetic audio acceptance test passes on a clean install.

## Usability and operations

- [ ] Verify the local web server binds to loopback only and cannot access arbitrary files outside its intended library roots.
- [ ] Test the default schedule, missed-run recovery after sleep, lid-close deferral, concurrent-run locking, and explicit failure notifications.
- [ ] Ensure “no changes” is only shown after a complete successful scan, not after a failed request or old cache read.
- [ ] Verify importance labels distinguish graded work, ungraded but important notices, general study material, optional material, and unverified items; positive Canvas points always retain the top priority.
- [ ] For model-generated steps, preserve source quotes and links; distinguish a quoted requirement from a suggestion.
- [ ] Verify all optional services can be disabled without breaking local Canvas sync or access to original English content.

## Release statement

Document the exact release version, supported platforms, checks completed, checks left pending, known API permission limits, and the boundary between tested features and experimental code. Never describe end-to-end GPT access, email ingestion, transcription, cloud synchronization, or native reminders as working solely because their modules are present.
