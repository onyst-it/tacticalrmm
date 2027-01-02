# Windows inventory, managed rotation and automation

Backend 1.6.1.9, dashboard 0.101.65.8 and agent 2.12.0.14 form a coordinated release. Before starting a new rotation, the backend checks for an explicit local opt-in in a Windows report received within the past two hours. Older agents and unconfigured endpoints remain idle. The endpoint checks its local setting again before acting. Pilot delivery leaves the shared release catalog unchanged.

For the next candidate release, see [PowerShell writeback for Windows agents](onyst-powershell-writeback.md) for field permissions, managed rotation requests, signed recovery records and the gateway route.

## Syncro System Info comparison

All eight sections were visible together on the reference Windows server. The comparison used the field names only. No customer recovery values belong in this document, search, examples or logs.

| Syncro section | TRMM Assets view | What it reports |
| --- | --- | --- |
| System Information | System Information | Tag as friendly name with hostname fallback, hostname, manufacturer, model, serial, PC form factor, WAN IP, last user, last boot, last check-in and power plan |
| Operating System | OS | Name, architecture, build, display release, install date, activation status and underlying OS details |
| Hardware | Hardware and detailed device tabs | Board product and manufacturer, BIOS date, CPU, total RAM, modules and graphics |
| Storage | Storage and Disks | System partition free size and percentage, physical drive model, vendor and capacity |
| BitLocker & TPM | BitLocker & TPM and Overview | TPM presence, readiness, spec, collection time, volume state with or without a drive letter, protection, encryption method and protector identifiers. Protected recovery records have separate access controls. |
| Networking | Networking, Network Config and Network Adapters | Adapter name, description, type, MAC, IPv4 and IPv6, subnet, gateway, DNS servers, DHCP and lease timestamps |
| Local Administrators | Local Administrators | Direct members of the built-in Administrators group by well-known SID, account type and name prefix. Nested groups are not expanded. A domain controller may report domain built-in membership. |
| Antivirus | Antivirus | Security Center registrations, active Defender and supported installed products, versions where available. An installed product alone does not prove active protection. |

The original 13 tabs are preserved. Seven additional summaries bring the total to 20 since OS already exists. A missing provider or missing version means unreported. It does not prove that the corresponding hardware or protection is absent.

## Windows Overview

The Custom Fields section has ONYST Local Admin PW, TPM Status, TPM Version, BitLocker C: Drive, BitLocker Keys and Ignore BitLocker Status. ScreenConnect GUID is omitted. The checkbox suppresses the Overview warning only. It does not suppress collection or change encryption.

The Windows agent sends an authenticated report after service startup and every hour after a successful report. A delivery failure retries after five minutes. Permit only POST /api/v3/windows-overview/ on the agent gateway. The server determines the endpoint from the agent token. Confirm the route is allowed before delivery. No Syncro module or PowerShell script is used. The original script's commented ticket creation remains inactive.

TPM readiness and encryption use the Windows [TPM provider](https://learn.microsoft.com/en-us/windows/win32/secprov/win32-tpm-isready) and [per-volume conversion state](https://learn.microsoft.com/en-us/windows/win32/secprov/getconversionstatus-win32-encryptablevolume). Encryption percentage alone is insufficient. Protector identifiers are metadata and cannot unlock the volume.

### Windows Overview permissions

The `accounts.0045_overview_view_roles` migration adds two independent permissions. It creates unassigned, read-only roles with the same names when those names are available. A pre-existing role with a matching name keeps its permissions. Check the actual flags before assigning a role.

Apply through `accounts.0046_overview_role_defaults` before resuming role edits. This migration keeps both PostgreSQL defaults false when older application code inserts a role. It leaves existing permissions and memberships unchanged. Rehearse the upgrade and confirm that an insert using the previous model gets neither permission.

For an application rollback, keep the expanded schema in place. Reversing 0045 removes permission values and retains the role names. A later upgrade deliberately leaves those names unprivileged. If a database rollback is necessary, preserve the assignment and permission audit and verify the restored roles separately.

In **Settings → Permissions Manager**, edit the user's role under **Windows Overview**. A user has one role. To keep existing access and add both permissions, enable both on the same role. Review all members of a shared role before saving. The two initial viewer roles include list access for navigation. Limit client or site visibility as appropriate before assigning them. TRMM treats an empty client and site selection as unrestricted visibility.

| Permission | Allows | Additional conditions |
| --- | --- | --- |
| View Local Admin Password | Request a confirmed password for the device's current client | The first release can shorten the weekly deadline to 24 hours. A viewer cannot take over the rotation worker's authority. |
| View BitLocker Recovery Keys | Request stored recovery records for the current client | Manual entry also requires Edit Agents. Missing records and a lack of access are separate states. |

Superuser accounts and roles marked Super User inherit both permissions. Viewing follows existing Windows asset visibility, including new registrations. No separate switch on an asset grants view access. List Agents, vault operator approval and a verified TRMM two-factor session are still required. The agent, installer accounts and general API tokens cannot use this dashboard session. A role cannot create a password or a recovery record.

Filter the audit log for **View Object** and **Windows Overview** to review explicit requests. An event records the user, target, timestamp, field and outcome. A release means the server returned a sealed record. It cannot confirm a successful local decryption. A dashboard refresh does not release a record. Denials, unavailable records and failures remain distinct. Never include response bodies, passwords or recovery codes in an audit log.

This change requires a database migration. Rehearse it with disposable data, check role name collisions, test both role combinations and test that a client transfer denies the previous client's records. Coordinate the backend and dashboard before activation.

### Recovery records and workgroup PCs

The agent checks every volume Windows exposes through Win32_EncryptableVolume on startup and at each hourly inventory, including mounted volumes without a drive letter. Windows [GetKeyProtectors](https://learn.microsoft.com/en-us/windows/win32/secprov/getkeyprotectors-win32-encryptablevolume) distinguishes numerical recovery protector IDs from TPM, startup and other protector IDs. A missing query result is unknown. A count of zero on an encrypted drive is a warning. Coverage follows stable identifiers across drive letter changes.

TRMM can accept existing encrypted recovery records without AD DS or Entra ID. It does not obtain a Windows recovery password from a drive. An independently authorized source of signed, already sealed records is required for automatic import. No such producer has been configured or verified. Do not retire an existing backup based only on successful inventory.

- The optional Windows source is the native, administrator-write-only HKLM\SOFTWARE\ONYST\BitLockerEscrow registry key. Enabled must be DWORD 1. Signer is a Base64 Ed25519 verification key. The only entries considered are signed ciphertext records named for a currently present numerical protector ID. Never put plaintext passwords, signing or decryption keys in the registry.
- TRMM_MANAGED_ADMIN_FILE must authorize the endpoint and its current client in agents, and map its agent ID to the corresponding source verification key in recovery_signers. The endpoint and backend both verify signatures. Authorized sources must bind each envelope to the assigned device, volume and protector, with a recipient key recoverable by the client. Signature checks establish provenance, not decryptability.
- Only signed envelopes that match the current volume and protector are eligible. A new protector appends a record. Repeated identical records cause no change. A conflict leaves the original intact and is reported for review. A missing drive never deletes stored records. Standard inventory and search omit the sealed payloads. Existing records remain client-scoped.
- The Windows dashboard shows per-volume coverage and distinguishes missing source, unavailable inventory, unsupported or missing protector, invalid signature and conflict. For a signed record rejected locally, only missing coverage may be visible to the server. Counts show stored matches and do not prove the records unlock the volumes. Verify restoration independently.
- Overview → BitLocker Keys → Manual fallback supports an individually authorized import. The browser seals it with the dedicated RSA-OAEP SHA-256 public key before submission. The hourly receipt time and the last change to recovery storage are separate timestamps. Missing or inaccessible volumes, or an offline device, must never be interpreted as a completed backup.

## Credential management

Both credentials are opt-in. Use one pilot with independent console recovery first. Do not initialize devices without an independently verified credential recovery path.

- The Windows account is the existing local account **onyst_admin.la**. No other username is a target. This feature does not create accounts, change group membership or disable built-in accounts. Domain controllers are excluded from local password setting.
- The protected file named by TRMM_MANAGED_ADMIN_FILE contains approved vault operator IDs. The separate device-to-client mapping still governs password management and the trusted signed-record source. Viewing existing records follows the role and client checks above.
- The endpoint opt-in lives under HKLM\\SOFTWARE\\ONYST\\CredentialRotation in the native registry view. Use administrator-only write access. The DWORD switches adminEnabled and rustdeskEnabled default to off when absent. AdminRecipientSPKI is the base64 DER public key for the local administrator envelope. It must be pinned locally. Do not send private keys to an endpoint or the backend.
- The managed vault supplies the public key for manual entry and wraps authorized records for one browser session. Keep vault keys in protected storage, separate from code-signing keys. Verify the restore procedure with isolated test records before relying on recovery.
- RustDesk retains the existing pilot allowlist, administrator IDs, verified device ID, approved client and library hashes, CLI opt-in and CortenDesk address-book scope. The stock RustDesk CLI can expose the password in process audit data. Do not enable it without accepting this exposure. Finish previous server-generated pending rotations before migration. The updated agent does not accept the former direct password-setting RPC.
- The backend issues no plaintext local administrator password. Only a sealed envelope is returned to the authorized dashboard session. A successful release of that envelope starts the timer, even if local decryption subsequently fails. The RustDesk dashboard already uses its existing dedicated operator-only reveal path.
- For confirmed local administrator passwords the backend uses the earlier of seven days from confirmation and 24 hours from first reveal. Older confirmed passwords count immediately. Only a successful change restarts the weekly clock. RustDesk keeps its independent 24-hour reveal timer with no weekly deadline.
- The worker observes reconnect events where the update listener is active. A one-minute sweep finds due work. An offline endpoint retains its deadline. After a local administrator session deferral the backend checks for newer heartbeats every five seconds. The same pending operation resumes after a fresh heartbeat. No failure alert is required for a session deferral. Transport failures retain a separate backoff.
- Renewals require an agent that supports password-only renewal and a verified existing account. They never fall back to provisioning. A missing or replaced account requires review. Keep the last confirmed value until a matching endpoint receipt confirms the change. Older agents cannot perform this renewal until updated.
- Immediately before applying, query every non-listener Windows session, including locked and disconnected sessions. Defer on an onyst_admin.la login, uncertain session information, failed process query or observed RustDesk connection manager. A process check is a conservative indicator, not an authoritative remote-session lock. A new login could race with the final check. Validate the installed RustDesk build and session lifecycle on the pilot before rollout.

### Interrupted rotation

1. The server creates a unique operation ID. The agent generates the new candidate and writes a DPAPI-protected registry journal before returning its prepared response. Registry storage is flushed. A failed save stops the change.
2. The server stores the staged encrypted record separately from the confirmed one. For local admin it receives only the public-key envelope. RustDesk requires the server vault for address book integration.
3. Only after durable staging does the server request apply. The agent checks sessions, applies the same saved candidate and persists an applied receipt. It immediately returns the receipt. A disconnect retries the same operation and retrieves the receipt. It never chooses a second candidate for a retry.
4. RustDesk must also synchronize with the approved address book. Failure at this stage retries only that sync. While confirmation is uncertain the dashboard withholds reveal.
5. The backend promotes the confirmed record and acknowledges the operation. The agent clears the candidate on commit. An interrupted commit can be acknowledged again safely.
6. A crash between the Windows password API succeeding and the local receipt being saved is different from a network interruption. The journal still holds the same candidate. A policy that prohibits reapplying it may require administrator recovery. Never delete the journal, replace a vault key or restore an older server snapshot independently during a pending change.

## Automation

- Settings → Automation Manager → Groups manages additive checks and scheduled tasks. Existing global, client, site and endpoint assignments still work. Patch and alert ownership remain on their original hierarchy. CortenDesk deployment scope is separate.
- New groups default off. Choose one or more policies. Combine client, site, Windows/Linux/macOS, device type, literal hostname or OS substring, tag, explicit endpoints and a visible custom-field condition. Rules use AND. Field comparisons support exact text, booleans and membership of a multi-select field. All endpoints requires explicit selection. Preview lists up to 30 names and the count before policy exclusions. Preview does not freeze future membership.
- Inheritance blocks, policy activity and exclusions apply. Duplicate policies apply once. When a Windows endpoint leaves a group the scheduler detaches its previously tracked task if no other assignment provides it. The shared task definition remains.
- Right-click Run Script → Queue when online or Bulk Actions → Run Script → Queue for each endpoint. Default expiry is 168 hours, with zero meaning no expiry. Default connection retry limit is three. Offline time does not use a retry. Queue output goes to endpoint History. Server-side, collector and note modes remain immediate only.
- Check Automation Manager → Script queue for the operator's last 500 jobs. Waiting jobs may be cancelled. A changed script, revoked permission or client/site move prevents dispatch. Never retry sent, unconfirmed automatically. Review endpoint History before requesting another run.

## Pilot and rollback

1. Back up the database, encryption configuration and previous images. Verify another administrator can recover the pilot. Check no legacy RustDesk rotation is pending.
2. Apply the two additive database migrations on an isolated staging copy. Verify the agent gateway route, Celery beat, workers and role checks. Keep groups and credential opt-ins disabled until validated.
3. Use a signed Windows test build on a non-domain-controller test device. Check TPM, both address families, administrator inventory, antivirus, two volumes and multiple protector IDs. Verify the uploaded encrypted records decrypt using the intended dedicated key. Test roles, client moves and stale reports.
4. Test network loss at preparation, endpoint application, address-book sync and commit. Validate locked, disconnected and active sessions and a genuine RustDesk session. Test the 24-hour timer using a controlled clock in isolation. Never advance production clocks.
5. Test an offline queue item with a harmless script on the pilot, cancellation, expiry and cross-client movement. Verify removal from a dynamic group removes its scheduled task without affecting another member.
6. To roll back, pause new work, disable groups, allow tracked schedule removals to finish and reconcile all pending rotations and credential copies. Retain protected records and journals. Restore compatible application versions only after reconciling endpoint state. Never reverse migrations containing the only protected recovery records.
