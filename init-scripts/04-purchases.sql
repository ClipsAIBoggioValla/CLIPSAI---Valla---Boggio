CREATE TABLE IF NOT EXISTS purchases (
    id                  UUID                        PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id             UUID                        NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    provider            VARCHAR(20)                 NOT NULL CHECK (provider IN ('stripe', 'mercadopago')),
    plan                VARCHAR(20)                 NOT NULL,
    credits             INTEGER                     NOT NULL,
    amount_cents        INTEGER                     NOT NULL DEFAULT 0,
    currency            VARCHAR(10)                 NOT NULL DEFAULT 'usd',
    status              VARCHAR(20)                 NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid', 'failed', 'refunded')),
    external_id         VARCHAR(255)                NOT NULL UNIQUE,
    idempotency_key     VARCHAR(100)                NOT NULL UNIQUE,
    created_at          TIMESTAMP WITH TIME ZONE    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMP WITH TIME ZONE    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_purchases_user_id ON purchases (user_id);