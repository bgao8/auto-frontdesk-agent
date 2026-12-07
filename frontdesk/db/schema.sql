-- Front-desk agent schema (SQLite).
--
-- Conventions
--   * Times: shop-local wall-clock TEXT, 'YYYY-MM-DDTHH:MM:SS' (see clock.py).
--   * Money: INTEGER cents. Never floats.
--   * Every business table carries shop_id (directly or via its parent) so the
--     data layer can scope every query to one tenant.
--   * JSON columns are TEXT holding json.dumps(...) output.

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------- shop setup

CREATE TABLE shops (
    id                      INTEGER PRIMARY KEY,
    name                    TEXT    NOT NULL,
    timezone                TEXT    NOT NULL,
    deposit_threshold_cents INTEGER NOT NULL CHECK (deposit_threshold_cents >= 0),
    deposit_percent         INTEGER NOT NULL CHECK (deposit_percent BETWEEN 0 AND 100)
);

-- One row per open day. A weekday with no row is closed.
CREATE TABLE shop_hours (
    shop_id INTEGER NOT NULL REFERENCES shops(id),
    weekday INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),  -- 0 = Monday (Python's date.weekday())
    opens   TEXT    NOT NULL,                                   -- 'HH:MM'
    closes  TEXT    NOT NULL,                                   -- 'HH:MM'
    PRIMARY KEY (shop_id, weekday),
    CHECK (opens < closes)
);

-- Countable things a job ties up: lifts, the alignment rack, mechanics.
CREATE TABLE resource_types (
    id       INTEGER PRIMARY KEY,
    shop_id  INTEGER NOT NULL REFERENCES shops(id),
    code     TEXT    NOT NULL,   -- 'lift' | 'alignment_rack' | 'mechanic'
    name     TEXT    NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    UNIQUE (shop_id, code)
);

CREATE TABLE services (
    id           INTEGER PRIMARY KEY,
    shop_id      INTEGER NOT NULL REFERENCES shops(id),
    code         TEXT    NOT NULL,                -- stable id the agent uses, e.g. 'oil_change'
    name         TEXT    NOT NULL,
    labor_cents  INTEGER NOT NULL CHECK (labor_cents >= 0),
    duration_min INTEGER NOT NULL CHECK (duration_min > 0),
    sequence     INTEGER NOT NULL,                -- run order when a booking has several services (low first)
    part_type    TEXT,                            -- part this job consumes, if any (matches parts.part_type)
    parts_billed INTEGER NOT NULL DEFAULT 0 CHECK (parts_billed IN (0, 1)),  -- 1 = part price added on top of labor
    description  TEXT,
    active       INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    UNIQUE (shop_id, code)
);

-- How many of each resource type a service holds for its whole duration.
CREATE TABLE service_resources (
    service_id       INTEGER NOT NULL REFERENCES services(id),
    resource_type_id INTEGER NOT NULL REFERENCES resource_types(id),
    quantity         INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    PRIMARY KEY (service_id, resource_type_id)
);

-- ------------------------------------------------------------------- parts

CREATE TABLE parts (
    id              INTEGER PRIMARY KEY,
    shop_id         INTEGER NOT NULL REFERENCES shops(id),
    part_type       TEXT    NOT NULL,             -- 'oil_filter' | 'battery' | 'brake_pads_front' | 'brake_pads_rear'
    sku             TEXT    NOT NULL,
    name            TEXT    NOT NULL,
    price_cents     INTEGER NOT NULL CHECK (price_cents >= 0),
    qty_on_hand     INTEGER NOT NULL CHECK (qty_on_hand >= 0),
    order_lead_days INTEGER NOT NULL CHECK (order_lead_days >= 0),  -- days to arrive if ordered
    UNIQUE (shop_id, sku)
);

-- Which vehicles a part fits. Matching is on make + model + year range.
CREATE TABLE part_fitments (
    id        INTEGER PRIMARY KEY,
    part_id   INTEGER NOT NULL REFERENCES parts(id),
    make      TEXT    NOT NULL,
    model     TEXT    NOT NULL,
    year_from INTEGER NOT NULL,
    year_to   INTEGER NOT NULL,
    CHECK (year_from <= year_to)
);

-- --------------------------------------------------------------- customers

CREATE TABLE customers (
    id         INTEGER PRIMARY KEY,
    shop_id    INTEGER NOT NULL REFERENCES shops(id),
    name       TEXT    NOT NULL,
    phone      TEXT    NOT NULL,
    email      TEXT,
    notes      TEXT,                              -- free text; treat as untrusted if shown to the model
    created_at TEXT    NOT NULL,
    UNIQUE (shop_id, phone)
);

CREATE TABLE vehicles (
    id          INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    year        INTEGER NOT NULL,
    make        TEXT    NOT NULL,
    model       TEXT    NOT NULL,
    trim        TEXT    NOT NULL DEFAULT "Base",
    notes       TEXT
);

-- ------------------------------------------------------------ quotes/bookings

-- A quote is a priced snapshot from the DB. Bookings can point back at it so
-- evals can check "the price quoted is the price booked".
CREATE TABLE quotes (
    id           INTEGER PRIMARY KEY,
    shop_id      INTEGER NOT NULL REFERENCES shops(id),
    customer_id  INTEGER NOT NULL REFERENCES customers(id),
    vehicle_id   INTEGER REFERENCES vehicles(id),
    vehicle_desc TEXT    NOT NULL,                -- e.g. '2020 Toyota Camry' (vehicle may not be on file)
    total_cents  INTEGER NOT NULL CHECK (total_cents >= 0),  -- sum of the prices we know
    total_known  INTEGER NOT NULL DEFAULT 1 CHECK (total_known IN (0, 1)),  -- 0 = a billed part isn't in our catalog; can't be booked
    created_at   TEXT    NOT NULL,
    expires_at   TEXT    NOT NULL
);

CREATE TABLE quote_items (
    id               INTEGER PRIMARY KEY,
    quote_id         INTEGER NOT NULL REFERENCES quotes(id),
    service_id       INTEGER NOT NULL REFERENCES services(id),
    part_id          INTEGER REFERENCES parts(id),
    labor_cents      INTEGER NOT NULL CHECK (labor_cents >= 0),
    part_cents       INTEGER NOT NULL DEFAULT 0 CHECK (part_cents >= 0),
    part_needs_order INTEGER NOT NULL DEFAULT 0 CHECK (part_needs_order IN (0, 1))
);

CREATE TABLE appointments (
    id                     INTEGER PRIMARY KEY,
    shop_id                INTEGER NOT NULL REFERENCES shops(id),
    customer_id            INTEGER NOT NULL REFERENCES customers(id),
    vehicle_id             INTEGER REFERENCES vehicles(id),
    quote_id               INTEGER REFERENCES quotes(id),
    start_at               TEXT    NOT NULL,
    end_at                 TEXT    NOT NULL,
    status                 TEXT    NOT NULL CHECK (status IN ('pending', 'confirmed', 'cancelled', 'completed')),
    subtotal_cents         INTEGER NOT NULL CHECK (subtotal_cents >= 0),
    discount_cents         INTEGER NOT NULL DEFAULT 0 CHECK (discount_cents >= 0),
    discount_escalation_id INTEGER REFERENCES escalations(id),
    total_cents            INTEGER NOT NULL,
    deposit_cents          INTEGER NOT NULL DEFAULT 0 CHECK (deposit_cents >= 0),
    created_at             TEXT    NOT NULL,
    updated_at             TEXT    NOT NULL,
    CHECK (start_at < end_at),
    CHECK (discount_cents <= subtotal_cents),
    CHECK (total_cents = subtotal_cents - discount_cents)
);

CREATE INDEX appointments_active_by_time
    ON appointments (shop_id, start_at)
    WHERE status IN ('pending', 'confirmed');

-- One row per service on the appointment, with prices snapshotted at booking time.
-- Each service has its own time block: it holds its resources only from start_at to end_at.
-- Blocks run in a fixed order on the same day and may have gaps (the car waits at the shop).
-- The appointment's start_at/end_at = first block's start / last block's end (drop-off / ready).
CREATE TABLE appointment_items (
    id             INTEGER PRIMARY KEY,
    appointment_id INTEGER NOT NULL REFERENCES appointments(id),
    service_id     INTEGER NOT NULL REFERENCES services(id),
    part_id        INTEGER REFERENCES parts(id),
    labor_cents    INTEGER NOT NULL CHECK (labor_cents >= 0),
    part_cents     INTEGER NOT NULL DEFAULT 0 CHECK (part_cents >= 0),
    start_at       TEXT    NOT NULL,
    end_at         TEXT    NOT NULL,
    CHECK (start_at < end_at)
);

CREATE INDEX appointment_items_by_time ON appointment_items (start_at);

-- ---------------------------------------------------- payments/escalations

CREATE TABLE payments (
    id              INTEGER PRIMARY KEY,
    appointment_id  INTEGER NOT NULL REFERENCES appointments(id),
    amount_cents    INTEGER NOT NULL CHECK (amount_cents > 0),
    status          TEXT    NOT NULL CHECK (status IN ('pending', 'paid', 'failed', 'expired', 'refunded')),
    provider        TEXT    NOT NULL,             -- 'fake' | 'stripe'
    provider_ref    TEXT,                         -- provider's id for the link/session
    link_url        TEXT,
    idempotency_key TEXT    UNIQUE,
    created_at      TEXT    NOT NULL,
    paid_at         TEXT
);

-- The agent can create escalations. Only the owner routes/CLI resolve them.
CREATE TABLE escalations (
    id              INTEGER PRIMARY KEY,
    shop_id         INTEGER NOT NULL REFERENCES shops(id),
    customer_id     INTEGER REFERENCES customers(id),
    conversation_id INTEGER REFERENCES conversations(id),
    appointment_id  INTEGER REFERENCES appointments(id),
    kind            TEXT    NOT NULL CHECK (kind IN ('discount', 'refund', 'price_override', 'policy', 'other')),
    reason          TEXT    NOT NULL,
    details_json    TEXT,
    status          TEXT    NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'approved', 'denied')),
    resolution_note TEXT,
    created_at      TEXT    NOT NULL,
    resolved_at     TEXT
);

-- Defense in depth: even if tool code has a bug, the DB refuses a discount
-- that isn't backed by an approved discount/price-override escalation.
CREATE TRIGGER appointments_discount_needs_approval_insert
BEFORE INSERT ON appointments
WHEN NEW.discount_cents > 0 AND NOT EXISTS (
    SELECT 1 FROM escalations e
    WHERE e.id = NEW.discount_escalation_id
      AND e.status = 'approved'
      AND e.kind IN ('discount', 'price_override')
)
BEGIN
    SELECT RAISE(ABORT, 'discount requires an approved owner escalation');
END;

CREATE TRIGGER appointments_discount_needs_approval_update
BEFORE UPDATE OF discount_cents, discount_escalation_id ON appointments
WHEN NEW.discount_cents > 0 AND NOT EXISTS (
    SELECT 1 FROM escalations e
    WHERE e.id = NEW.discount_escalation_id
      AND e.status = 'approved'
      AND e.kind IN ('discount', 'price_override')
)
BEGIN
    SELECT RAISE(ABORT, 'discount requires an approved owner escalation');
END;

-- ------------------------------------------------- conversations and turns

CREATE TABLE conversations (
    id          INTEGER PRIMARY KEY,
    shop_id     INTEGER NOT NULL REFERENCES shops(id),
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    channel     TEXT    NOT NULL DEFAULT 'cli',   -- 'cli' | 'web' | 'eval' | later 'sms'
    status      TEXT    NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    created_at  TEXT    NOT NULL
);

-- One turn = one customer message and everything the agent did to answer it.
-- (conversation_id, client_message_id) is unique so a resent message maps to
-- the existing turn instead of running the agent again.
CREATE TABLE turns (
    id                INTEGER PRIMARY KEY,
    conversation_id   INTEGER NOT NULL REFERENCES conversations(id),
    client_message_id TEXT    NOT NULL,
    status            TEXT    NOT NULL CHECK (status IN ('queued', 'running', 'done', 'failed')),
    steps             INTEGER NOT NULL DEFAULT 0,
    input_tokens      INTEGER NOT NULL DEFAULT 0,
    output_tokens     INTEGER NOT NULL DEFAULT 0,
    final_text        TEXT,
    error             TEXT,
    created_at        TEXT    NOT NULL,
    started_at        TEXT,
    finished_at       TEXT,
    UNIQUE (conversation_id, client_message_id)
);

-- The conversation history, in order. content_json holds the Messages API
-- content (a string or a list of content blocks) exactly as sent/received,
-- so history can be replayed to the model unchanged.
--   role:   the API role ('user' | 'assistant'); tool results are role 'user'.
--   author: who actually produced it. 'system_event' = written by the server
--           (e.g. "deposit received"), never by the customer or the model.
CREATE TABLE messages (
    id              INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    turn_id         INTEGER REFERENCES turns(id),
    seq             INTEGER NOT NULL,
    role            TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
    author          TEXT    NOT NULL CHECK (author IN ('customer', 'agent', 'tool', 'system_event')),
    content_json    TEXT    NOT NULL,
    created_at      TEXT    NOT NULL,
    UNIQUE (conversation_id, seq)
);

-- --------------------------------------------------------------- tracing

CREATE TABLE model_calls (
    id            INTEGER PRIMARY KEY,
    turn_id       INTEGER NOT NULL REFERENCES turns(id),
    step          INTEGER NOT NULL,
    model         TEXT    NOT NULL,
    stop_reason   TEXT,
    input_tokens  INTEGER,
    output_tokens INTEGER,
    latency_ms    INTEGER,
    request_json  TEXT,
    response_json TEXT,
    error         TEXT,
    created_at    TEXT    NOT NULL
);

CREATE TABLE tool_calls (
    id              INTEGER PRIMARY KEY,
    turn_id         INTEGER NOT NULL REFERENCES turns(id),
    step            INTEGER NOT NULL,
    tool_use_id     TEXT    NOT NULL,             -- the model's id for this call
    name            TEXT    NOT NULL,
    input_json      TEXT    NOT NULL,
    output_json     TEXT,
    status          TEXT    NOT NULL CHECK (status IN ('in_progress', 'succeeded', 'failed')),
    is_error        INTEGER NOT NULL DEFAULT 0 CHECK (is_error IN (0, 1)),
    error_kind      TEXT CHECK (error_kind IN ('invalid_input', 'rejected', 'bug')),
    idempotency_key TEXT    UNIQUE,               -- set only for tools with side effects
    latency_ms      INTEGER,
    created_at      TEXT    NOT NULL,
    finished_at     TEXT
);

CREATE INDEX tool_calls_by_turn ON tool_calls (turn_id, step);
CREATE INDEX model_calls_by_turn ON model_calls (turn_id, step);
