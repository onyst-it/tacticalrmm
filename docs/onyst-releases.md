# ONYST TacticalRMM release numbering

Use `Major.Minor.Patch.Revision` in ONYST source tags, version displays, and signed release records. The first three fields follow the upstream version of the individual fork. The fourth starts at 1 for each upstream version and increases with each ONYST release. If a revision was signed, published, or withheld, advance to the next number. An upstream consolidation takes revision 0 on the new base, for example `2.12.1.0`. The first ONYST change on that base takes revision 1.

The table tracks source versions. Deployment, signatures and pilot evidence are recorded separately in the protected host runbook. The signed catalog and GitHub release assets determine which pilot versions have reached the fleet. See the [application release service](../ops/release/README.md) for the build and activation process.

| Fork | Upstream base | ONYST version | Version source |
| --- | --- | --- | --- |
| TacticalRMM backend | `1.6.1` | `1.6.1.16` | `TRMM_VERSION` and `ONYST_TRMM_REVISION` in `api/tacticalrmm/tacticalrmm/settings.py` |
| TacticalRMM dashboard | `0.101.65` | `0.101.65.13` | `version` and `onystRevision` in the dashboard's `package.json` |
| TacticalRMM agent | `2.12.0` | `2.12.0.17` | `version` in the agent's `main.go` and the Windows package metadata |

The dashboard shows the ONYST backend release next to Tactical RMM. Its tooltip shows both the upstream server version and the dashboard's own ONYST version. `GET /core/dashinfo/` exposes the application build as `onyst_trmm_version` and the upstream server version as `trmm_version`. `python manage.py get_config onystversion` prints the ONYST build. Upstream release notices and install-script compatibility use the original three-field settings. npm also uses the three-field dashboard package version.

See [Scoped Windows enrollment](onyst-enrollment.md) for the versioned installer policy and gateway rule.

## Release 2.12.0.16 validation

The coordinated January 2, 2027 source review covered agent 2.12.0.16, backend 1.6.1.14 and dashboard 0.101.65.12. Isolated backend validation passed 957 Django tests, 24 subtests and 11 release-service tests. The dashboard passed 18 tests and its production build. Agent fixtures covered account identity, incomplete setup, session deferral, encrypted receipts and update recovery. The Windows pilot confirmed the signed runtime, service startup, retained enrollment and dashboard connectivity. Live credential recovery remains a separate verification task.

## Prepare and verify a release

A push or merge to master approves the tested application pair for production. Force pushes and deletion of master are blocked, including for admins. Use a revert commit to undo a change. A local commit alone has no production effect.

1. Check the latest source tag and deployed revision before choosing release numbers. Increment the backend and dashboard independently when their source changes. Record both deployed versions when shipping them together.
2. For agent runtime changes, the [master completion job](https://github.com/onyst-it/rmmagent/blob/master/ops/signing/README.md) advances an unchanged published revision and requests fresh CI for the new head. When specifying a version explicitly, update `main.go`, `versioninfo.json`, `build/rmm.exe.manifest`, and `build/setup.iss` together. Run `go test . -run '^TestReleaseVersionMetadata$'`. When building a signed package with a linker-supplied version, use the same four-part value for the runtime, Windows resources, package name, and signed release manifest.
3. Use `onyst-v<four-part-version>` Git tags on the individual source commits. This prefix keeps ONYST source tags outside the inherited upstream `v*` publish patterns. Record the exact artifacts, hashes, and destinations separately in the deployment runbook. A source tag is independent of signing and rollout.
4. Master authorizes distribution to eligible update groups. For a pilot-only test, pin other groups before merging. Verify signatures, runtime versions and subsequent check-ins. Windows Installer compares three ProductVersion fields. Use the digest-pinned, signed runtime executable for revision-only updates on agents with rollback support. [Windows Installer ProductVersion](https://learn.microsoft.com/en-us/windows/win32/msi/productversion)

## Agent update recovery

- Agent 2.12.0.9 introduces the recovery service. Bootstrap older endpoints with a signed package and verify check-in on one device per operating system. Older eligible agents use the approved bridge before proceeding to the target.
- Publish the runtime itself with a SHA-256 pin for its platform and architecture. Windows uses `tacticalagent-v<version>-windows-<arch>.exe`. Linux and macOS use extensionless binaries. Record signing verification before adding the digest to the pilot policy.
- The old agent downloads and verifies the runtime before stopping anything. A separate OS-managed service keeps a verified copy of the old binary and a transaction record in `.agent-update` beside the installed executable. The new runtime must open its TRMM command subscription, send a check-in, and stay running before the supervisor records success.
- Rehearse a bad digest, a candidate that fails to start, a candidate that cannot reach TRMM, and reboot during the trial window on disposable Windows, Linux, and macOS installations. Confirm the previous version checks in and the local transaction records the rollback before expanding the policy.
- Check `.agent-update/transaction.json` and the OS service logs if a pilot rolls back. A successful rollback keeps the exact previous binary. Publish a new revision for a corrected candidate.

## Endpoint connection settings

Windows agents read their API origin, NATS hostname and optional custom certificate authority from `BaseURL`, `ApiURL` and `Cert` under `HKLM\\SOFTWARE\\TacticalRMM`. Enrollment supplies these values. Replacing the executable preserves them across upgrades and reboots. Version 2.12.0.16 does not automatically migrate an older installation to a different hostname. When migrating an endpoint, preserve its enrollment identity, verify both HTTPS and the NATS WebSocket route, and retain certificate validation using the appropriate trusted authority.

## Agent Updates

Settings → Agent Updates uses the private dashboard and requires a superuser. P1 takes precedence over P2 and P3. At equal priority, endpoint membership wins over client membership, then fleet membership. Overlaps at equal scope and priority are rejected. The All endpoints P3 group covers future registrations. Select endpoints on the Endpoints tab for a quick override. Pinning holds newer versions unless rollback is explicitly enabled. Preview is checked again on commit.

The signing host runs scripts/onyst-release-catalog.py --check or --sync. Only non-draft stable releases from onyst-it/rmmagent with matching GitHub asset, local file and signed SHA-256 manifest are eligible. Version 2.12.0.12 uses its original trusted deployment pins. The pinned host service signs successful Windows and Linux x64 builds. GitHub Actions verifies the signed receipt and downloads, publishes the stable release and records the digests in releases/approved.json. The existing publication job also supports explicit ledger repairs. Keep historical entries so the next agent contains the authorized rollback digests. No unbuilt commit is an update. Verify the catalog before activating the group policy.

The Agent Updates refresh button also requests verification immediately through the existing Celery worker. It does not need host command execution or a signing key. The administrator-only `POST /agents/assets/update-groups/catalog-sync/` queues one audited request. Concurrent clicks share that request, and the dashboard polls its matching status before reloading the list. Opening the dialog remains read-only. Recent requests are throttled and stale requests can be retried.

For new runtime versions, the worker fetches the fixed `release-proof.p7m` asset from the same stable GitHub release. It verifies the exact asset name, HTTPS URL, bounded size and GitHub digest before checking the CMS receipt against the pinned signing certificate. It then matches the approved GitHub ledger and source tag and streams both GitHub runtime downloads through SHA-256. The application does not fetch receipts from its own public origin. Previously trusted pins are retained and checked against current stable GitHub asset metadata, without requiring a newly added receipt asset. Expired unsigned CI artifacts do not prevent importing a signed release. Successful verification stores the catalog in the private database state and starts normal update reconciliation when automatic updates are enabled. Group priorities, pins, pauses and rollback consent still apply.

The dialog displays progress, failure and the last successful verification time. Failed downloads, missing OpenSSL, invalid signatures or changed digests retain the previous catalog. Neither a queued request nor a failed snapshot reload is shown as a confirmed refresh. The worker needs outbound HTTPS to the fixed release sources and an OpenSSL CMS verifier. The existing scheduled host verification remains available independently.

Agent 2.12.0.13 introduces GitHub downloads and explicit rollback to a previously approved recovery-capable build. The dispatcher keeps older clients on the legacy digest-pinned route until upgraded. PostgreSQL migration agents.0070 notifies the Celery beat listener on return from offline status, changed agent version, or changed platform or architecture. Ordinary heartbeats do not enqueue updates. The worker checks the live policy immediately. A next hop after a version change waits 12 seconds for the supervisor and resolves the policy again. Concurrent sends of the same source and signed target are suppressed for three minutes. The hourly pass at minute 35 remains a fallback if a notification was missed. Verify a single trmm_agent_update_checkin listener in pg_stat_activity and the matching trigger on agents_agent. Stable lower pins require separate rollback consent. A running replacement cannot be cancelled by changing a group.
