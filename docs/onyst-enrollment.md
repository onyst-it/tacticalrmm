## Scoped Windows enrollment

The public installer route accepts two token formats. Both use 64 lowercase hexadecimal characters after the prefix. A prefix is a format check only. Authentication verifies a SHA-256 digest of the complete token.

- `onyst_trmm_` permits repeated new Windows amd64 workstation and server enrollments with no expiration. Client 2 and site 2 must both be named `RMM Auto-Joined`.
- `onyst_syncro_` is limited to the original hostname and role list. It has a separate verifier. A credential from one path never falls back to the other.
- No active verifier means no enrollment through that path. Other credential types continue to use the regular TRMM authentication chain.

Keep the existing HTTPS upstream and the exact installer location. The [NGINX example](../docker/installer-authorization.conf) shows the two accepted formats. The backend enforces permissions on both `/api/v3/installer/` and `/api/v3/newagent/`. Keep the new-agent endpoint behind the same HTTPS gateway. The server rejects duplicate hostnames, other platforms and supplied Mesh IDs. Existing MeshCentral onboarding verifies node identity separately.

The application reads `tacticalrmm/private/onyst-auto-joined.sha256` under the API directory, containing only the hexadecimal digest. The legacy policy remains in `tacticalrmm/private/syncro-enrollment.json` with its own `credential_sha256`, `site_id` and `targets` map of case-folded hostnames to roles. Protect both files from modification and restrict access to the backend. Do not commit credentials, verifiers or customer data. Keep the installer account active, unprivileged, without a role and blocked from dashboard login.

To revoke the reusable credential, withdraw its verifier. To rotate it, generate a fresh secret using 32 cryptographically random bytes, store the full new value in protected deployment settings and atomically replace only that verifier. Changing just the prefix is insufficient. Already enrolled agents have their own credentials. Before release run `pytest apiv3/test_enrollment.py` against a separate test database and validate the gateway with `nginx -t`.
