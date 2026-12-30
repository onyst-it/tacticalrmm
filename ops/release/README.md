# Pull-based application releases

The backend and dashboard each build a commit-specific GitHub prerelease after their master checks pass. Only the publish job receives release write permission. The agent channel is separate. Keep signing, operator data, deployment configuration, runtime settings and host paths private.

The systemd timer invokes pull.py without a GitHub token. It checks the exact master revision, push run, workflow, prerelease, asset digest and archive contents. It replaces the cache in place, then atomically records a fingerprint covering both packages and workflow runs. A failed check removes readiness. This is GitHub-authenticated metadata and hashing. There is no independent artifact signature. Merging to master authorizes production. The optional site activator checks the exact heads, successful push runs and asset hashes again before any changed runtime is installed.

Install the reviewed tools as root-owned files under /usr/local/lib/onyst-trmm-release with both unit files in /etc/systemd/system. Use the service to poll and the timer to schedule it. The service has no Docker control, no inbound listener and no write access to the application. Keep the installed tools pinned. Never update the privileged components from a release payload.

On Linux run `python3 -B -m unittest discover` in this folder. The offline stage command takes a cache directory, an existing private destination and the reviewed fingerprint. It checks freshness, revalidates both packages and prepares an isolated release without executing application code.

## Site integration

A host administrator supplies an independent private profile, initial inventory and a root-owned site adapter for checks, rehearsed backup, pausing workers, resuming, application verification and recovery. See the protected host deployment guide for the exact controls. The public project contains no operational profile. The API requires ONYST_OVERVIEW_KEY_FILE in private Django settings, pointing to the existing backend-only protected read-only mount. Missing policy, key or valid two-factor session denies protected access.

The local review command checks for drift, mismatched artifacts, unexpected API files, dependency changes, migrations and static name collisions. Apply requires the exact verified fingerprint and a bounded time window. The application process runs from the existing host deployment. The installer retains previous static assets, the previous index, affected source files and a database backup. A failed rollout restores the previous code without rewinding application data. Schema changes, file removal and new runtime files require a separate reviewed deployment.

Use no production credentials or application files in tests. The unprivileged pull job has no deployment privileges. Enable automatic activation by installing the reviewed activate.py alongside the site tools, onyst-trmm-activate.service and the pull unit drop-in. Use systemctl daemon-reload. The next successful poll starts an independent service. Keep the privileged code pinned on the host. The packaged API never supplies activation hooks.

## Production on master

A push or merge to master of either application fork authorizes the tested application pair for production. The controller skips byte-identical builds, retries busy locks on the next pull and stops on drift, unexpected schema or dependency changes, failed backup rehearsal or an already attempted fingerprint. It uses the existing 15-minute apply deadline, recovery timer and health checks. An interrupted attempt requires inspection of its evidence before retry. Check both units in the journal. A passing build alone does not prove activation.

Create /etc/onyst/hold-trmm-apps to pause new application activations. Removing it allows the next pull to reconcile current masters. A hold cannot cancel a running activation. The agent signing service is independent.
