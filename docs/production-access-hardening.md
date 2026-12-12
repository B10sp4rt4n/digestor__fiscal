# Production access and operational continuity

The normal Cotiza draft, PDF, invoice, REP, cancellation and CIMA contracts are
preserved. The public signup and developer portal now default to disabled.
Existing accounts remain in place. A tenant name beginning with `sandbox-` is
not evidence that its account is disposable: the current Cotiza integration uses
such a tenant for its fiscal operations.

## Boundaries

- Each authenticated request checks the persisted user's active state, tenant
  and current role. A disabled account immediately loses access with existing
  JWTs. An older token cannot gain a user's newly elevated role.
- Only a superadmin can create another superadmin. Tenant admins retain normal
  account creation in their own tenant.
- Before invoice, REP, correction, cancellation or CSD operations reach the PAC,
  the emitter must belong to the target company. Configure the JSON variable
  `FISCAL_EMITTER_AUTHORIZATIONS` with tenant keys and arrays of authorized RFCs.
  The already configured `CIMA_DELIVERY_COMPANY_ID`/`CIMA_DELIVERY_EMITTER_RFC`
  pair remains valid for the existing integration. Drafts never grant permission.
- A strictly verified sandbox PAC retains its synthetic test flows. Calling a
  production URL with a `sandbox` label does not bypass issuer authorization.
- The direct raw-XML PAC endpoint requires superadmin; CSD management requires
  admin or superadmin and the company/emitter authorization. Cotiza's normal
  draft-to-stamp endpoint retains its operator/admin roles.
- JWT encoding moves to PyJWT, preserving HS256 signatures and claim names.
  Production startup refuses the default or short secret and anonymous/header
  authentication. Bootstrap refuses the default admin password when no account
  exists. Existing passwords are not rewritten by startup.
- SAT QR checks validate HTTPS, the SAT domain, public DNS addresses and every
  redirect before connecting. The optional legacy TLS path has the same rules.
- Requests are bounded before parsing. Defaults: PDF 10 MiB, ZIP 32 MiB,
  expanded ZIP 128 MiB/100 entries, CSD 1 MiB. The existing OCR reader retains
  its narrower 10 MiB document limit. Oversized requests return 413.
- Failed logins return 429 after 10 failures per account or 60 per IP within
  five minutes. Limits are per process; a deployment with several replicas also
  needs a shared edge limit. Successful integration logins do not consume it.

## Coordinated release

1. Publish Cotiza's one-time reauthentication on 401 before rotating the JWT key.
   Timeouts, conflicts and 5xx never trigger a replay of a fiscal operation.
2. Confirm the existing production service accounts and company/RFC mappings.
   Preserve the Cotiza issuer and the separate CIMA delivery principal. Review
   other accounts individually; do not disable accounts by their tenant prefix.
3. Set `DEVELOPER_SANDBOX_ENABLED=false`, `DEVELOPER_PORTAL_ENABLED=false`,
   `AUTH_CONNECTOR=jwt`, `AUTH_ALLOW_ANONYMOUS=false` in production. If a separate
   lab remains active, close its public signup as well and retain its legitimate
   existing service account.
4. Deploy Digestor with a health check and confirm startup before replacing the
   running instance. No new database migration is needed for this change.
5. Once clients can reauthenticate, rotate the signing key. This also revokes
   legacy tokens after a password change. Password changes alone do not revoke
   every previously issued JWT; deactivation does.
6. Verify closed signup and portal, anonymous 401, authenticated invoice reads,
   PDF and CSF operations and CIMA polling. Run fiscal acceptance in an isolated
   sandbox; never issue or cancel a real CFDI as a deployment smoke test.

The historical `PASS.txt` requires credential identification and rotation in
every actual consumer; removing a file or making the repository private does
not revoke an exposed credential. Never copy secrets into this document or PR.
