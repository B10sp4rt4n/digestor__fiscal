CREATE TABLE IF NOT EXISTS cima_delivery_events (
 sequence BIGSERIAL UNIQUE NOT NULL,
 company_id TEXT NOT NULL,
 event_id UUID NOT NULL,
 document_uuid UUID NOT NULL,
 payload_sha256 TEXT NOT NULL CHECK(payload_sha256 ~ '^[a-f0-9]{64}$'),
 payload_json TEXT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 acknowledgement_json TEXT,
 acknowledged_at TIMESTAMPTZ,
 PRIMARY KEY(company_id,event_id)
);
CREATE INDEX IF NOT EXISTS cima_delivery_pending ON cima_delivery_events(company_id,sequence) WHERE acknowledgement_json IS NULL;
