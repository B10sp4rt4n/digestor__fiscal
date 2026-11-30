-- Additive and inert. Apply only with separately reviewed v2 activation.
CREATE TABLE IF NOT EXISTS cima_delivery_creation_keys (
 company_id TEXT NOT NULL,
 request_sha256 TEXT NOT NULL,
 draft_id TEXT NOT NULL,
 draft_sha256 TEXT NOT NULL,
 PRIMARY KEY(company_id,request_sha256),
 FOREIGN KEY(company_id,draft_id) REFERENCES cima_delivery_origins(company_id,draft_id)
);
CREATE TABLE IF NOT EXISTS cima_delivery_bindings (
 company_id TEXT NOT NULL,
 draft_id TEXT NOT NULL,
 event_id TEXT NOT NULL,
 event_sha256 TEXT NOT NULL,
 event_payload TEXT NOT NULL,
 confirmed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(company_id,draft_id,event_id),
 FOREIGN KEY(company_id,draft_id) REFERENCES cima_delivery_origins(company_id,draft_id)
);
