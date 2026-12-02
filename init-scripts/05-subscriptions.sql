-- Suscripciones recurrentes (Stripe Billing / MercadoPago Preapproval)
CREATE TABLE IF NOT EXISTS subscriptions (
    id                     UUID                        PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id                UUID                        NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    provider               VARCHAR(20)                 NOT NULL CHECK (provider IN ('stripe', 'mercadopago')),
    plan                   VARCHAR(20)                 NOT NULL,
    status                 VARCHAR(20)                 NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'active', 'trialing', 'past_due', 'canceled', 'paused', 'incomplete')),
    external_id            VARCHAR(255)                NOT NULL,
    external_customer_id   VARCHAR(255),
    current_period_end     TIMESTAMP WITH TIME ZONE,
    cancel_at_period_end   BOOLEAN                     NOT NULL DEFAULT FALSE,
    created_at             TIMESTAMP WITH TIME ZONE    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at             TIMESTAMP WITH TIME ZONE    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_subscriptions_provider_external_id UNIQUE (provider, external_id)
);
CREATE INDEX IF NOT EXISTS idx_subscriptions_user_id ON subscriptions (user_id);
