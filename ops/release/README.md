# Pull-based application releases

The backend and dashboard each build a commit-specific GitHub prerelease after their master checks pass. Only the publish job receives release write permission. The agent channel is separate. Keep signing, operator data, deployment configuration, runtime settings and host paths private.

The systemd timer invokes pull.py without a GitHub token. It checks the exact master revision, push run, workflow, prerelease, asset digest and archive contents. It replaces the cache in place, then atomically records a fingerprint covering both packages and workflow runs. A failed check removes readiness. This is GitHub-authenticated metadata and hashing. There is no independent artifact signature. Merging to master authorizes production. The optional site activator checks the exact heads, successful push runs and asset hashes again before any changed runtime is installed.

Install the reviewed tools as root-owned files under /usr/local/lib/onyst-trmm-release with both unit files in /etc/systemd/system. Use the service to poll and the timer to schedule it. The service has no Docker control, no inbound listener and no write access to the application. Keep the installed tools pinned. Never update the privileged components from a release payload.

On Linux run `python3 -B -m unittest discover` in this folder. The offline stage command takes a cache directory, an existing private destination and the reviewed fingerprint. It checks freshness, revalidates both packages and prepares an isolated release without executing application code.

## Fork workflow recovery

If a master push produces no workflow run, inspect the repository's Actions page while signed in as its maintainer. GitHub can disable inherited workflows at the fork level even when the repository permissions API reports Actions enabled and the workflow API reports an active workflow. The signed-in page provides an explicit re-enable control for this state. Review the configured workflows, use that control and confirm that the page reports Actions enabled.

After re-enabling, send a fresh reviewed push to master and verify that the resulting successful push run matches the current head. Preserve the normal candidate publication and pull-service checks. A previous commit's passing run cannot authorize a new head. A local test result or an accepted per-workflow enable API request does not establish that the fork-level pause is cleared.

## Site integration

A host administrator supplies an independent private profile, initial inventory and a root-owned site adapter for checks, rehearsed backup, pausing workers, resuming, application verification and recovery. See the protected host deployment guide for the exact controls. The public project contains no operational profile. The API requires ONYST_OVERVIEW_KEY_FILE in private Django settings, pointing to the existing backend-only protected read-only mount. Missing policy, key or valid two-factor session denies protected access.

The local review command checks for drift, mismatched artifacts, unexpected API files, dependency changes, migrations and static name collisions. Apply requires the exact verified fingerprint and a bounded time window. The installer retains previous static assets, the previous index, affected source files and a database backup. File removal, new runtime modules and schema changes outside the policy below require separate review.

### Warm worker drain

Install the reviewed `drain.py` independently alongside the pinned host tools. The private adapter marks its pause intent before invoking `python3 -I -B drain.py pause WORK BEAT WORKER --timeout 80`. The helper records protected state before effects, pins container IDs, stops the scheduler first and sends ordinary TERM to the worker with Docker's unlimited stop timeout. Active jobs finish and the broker retains queued work. It never purges jobs, revokes tasks or escalates to SIGKILL. A Docker CLI deadline can expire while the daemon continues the warm stop.

For a normal switch call `resume` with a 55-second budget. Resume repeats an ambiguous saved stop intent, waits for actual exit and restores only the originally running containers. Require the targeted worker's queue response before acceptance. Retain state on any failure.

After the controller restores previous files, the recovery hook must call `recover WORK BEAT WORKER --timeout 150` within its existing 180-second hook budget. A prior normal resume can leave the rejected application's code in the running worker's memory. Recovery therefore warm-stops scheduler then worker again before restarting the original services from the restored files. It keeps one immutable `recovery.before` snapshot in the protected state, records stop/restart intent before effects, and shares one absolute deadline across stopping and resuming. An interrupted stopping stage continues its warm stop. An interrupted resuming stage finishes the saved restart without stopping a recovered worker again. A completed recovery only checks original running states and worker readiness, and never restarts a subsequently stopped container.

A private adapter must distinguish a new pause marker with no helper state, which means no container mutation occurred, from a legacy pause that predates this helper. Keep that legacy recovery path explicit and preserve the original attempt directory. Never substitute normal resume for rollback recovery after files have been restored.

The helper is invoked only under the controller's existing locks. Application candidates cannot install it. Synthetic unit tests cover partial shutdown, identity drift and protected state. A real Celery/broker rehearsal must also cover active, reserved and scheduled jobs plus a timed-out stop followed by immediate recovery before changing a site's worker lifecycle.

## Compatible schema changes

Install the reviewed `compatible.py` alongside `promote.py`. Keep both pinned. A missing migration hook or receipt stops an expansion.

1. The classifier accepts a single linear chain in one installed app, up to eight new migration files and sixteen nullable scalar columns. The grammar excludes arbitrary Python, SQL, indexes, relationships, defaults, constraints and edits to existing migrations. The only exception is the exact reviewed accounts 0045 and 0046 pair pinned by both file hashes. The pair creates two independent viewer roles and preserves false database defaults for the prior application.
2. The backup hook restores a fresh dump in isolation. When `expansion.json` exists, pass its exact bytes to the pinned runner in an unprivileged copy of the previous Django environment. The rehearsal uses a local PostgreSQL socket, no external network and no deployment credentials. Require the digest-bound `schema-rehearsed` receipt before arming recovery.
3. After the worker pause, the site migration hook checks that receipt and runs the identical plan on the live database. The runner checks the previous migration leaf, all pending steps, transaction lock, expected columns and role grants. One PostgreSQL transaction covers all approved steps. Require the matching `schema-applied` receipt before installing any changed Python.
4. Resume the application, switch the dashboard index and verify database and application health before acceptance. On failure the controller restores previous application files and removes only matching added migrations. A transaction failure rolls back DDL and data. If the transaction already committed, the compatible columns and later writes remain. Inspect the evidence and reconcile migration history before a retry. Never replay a dump over live writes automatically.

Use no production credentials or application files in tests. The unprivileged pull job has no deployment privileges. Enable automatic activation by installing the reviewed activate.py alongside the site tools, onyst-trmm-activate.service and the pull unit drop-in. Use systemctl daemon-reload. The next successful poll starts an independent service. Keep the privileged code pinned on the host. The packaged API never supplies activation hooks.

## Production on master

A push or merge to master of either application fork authorizes the tested application pair for production. The controller skips byte-identical builds, retries busy locks on the next pull and stops on drift, unexpected schema or dependency changes, failed backup rehearsal or an already attempted fingerprint. It uses the existing 15-minute apply deadline, recovery timer and health checks. An interrupted attempt requires inspection of its evidence before retry. Check both units in the journal. A passing build alone does not prove activation.

Create /etc/onyst/hold-trmm-apps to pause new application activations. Removing it allows the next pull to reconcile current masters. A hold cannot cancel a running activation. The agent signing service is independent.
