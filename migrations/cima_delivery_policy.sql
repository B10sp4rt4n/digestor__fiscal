-- Additive; no policy is created or enabled by this migration.
CREATE TABLE IF NOT EXISTS cima_delivery_policies (
 company_id TEXT NOT NULL,
 version TEXT NOT NULL,
 cotiza_tenant_id TEXT NOT NULL,
 target_company_id TEXT NOT NULL,
 emitter_rfc TEXT NOT NULL,
 issuer_username TEXT NOT NULL,
 enabled BOOLEAN NOT NULL DEFAULT false,
 effective_at TIMESTAMPTZ NOT NULL,
 expires_at TIMESTAMPTZ NOT NULL,
 PRIMARY KEY(company_id,version),
 CHECK(expires_at>effective_at)
);
CREATE TABLE IF NOT EXISTS cima_delivery_origins (
 company_id TEXT NOT NULL,
 draft_id TEXT NOT NULL,
 policy_version TEXT NOT NULL,
 origin_json TEXT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(company_id,draft_id),
 FOREIGN KEY(company_id,policy_version) REFERENCES cima_delivery_policies(company_id,version)
);
CREATE TABLE IF NOT EXISTS cima_delivery_journal (
 sequence BIGSERIAL UNIQUE NOT NULL,
 company_id TEXT NOT NULL,
 source_reference TEXT NOT NULL,
 document_uuid TEXT NOT NULL,
 xml_sha256 TEXT NOT NULL,
 payload_json TEXT NOT NULL,
 event_id UUID NOT NULL,
 payload_sha256 TEXT NOT NULL,
 PRIMARY KEY(company_id,source_reference),
 UNIQUE(company_id,event_id)
);
CREATE TABLE IF NOT EXISTS cima_delivery_exceptions (
 company_id TEXT NOT NULL,
 source_reference TEXT NOT NULL,
 code TEXT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(company_id,source_reference,code)
);
