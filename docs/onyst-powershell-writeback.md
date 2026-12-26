# PowerShell writeback for Windows agents

Candidate release for backend `1.6.1.10`, dashboard `0.101.65.9` and agent `2.12.0.15`. This is a source and deployment guide. It does not establish that a live deployment is running.

## Set up a field

1. In TRMM Settings, open the core settings dialog, then **Custom Fields → Agents**. Create a **Checkbox** field named **Backup verified** or edit an existing field.
2. Enable **Allow PowerShell writeback** and save. A terminal icon marks an enabled definition. This allows every enrolled Windows endpoint to update its own value of that definition. Leave operator-maintained fields disabled. The switch defaults off and requires permission to manage custom fields.
3. Run from an approved PowerShell host as SYSTEM or an elevated administrator on an enrolled device.

```powershell
Import-Module $env:TRMMModule -ErrorAction Stop
Set-Asset-Field -Name 'Backup verified' -Value $true -PassThru
```

This follows [Syncro's field command](https://docs.syncrosecure.com/scripting-apis/scripts-reference). `Set-Asset-Field` is the exported alias for `Set-TRMMAssetField`. Use the full name in a shell that also imports Syncro. There is no ticket integration or dependency on Syncro. New TRMM tasks receive the module path immediately after a successful module install. An existing desktop session may need a new sign-in to pick up the machine variable. In a shell with the standard Windows module search path, `Import-Module ONYST.TRMM` also works.

## Write one field or a batch

```powershell
Import-Module $env:TRMMModule -ErrorAction Stop
Set-TRMMAssetField -Fields @{
    'Backup verified' = $true
    'Last check' = (Get-Date)
    'Disk free GB' = 82
    'Installed products' = @('Office', 'Browser')
} -PassThru

Set-TRMMAssetField -BuiltIn -Fields @{
    'Tag' = 'Loaner'
    'Warranty Expiration Date' = '2028-10-31'
    'Leased' = $true
    'Lease Term Months' = 24
    'Lease End Date' = '2028-10-31'
} -WhatIf
```

- Custom fields must already exist, have unique names ignoring case, and be enabled for writes. Text, numbers, checkboxes, single and multiple dropdowns and local date/times are supported. Use the configured option strings exactly. Use `$null` to clear an optional field. A multi-select accepts a string array, including `@()` to clear an optional selection. Date/time values use local wall time without a timezone suffix.
- `-BuiltIn` accepts only the five metadata fields in the example. `Description` is a legacy alias for `Tag`. For indefinite HaaS, submit `Leased = $true` and both term and end date as `$null`. A fixed lease needs both. Setting `Leased = $false` clears both. Native inventory, clients, sites, policy assignments, alert exclusions and shells cannot be overwritten this way.
- The backend blocks Tag or a custom field used in an enabled automation group. Treat all agent-submitted data as untrusted. Do not interpolate values into executable code or rely on them for authorization. Never store a secret in a generic field, whatever its name.
- One request contains 1–32 fields of one kind. All changes commit together. Repeating the same values returns `unchanged`. `-PassThru` returns only status and count. `-WhatIf` skips submission and does not validate server policy. An error throws. There is no offline plaintext queue. After a timeout inspect the field before retrying.

## Protected Overview fields

Use single-field calls, separately from ordinary batches. These commands cannot read a password or recovery number. Neither accepts plaintext. Dashboard authorization and reveal timers remain separate.

```powershell
Import-Module $env:TRMMModule -ErrorAction Stop
Set-Asset-Field -Name 'ONYST Local Admin PW' -Value Rotate -PassThru
```

`Request-TRMMLocalAdminRotation` does the same thing. The only accepted action is `Rotate`. It requests a change for the existing `onyst_admin.la` account. First initialize and verify managed rotation through the existing approved workflow. The backend requires an active authorized operator, a client match, fresh local opt-in and an active record. Add the authorized agent ID mapped to its numeric client ID under `script_rotation_agents` in the existing protected `TRMM_MANAGED_ADMIN_FILE` policy. This additional map is empty by default. It does not grant enrollment or reveal rights.

`queued` means the worker will pick up the request. `pending` preserves an existing change or reveal deadline. The backend rejects a new scripted rotation within 24 hours of the previous confirmation. A request does not itself change the password. The existing worker checks endpoint availability and opt-in. The endpoint defers for an active, locked or disconnected managed login or an uncertain session check. The existing journal and confirmation protocol handle lost replies. Verify confirmation in Overview. A scheduled request is never evidence of success.

```powershell
Import-Module $env:TRMMModule -ErrorAction Stop
Sync-TRMMWindowsOverview
# Supply records from the separately approved escrow provider.
Set-Asset-Field -Name 'BitLocker Keys' -Value $signedRecords -PassThru
```

`Sync-TRMMWindowsOverview` refreshes native TPM and volume status plus any already provisioned signed records available to the normal hourly reporter. `reported` confirms inventory delivery only. Check the protected coverage status separately. It does not extract recovery passwords, create protectors or configure a provider.

`Set-TRMMBitLockerRecord -Records $signedRecords` accepts the same array of 1–64 signed records. Each dictionary or object must contain exactly `volume`, `id`, `sealed` and `signature`. Volume and protector identifiers use uppercase GUIDs without braces. The approved provider supplies the encrypted envelope and signature in the existing ONYST escrow format. The existing local provider under `HKLM\SOFTWARE\ONYST\BitLockerEscrow` must have `Enabled` set to 1 and an approved `Signer` public key. The agent verifies the entire batch against that local signer before submission. The configured backend `recovery_signers` public key must match the device and the client must still match the approved policy. The server checks the last two hours of inventory, pins each entry to a device, volume and protector, and rejects the entire batch on any invalid or conflicting entry. Existing entries survive missing drives. Identical signed records can be retried. The write receipt confirms acceptance, not successful decryption. Confirm recovery with an approved restore test in isolation.

## Deployment and rollback

1. Compare the server's active managed-encryption and Overview changes against the source branches before merging. Preserve production-only changes, the current images and the protected configuration. Back up the database. Use a maintenance window for production changes.
2. Deploy the backend and run the additive `core.0057_customfield_allow_agent_write` migration with workers coordinated. Old code cannot supply the new non-null column on custom field creation. Add only `POST /api/v3/asset-fields/` to the existing authenticated agent gateway using the same backend as `POST /api/v3/windows-overview/`. Limit requests to 128 KiB, preserve the authorization header, disable body logging and keep other paths closed. Use the existing HTTPS hostname and a trusted certificate. Deploy the dashboard.
3. Verify the module is approved for the pilot's PowerShell host and endpoint protection. Sign the final module bytes before embedding when required, preserve those bytes and sign the final agent through the existing release process. A signed EXE alone does not sign a PowerShell module. Keep execution policy and endpoint protection in force. Hold the shared release catalog and pilot a single device through TRMM.
4. The standard installed Windows service maintains `%ProgramFiles%\WindowsPowerShell\Modules\ONYST.TRMM\ONYST.TRMM.psm1` and the machine variable `TRMMModule`. The module pipes UTF-8 JSON into the installed agent. The agent sends an authenticated HTTPS request using its own enrollment. No global API key, destination URL or endpoint selector is supplied by a script. No ticket functions are exported.
5. Verify a harmless checkbox, repeat for `unchanged`, then revoke permission and verify denial. Check Agent Overview and audit entries. Test protected writes only on a separately authorized pilot with a working independent recovery path. Confirm agent check-in, session guards, escrow coverage and a separate restore test before any wider rollout.
6. To stop writes, close the new gateway route and disable field permissions. Removing script authorization blocks new requests. Review outstanding rotations in the existing worker and allow any in-flight operation to reconcile. Do not delete the journal, policy or existing escrow. Restore the prior signed agent and web image as needed. For a full schema rollback save the permission choices, quiesce writes, reverse core 0057 using the matching backend, and restore the compatible backend. A downgrade to an older agent may leave the module and machine variable behind. Remove only a verified managed copy and matching variable, or leave them inactive until a supported agent is restored.

The route accepts agent token authentication only. Script targets are derived from the authenticated Windows device. Calls are limited to 60 per minute per agent under the configured DRF cache. A 403 indicates field or managed-record policy. A 409 indicates an ambiguous field, conflicting record, stale inventory or rotation cooldown. A 404 or 405 indicates a missing or unavailable route. A 429 indicates throttling. The field audit records changed identifiers and counts without payload values.
