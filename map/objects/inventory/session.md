---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2027-01-01
revision: 85410db395dc9d33cb92976f9d75237b126aac81
entity: api/tacticalrmm/accounts/views.py
---

# Dashboard session

The dashboard checks a saved sign-in before requesting inventory.

## Why this shape

A status check must never keep an idle browser signed in. Fetching an asset to test the session would renew the token and could expose inventory before validation.

## Shape

`GET /accounts/session/` accepts Knox authentication only and skips renewal. Success returns `authenticated` and `expires_in` in whole seconds, or null for a token without an expiry. A missing, revoked or expired credential fails authentication. A blocked dashboard, installer or agent identity cannot use this view. All responses set private, no-store caching.

## Connected to

The dashboard guard needs this route before it can open protected pages. Deploy the backend first, allow this route on the authenticated dashboard API, and revert the dashboard first on rollback.

## If you change this

- **Hits** Sign-in, reload, resume and foreground session verification.
- **Does not hit** The probe leaves normal Knox renewal, API keys, agent enrollment and proxy authentication unchanged.

## Surfaces

Only an expiry estimate leaves the API alongside the authentication result. Test the route with a synthetic login and verify that an expired token fails without fetching an asset.

## See

- [api/tacticalrmm/accounts/urls.py:6](../../../api/tacticalrmm/accounts/urls.py#L6)
- [api/tacticalrmm/accounts/views.py:56](../../../api/tacticalrmm/accounts/views.py#L56)
- [api/tacticalrmm/accounts/views.py:62](../../../api/tacticalrmm/accounts/views.py#L62)
- [api/tacticalrmm/accounts/test_dashboard_session.py:23](../../../api/tacticalrmm/accounts/test_dashboard_session.py#L23)
