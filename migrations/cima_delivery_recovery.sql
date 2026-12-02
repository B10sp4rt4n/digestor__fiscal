-- Inert, additive tracking. The fiscal audit itself stores the durable intent.
CREATE TABLE IF NOT EXISTS cima_delivery_recovery (
 company_id TEXT NOT NULL,
 audit_kind TEXT NOT NULL CHECK(audit_kind IN ('invoice','rep','revision','cancellation')),
 audit_id TEXT NOT NULL,
 subject_id TEXT NOT NULL,
 audit_sha256 TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','retry','review','materialized')),
 attempts INTEGER NOT NULL DEFAULT 0,
 last_error TEXT,
 next_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
 staged_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(company_id,audit_kind,audit_id)
);
CREATE TABLE IF NOT EXISTS cima_delivery_recovery_scan (
 company_id TEXT NOT NULL,
 audit_kind TEXT NOT NULL,
 last_id TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(company_id,audit_kind)
);
CREATE TABLE IF NOT EXISTS cima_delivery_recovery_attempts (
 company_id TEXT NOT NULL,
 audit_kind TEXT NOT NULL,
 audit_id TEXT NOT NULL,
 attempt INTEGER NOT NULL,
 outcome TEXT NOT NULL,
 error_code TEXT,
 observed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(company_id,audit_kind,audit_id,attempt),
 FOREIGN KEY(company_id,audit_kind,audit_id) REFERENCES cima_delivery_recovery(company_id,audit_kind,audit_id)
);
