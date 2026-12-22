-- =============================================================================
-- Truck Dede - PostgreSQL 16 bootstrap schema + idempotent seed data
-- =============================================================================
-- This file is auto-mounted by docker-compose into the postgres container at
-- /docker-entrypoint-initdb.d/init.sql and runs automatically on the FIRST
-- start of a fresh database volume only.
--
-- It can also be re-run manually at any time against an existing database:
--     psql "$DATABASE_URL" -f db/init.sql
--
-- All DDL uses CREATE ... IF NOT EXISTS and all seed rows use fixed UUIDs with
-- ON CONFLICT (id) DO NOTHING, so re-running this file is safe and never
-- duplicates or overwrites live data.
--
-- No extensions are required: gen_random_uuid() is built into PostgreSQL 13+.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- sellers: vehicle sellers approved (or pending) by an admin
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sellers (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(160) NOT NULL,
    phone_whatsapp  VARCHAR(32) UNIQUE,
    location        VARCHAR(160),
    notes           TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- vehicles: the truck / vehicle marketplace inventory
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS vehicles (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    make            VARCHAR(80) NOT NULL,
    model           VARCHAR(120) NOT NULL,
    year            INT NOT NULL,
    price_usd       NUMERIC(12,2) NOT NULL DEFAULT 0,
    mileage_km      INT,
    condition       VARCHAR(20) NOT NULL DEFAULT 'used'
                    CHECK (condition IN ('new', 'used')),
    transmission    VARCHAR(20),
    fuel            VARCHAR(20),
    location        VARCHAR(160),
    description     TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'available'
                    CHECK (status IN ('available', 'reserved', 'sold')),
    seller_id       UUID REFERENCES sellers(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- vehicle_photos: photo gallery per vehicle (caption + optional price override)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS vehicle_photos (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    vehicle_id      UUID NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
    url             TEXT NOT NULL,
    caption         TEXT,
    price_usd       NUMERIC(12,2) NULL,  -- overrides vehicles.price_usd when set
    sort_order      INT DEFAULT 0,
    is_primary      BOOLEAN DEFAULT false,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- seller_requests: inbound "I want to sell my truck" requests from WhatsApp
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS seller_requests (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    phone_whatsapp      VARCHAR(32),
    seller_name         VARCHAR(160),
    vehicle_make        VARCHAR(80),
    vehicle_model       VARCHAR(120),
    vehicle_year        INT,
    price_expectation   NUMERIC(12,2),
    photos              JSONB,           -- array of photo URLs / media ids
    location            VARCHAR(160),
    notes               TEXT,
    status              VARCHAR(20) NOT NULL DEFAULT 'new'
                        CHECK (status IN ('new', 'contacted', 'closed')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- transport_group_members: users who joined the transport group via the bot
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS transport_group_members (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    phone_whatsapp  VARCHAR(32) NOT NULL,
    name            VARCHAR(160),
    location        VARCHAR(160),
    active          BOOLEAN NOT NULL DEFAULT true,
    joined_at       TIMESTAMPTZ DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- user_locations: locations shared by users, optionally pinned to a vehicle
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_locations (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    phone_whatsapp  VARCHAR(32),
    vehicle_id      UUID REFERENCES vehicles(id),
    lat             DOUBLE PRECISION,
    lng             DOUBLE PRECISION,
    address         VARCHAR(255),
    source          VARCHAR(40) DEFAULT 'whatsapp',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- conversations: one row per WhatsApp conversation, holds Rasa-style state
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS conversations (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    phone_whatsapp  VARCHAR(32) UNIQUE NOT NULL,
    state           JSONB NOT NULL DEFAULT '{}',
    last_intent     VARCHAR(80),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- message_events: raw inbound / outbound message log (audit + analytics)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS message_events (
    id              BIGSERIAL PRIMARY KEY,
    conversation_id UUID REFERENCES conversations(id),
    direction       VARCHAR(4) CHECK (direction IN ('in', 'out')),
    channel         VARCHAR(20) DEFAULT 'whatsapp',
    intent          VARCHAR(80),
    text            TEXT,
    payload         JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- follow_ups: scheduled outbound follow-ups (Celery + Postgres broker)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS follow_ups (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID REFERENCES conversations(id),
    phone_whatsapp  VARCHAR(32),
    template        VARCHAR(40),
    scheduled_at    TIMESTAMPTZ,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'sent', 'cancelled', 'done')),
    attempts        INT NOT NULL DEFAULT 0,
    last_error      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at         TIMESTAMPTZ
);

-- -----------------------------------------------------------------------------
-- kpi_events: analytics event stream feeding PostHog + Metabase dashboards
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS kpi_events (
    id              BIGSERIAL PRIMARY KEY,
    event_type      VARCHAR(40)
                    CHECK (event_type IN ('reply', 'photo_sent', 'seller_request',
                                          'group_join', 'followup_sent')),
    conversation_id UUID,
    phone_whatsapp  VARCHAR(32),
    metadata        JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- =============================================================================
-- Indexes
-- =============================================================================

-- FK columns
CREATE INDEX IF NOT EXISTS idx_vehicles_seller_id            ON vehicles(seller_id);
CREATE INDEX IF NOT EXISTS idx_vehicle_photos_vehicle_id     ON vehicle_photos(vehicle_id);
CREATE INDEX IF NOT EXISTS idx_user_locations_vehicle_id     ON user_locations(vehicle_id);
CREATE INDEX IF NOT EXISTS idx_message_events_conversation_id ON message_events(conversation_id);
CREATE INDEX IF NOT EXISTS idx_follow_ups_conversation_id    ON follow_ups(conversation_id);

-- phone_whatsapp lookups
CREATE INDEX IF NOT EXISTS idx_seller_requests_phone         ON seller_requests(phone_whatsapp);
CREATE INDEX IF NOT EXISTS idx_tgm_phone                     ON transport_group_members(phone_whatsapp);
CREATE INDEX IF NOT EXISTS idx_user_locations_phone          ON user_locations(phone_whatsapp);
CREATE INDEX IF NOT EXISTS idx_follow_ups_phone              ON follow_ups(phone_whatsapp);

-- status columns
CREATE INDEX IF NOT EXISTS idx_vehicles_status               ON vehicles(status);
CREATE INDEX IF NOT EXISTS idx_seller_requests_status        ON seller_requests(status);
CREATE INDEX IF NOT EXISTS idx_sellers_status                ON sellers(status);
CREATE INDEX IF NOT EXISTS idx_follow_ups_status             ON follow_ups(status);

-- follow-up scheduling scan (Celery beat query pattern)
CREATE INDEX IF NOT EXISTS idx_follow_ups_scheduled_at       ON follow_ups(scheduled_at);

-- KPI analytics
CREATE INDEX IF NOT EXISTS idx_kpi_events_created_at         ON kpi_events(created_at);
CREATE INDEX IF NOT EXISTS idx_kpi_events_created_event_type ON kpi_events(created_at, event_type);
CREATE INDEX IF NOT EXISTS idx_kpi_events_event_type         ON kpi_events(event_type);

-- =============================================================================
-- Seed data (idempotent: fixed UUIDs + ON CONFLICT DO NOTHING)
-- =============================================================================

-- 1 approved seller -----------------------------------------------------------
INSERT INTO sellers (id, name, phone_whatsapp, location, notes, status) VALUES
    ('a1000000-0000-4000-8000-000000000001', 'TransCargo Ltd', '+15550100001',
     'Rotterdam, Netherlands', 'Long-standing fleet seller, 40+ trucks sold.', 'approved')
ON CONFLICT (id) DO NOTHING;

-- 6 trucks ---------------------------------------------------------------------
INSERT INTO vehicles (id, make, model, year, price_usd, mileage_km, condition,
                      transmission, fuel, location, description, status, seller_id) VALUES
    ('b2000000-0000-4000-8000-000000000001', 'Volvo', 'FH16', 2021, 145000.00, 320000, 'used',
     'automated manual', 'diesel', 'Rotterdam, Netherlands',
     'Flagship FH16 750, full service history, retarder + air suspension.', 'available',
     'a1000000-0000-4000-8000-000000000001'),
    ('b2000000-0000-4000-8000-000000000002', 'Mercedes-Benz', 'Actros', 2020, 120000.00, 410000, 'used',
     'automated manual', 'diesel', 'Antwerp, Belgium',
     'Actros 1845 LS, Euro 6, new tyres, ready for immediate dispatch.', 'available',
     'a1000000-0000-4000-8000-000000000001'),
    ('b2000000-0000-4000-8000-000000000003', 'Scania', 'R500', 2019, 98000.00, 520000, 'used',
     'manual', 'diesel', 'Hamburg, Germany',
     'R500 6x2, well maintained, recent brake overhaul, cruise control.', 'available',
     'a1000000-0000-4000-8000-000000000001'),
    ('b2000000-0000-4000-8000-000000000004', 'Isuzu', 'NPR', 2022, 32000.00, 45000, 'new',
     'manual', 'diesel', 'Nairobi, Kenya',
     'NPR box truck, 3.5t GVW, low delivery mileage, warranty included.', 'available',
     'a1000000-0000-4000-8000-000000000001'),
    ('b2000000-0000-4000-8000-000000000005', 'Ford', 'Transit', 2021, 21500.00, 78000, 'used',
     'manual', 'diesel', 'Lagos, Nigeria',
     'Transit LWB panel van / light commercial, single owner.', 'available',
     'a1000000-0000-4000-8000-000000000001'),
    ('b2000000-0000-4000-8000-000000000006', 'Tata', 'LPT 1613', 2018, 18000.00, 145000, 'used',
     'manual', 'diesel', 'Mumbai, India',
     'LPT 1613 tipper, 10t payload, robust city/construction use.', 'reserved',
     'a1000000-0000-4000-8000-000000000001')
ON CONFLICT (id) DO NOTHING;

-- 15 vehicle photos (2-3 per truck, price_usd NULL = inherit vehicle price) ---
INSERT INTO vehicle_photos (id, vehicle_id, url, caption, sort_order, is_primary) VALUES
    ('c3000000-0000-4000-8000-000000000001', 'b2000000-0000-4000-8000-000000000001', 'https://picsum.photos/seed/truck1a/800/600', 'Volvo FH16 front view', 0, true),
    ('c3000000-0000-4000-8000-000000000002', 'b2000000-0000-4000-8000-000000000001', 'https://picsum.photos/seed/truck1b/800/600', 'FH16 cabin interior', 1, false),
    ('c3000000-0000-4000-8000-000000000003', 'b2000000-0000-4000-8000-000000000001', 'https://picsum.photos/seed/truck1c/800/600', 'FH16 engine bay', 2, false),
    ('c3000000-0000-4000-8000-000000000004', 'b2000000-0000-4000-8000-000000000002', 'https://picsum.photos/seed/truck2a/800/600', 'Mercedes-Benz Actros side', 0, true),
    ('c3000000-0000-4000-8000-000000000005', 'b2000000-0000-4000-8000-000000000002', 'https://picsum.photos/seed/truck2b/800/600', 'Actros dashboard', 1, false),
    ('c3000000-0000-4000-8000-000000000006', 'b2000000-0000-4000-8000-000000000002', 'https://picsum.photos/seed/truck2c/800/600', 'Actros tyres (new)', 2, false),
    ('c3000000-0000-4000-8000-000000000007', 'b2000000-0000-4000-8000-000000000003', 'https://picsum.photos/seed/truck3a/800/600', 'Scania R500 front', 0, true),
    ('c3000000-0000-4000-8000-000000000008', 'b2000000-0000-4000-8000-000000000003', 'https://picsum.photos/seed/truck3b/800/600', 'R500 cargo area', 1, false),
    ('c3000000-0000-4000-8000-000000000009', 'b2000000-0000-4000-8000-000000000004', 'https://picsum.photos/seed/truck4a/800/600', 'Isuzu NPR box truck', 0, true),
    ('c3000000-0000-4000-8000-000000000010', 'b2000000-0000-4000-8000-000000000004', 'https://picsum.photos/seed/truck4b/800/600', 'NPR cab', 1, false),
    ('c3000000-0000-4000-8000-000000000011', 'b2000000-0000-4000-8000-000000000005', 'https://picsum.photos/seed/truck5a/800/600', 'Ford Transit panel van', 0, true),
    ('c3000000-0000-4000-8000-000000000012', 'b2000000-0000-4000-8000-000000000005', 'https://picsum.photos/seed/truck5b/800/600', 'Transit cargo interior', 1, false),
    ('c3000000-0000-4000-8000-000000000013', 'b2000000-0000-4000-8000-000000000006', 'https://picsum.photos/seed/truck6a/800/600', 'Tata LPT tipper', 0, true),
    ('c3000000-0000-4000-8000-000000000014', 'b2000000-0000-4000-8000-000000000006', 'https://picsum.photos/seed/truck6b/800/600', 'LPT dump body', 1, false),
    ('c3000000-0000-4000-8000-000000000015', 'b2000000-0000-4000-8000-000000000006', 'https://picsum.photos/seed/truck6c/800/600', 'LPT chassis', 2, false)
ON CONFLICT (id) DO NOTHING;
-- 3 pending seller requests ----------------------------------------------------
INSERT INTO seller_requests (id, phone_whatsapp, seller_name, vehicle_make, vehicle_model,
                             vehicle_year, price_expectation, photos, location, notes, status) VALUES
    ('d4000000-0000-4000-8000-000000000001', '+15550100101', 'John Mensah',
     'Volvo', 'FM', 2017, 45000.00,
     '["https://picsum.photos/seed/srq1a/800/600", "https://picsum.photos/seed/srq1b/800/600"]',
     'Accra, Ghana', 'Single owner, full service history, needs minor bodywork.', 'new'),
    ('d4000000-0000-4000-8000-000000000002', '+15550100102', 'Fatima Al-Sayed',
     'Hino', '500 Series', 2019, 62000.00,
     '["https://picsum.photos/seed/srq2a/800/600"]',
     'Dubai, UAE', 'Refrigerated box body, asking firm price.', 'new'),
    ('d4000000-0000-4000-8000-000000000003', '+15550100103', 'Piotr Nowak',
     'DAF', 'XF 480', 2016, 38000.00,
     NULL,
     'Warsaw, Poland', 'High mileage but engine recently rebuilt.', 'contacted')
ON CONFLICT (id) DO NOTHING;

-- 5 transport group members -----------------------------------------------------
INSERT INTO transport_group_members (id, phone_whatsapp, name, location, active) VALUES
    ('e5000000-0000-4000-8000-000000000001', '+15550100201', 'Kwame Boateng', 'Accra, Ghana', true),
    ('e5000000-0000-4000-8000-000000000002', '+15550100202', 'Maria Garcia', 'Madrid, Spain', true),
    ('e5000000-0000-4000-8000-000000000003', '+15550100203', 'Ahmed Hassan', 'Cairo, Egypt', true),
    ('e5000000-0000-4000-8000-000000000004', '+15550100204', 'Grace Wanjiru', 'Nairobi, Kenya', true),
    ('e5000000-0000-4000-8000-000000000005', '+15550100205', 'Lucas Muller', 'Hamburg, Germany', false)
ON CONFLICT (id) DO NOTHING;

-- 8 user locations --------------------------------------------------------------
INSERT INTO user_locations (id, phone_whatsapp, vehicle_id, lat, lng, address, source) VALUES
    ('f6000000-0000-4000-8000-000000000001', '+15550100001', 'b2000000-0000-4000-8000-000000000001', 51.9244, 4.4777, 'Waalhaven, Rotterdam, Netherlands', 'whatsapp'),
    ('f6000000-0000-4000-8000-000000000002', '+15550100001', 'b2000000-0000-4000-8000-000000000002', 51.2194, 4.4025, 'Port of Antwerp, Belgium', 'whatsapp'),
    ('f6000000-0000-4000-8000-000000000003', '+15550100001', 'b2000000-0000-4000-8000-000000000003', 53.5511, 9.9937, 'Hafencity, Hamburg, Germany', 'whatsapp'),
    ('f6000000-0000-4000-8000-000000000004', '+15550100001', 'b2000000-0000-4000-8000-000000000004', -1.2921, 36.8219, 'Industrial Area, Nairobi, Kenya', 'whatsapp'),
    ('f6000000-0000-4000-8000-000000000005', '+15550100201', NULL, 5.6037, -0.1870, 'Kumasi, Ghana', 'whatsapp'),
    ('f6000000-0000-4000-8000-000000000006', '+15550100202', NULL, 40.4168, -3.7038, 'Madrid, Spain', 'whatsapp'),
    ('f6000000-0000-4000-8000-000000000007', '+15550100203', NULL, 30.0444, 31.2357, 'Cairo, Egypt', 'whatsapp'),
    ('f6000000-0000-4000-8000-000000000008', '+15550100101', NULL, 5.6037, -0.1870, 'Osu, Accra, Ghana', 'manual')
ON CONFLICT (id) DO NOTHING;

-- 3 conversations with state ----------------------------------------------------
INSERT INTO conversations (id, phone_whatsapp, state, last_intent) VALUES
    ('0a700000-0000-4000-8000-000000000001', '+15550100201',
     '{"stage": "buyer", "collected": {"make": "Volvo", "model": "FH16", "budget_usd": 150000}, "menu_context": null}',
     'request_photos'),
    ('0a700000-0000-4000-8000-000000000002', '+15550100101',
     '{"stage": "seller", "collected": {"vehicle_make": "Volvo", "vehicle_model": "FM", "vehicle_year": 2017}, "menu_context": "sell"}',
     'provide_seller_details'),
    ('0a700000-0000-4000-8000-000000000003', '+15550100202',
     '{"stage": "location", "collected": {}, "menu_context": null}',
     'share_location')
ON CONFLICT (id) DO NOTHING;
-- ~20 message events ------------------------------------------------------------
INSERT INTO message_events (id, conversation_id, direction, channel, intent, text) VALUES
    (900001, '0a700000-0000-4000-8000-000000000001', 'in',  'whatsapp', 'greet',                 'Hi'),
    (900002, '0a700000-0000-4000-8000-000000000001', 'out', 'whatsapp', 'greet',                 'Welcome to Truck Dede! Reply 1 to buy, 2 to sell, 3 to join the transport group, 4 to share your location.'),
    (900003, '0a700000-0000-4000-8000-000000000001', 'in',  'whatsapp', 'main_menu',             '1'),
    (900004, '0a700000-0000-4000-8000-000000000001', 'out', 'whatsapp', 'main_menu',             'Great! Tell me the make and model you are looking for, or say "show trucks".'),
    (900005, '0a700000-0000-4000-8000-000000000001', 'in',  'whatsapp', 'request_photos',        'Show me Volvo FH16 trucks'),
    (900006, '0a700000-0000-4000-8000-000000000001', 'out', 'whatsapp', 'show_photos',           'Volvo FH16 2021 - $145,000 - Rotterdam, NL. Photos: https://picsum.photos/seed/truck1a/800/600'),
    (900007, '0a700000-0000-4000-8000-000000000001', 'in',  'whatsapp', 'ask_question',          'What is the mileage?'),
    (900008, '0a700000-0000-4000-8000-000000000001', 'out', 'whatsapp', 'answer_question',       'The Volvo FH16 2021 has done 320,000 km and comes with full service history.'),
    (900009, '0a700000-0000-4000-8000-000000000002', 'in',  'whatsapp', 'greet',                 'Hello, I want to sell my truck'),
    (900010, '0a700000-0000-4000-8000-000000000002', 'out', 'whatsapp', 'greet',                 'Welcome to Truck Dede! Reply 1 to buy, 2 to sell, 3 to join the transport group, 4 to share your location.'),
    (900011, '0a700000-0000-4000-8000-000000000002', 'in',  'whatsapp', 'main_menu',             '2'),
    (900012, '0a700000-0000-4000-8000-000000000002', 'out', 'whatsapp', 'main_menu',             'Sure! Please share your name, the truck make/model/year, your location, and photos if you have them.'),
    (900013, '0a700000-0000-4000-8000-000000000002', 'in',  'whatsapp', 'provide_seller_details','John Mensah, Volvo FM 2017, Accra, expecting $45,000'),
    (900014, '0a700000-0000-4000-8000-000000000002', 'out', 'whatsapp', 'seller_request_saved',  'Thanks John! Your listing request is saved (ref d4000000). Our team will contact you shortly.'),
    (900015, '0a700000-0000-4000-8000-000000000003', 'in',  'whatsapp', 'greet',                 'Hi there'),
    (900016, '0a700000-0000-4000-8000-000000000003', 'out', 'whatsapp', 'greet',                 'Welcome to Truck Dede! Reply 1 to buy, 2 to sell, 3 to join the transport group, 4 to share your location.'),
    (900017, '0a700000-0000-4000-8000-000000000003', 'in',  'whatsapp', 'share_location',        'Here is my location'),
    (900018, '0a700000-0000-4000-8000-000000000003', 'out', 'whatsapp', 'location_saved',        'Location received and saved. Thanks!'),
    (900019, '0a700000-0000-4000-8000-000000000001', 'in',  'whatsapp', 'other',                 'Do you deliver to Ghana?'),
    (900020, '0a700000-0000-4000-8000-000000000001', 'out', 'whatsapp', 'answer_question',       'We can arrange transport through our transport group. Would you like to join?')
ON CONFLICT (id) DO NOTHING;

-- 10 follow-ups (mix of pending / sent / done) ----------------------------------
INSERT INTO follow_ups (id, conversation_id, phone_whatsapp, template, scheduled_at, status, attempts, sent_at) VALUES
    ('0b800000-0000-4000-8000-000000000001', '0a700000-0000-4000-8000-000000000001', '+15550100201', 'photo_request_followup',  now() + interval '24 hours', 'pending', 0, NULL),
    ('0b800000-0000-4000-8000-000000000002', '0a700000-0000-4000-8000-000000000002', '+15550100101', 'seller_request_followup', now() + interval '24 hours', 'pending', 0, NULL),
    ('0b800000-0000-4000-8000-000000000003', NULL, '+15550100204', 'group_join_followup', now() + interval '48 hours', 'pending', 0, NULL),
    ('0b800000-0000-4000-8000-000000000004', NULL, '+15550100301', 'photo_request_followup', now() + interval '12 hours', 'pending', 0, NULL),
    ('0b800000-0000-4000-8000-000000000005', NULL, '+15550100302', 'seller_request_followup', now() + interval '6 hours',  'pending', 1, NULL),
    ('0b800000-0000-4000-8000-000000000006', NULL, '+15550100303', 're_engagement',           now() + interval '72 hours', 'pending', 0, NULL),
    ('0b800000-0000-4000-8000-000000000007', '0a700000-0000-4000-8000-000000000001', '+15550100201', 'photo_request_followup', now() - interval '20 hours', 'sent', 1, now() - interval '19 hours'),
    ('0b800000-0000-4000-8000-000000000008', '0a700000-0000-4000-8000-000000000003', '+15550100202', 'location_followup',      now() - interval '30 hours', 'sent', 1, now() - interval '29 hours'),
    ('0b800000-0000-4000-8000-000000000009', NULL, '+15550100304', 'group_join_followup',      now() - interval '50 hours', 'sent', 1, now() - interval '49 hours'),
    ('0b800000-0000-4000-8000-000000000010', NULL, '+15550100305', 'photo_request_followup',   now() - interval '72 hours', 'done', 1, now() - interval '71 hours')
ON CONFLICT (id) DO NOTHING;

-- Sample KPI events --------------------------------------------------------------
INSERT INTO kpi_events (id, event_type, conversation_id, phone_whatsapp, metadata) VALUES
    (1,  'reply',          '0a700000-0000-4000-8000-000000000001', '+15550100201', '{"intent": "greet", "direction": "in"}'),
    (2,  'reply',          '0a700000-0000-4000-8000-000000000001', '+15550100201', '{"intent": "request_photos", "direction": "in"}'),
    (3,  'reply',          '0a700000-0000-4000-8000-000000000002', '+15550100101', '{"intent": "provide_seller_details", "direction": "in"}'),
    (4,  'reply',          '0a700000-0000-4000-8000-000000000003', '+15550100202', '{"intent": "share_location", "direction": "in"}'),
    (5,  'photo_sent',     '0a700000-0000-4000-8000-000000000001', '+15550100201', '{"vehicle_id": "b2000000-0000-4000-8000-000000000001", "count": 3}'),
    (6,  'photo_sent',     NULL, NULL, '{"vehicle_id": "b2000000-0000-4000-8000-000000000002", "count": 3}'),
    (7,  'seller_request', '0a700000-0000-4000-8000-000000000002', '+15550100101', '{"seller_request_id": "d4000000-0000-4000-8000-000000000001"}'),
    (8,  'group_join',     '0a700000-0000-4000-8000-000000000003', '+15550100202', '{"member_id": "e5000000-0000-4000-8000-000000000002"}'),
    (9,  'followup_sent',  '0a700000-0000-4000-8000-000000000001', '+15550100201', '{"template": "photo_request_followup", "follow_up_id": "0b800000-0000-4000-8000-000000000007"}'),
    (10, 'followup_sent',  '0a700000-0000-4000-8000-000000000003', '+15550100202', '{"template": "location_followup", "follow_up_id": "0b800000-0000-4000-8000-000000000008"}')
ON CONFLICT (id) DO NOTHING;

-- Keep BIGSERIAL sequences ahead of explicitly seeded ids
SELECT setval(pg_get_serial_sequence('message_events', 'id'),
              GREATEST((SELECT MAX(id) FROM message_events), 1));
SELECT setval(pg_get_serial_sequence('kpi_events', 'id'),
              GREATEST((SELECT MAX(id) FROM kpi_events), 1));

-- -----------------------------------------------------------------------------
-- contacts: WhatsApp CRM contacts / leads
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contacts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    phone_whatsapp  VARCHAR(32) UNIQUE NOT NULL,
    name            VARCHAR(160),
    email           VARCHAR(255),
    company         VARCHAR(160),
    tags            JSONB NOT NULL DEFAULT '[]',
    owner_id        VARCHAR(80) NOT NULL DEFAULT 'sales',
    lead_status     VARCHAR(40) NOT NULL DEFAULT 'lead'
                    CHECK (lead_status IN ('lead', 'prospect', 'customer', 'archived')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- deal_stages: CRM pipeline stages (seed: New Lead ... Lost)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS deal_stages (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name         VARCHAR(80) UNIQUE NOT NULL,
    sort_order   INT NOT NULL DEFAULT 0,
    color        VARCHAR(20) NOT NULL DEFAULT '#6366f1',
    is_default   BOOLEAN NOT NULL DEFAULT false
);

-- -----------------------------------------------------------------------------
-- deals: CRM sales opportunities linked to a contact
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS deals (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id     UUID REFERENCES contacts(id),
    title          VARCHAR(255) NOT NULL,
    value_usd      NUMERIC(12,2) NOT NULL DEFAULT 0,
    stage          VARCHAR(80) NOT NULL DEFAULT 'New Lead',
    status         VARCHAR(20) NOT NULL DEFAULT 'open'
                   CHECK (status IN ('open', 'won', 'lost')),
    expected_close DATE,
    owner_id       VARCHAR(80) NOT NULL DEFAULT 'sales',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- tasks: CRM tasks / follow-ups linked to a contact and/or deal
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tasks (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id     UUID REFERENCES contacts(id),
    deal_id        UUID REFERENCES deals(id),
    type           VARCHAR(40) NOT NULL DEFAULT 'followup'
                   CHECK (type IN ('call', 'meeting', 'whatsapp', 'followup', 'other')),
    title          VARCHAR(255) NOT NULL,
    description    TEXT,
    due_at         TIMESTAMPTZ,
    status         VARCHAR(20) NOT NULL DEFAULT 'open'
                   CHECK (status IN ('open', 'done', 'overdue')),
    owner_id       VARCHAR(80) NOT NULL DEFAULT 'sales',
    attempts       INT NOT NULL DEFAULT 0,
    last_error     TEXT,
    created_at     TIMESTAMPTZ,
    completed_at   TIMESTAMPTZ
);

-- -----------------------------------------------------------------------------
-- notes: notes attached to a contact
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS notes (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id UUID NOT NULL REFERENCES contacts(id),
    body       TEXT NOT NULL,
    author     VARCHAR(160) NOT NULL DEFAULT 'sales',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- broadcasts: outbound WhatsApp broadcasts
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS broadcasts (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message     TEXT NOT NULL,
    sent_by     VARCHAR(160) NOT NULL DEFAULT 'sales',
    total       INT NOT NULL DEFAULT 0,
    sent_count  INT NOT NULL DEFAULT 0,
    failed_count INT NOT NULL DEFAULT 0,
    sent_at     TIMESTAMPTZ
);

-- -----------------------------------------------------------------------------
-- broadcast_recipients: per-recipient delivery status for a broadcast
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS broadcast_recipients (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    broadcast_id       UUID NOT NULL REFERENCES broadcasts(id),
    contact_id         UUID NOT NULL REFERENCES contacts(id),
    status             VARCHAR(20) NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'sent', 'failed')),
    provider_message_id TEXT,
    error              TEXT,
    sent_at            TIMESTAMPTZ
);

-- =============================================================================
-- CRM indexes
-- =============================================================================
CREATE INDEX IF NOT EXISTS idx_contacts_phone_whatsapp     ON contacts(phone_whatsapp);
CREATE INDEX IF NOT EXISTS idx_deals_contact_id            ON deals(contact_id);
CREATE INDEX IF NOT EXISTS idx_deals_stage                 ON deals(stage);
CREATE INDEX IF NOT EXISTS idx_deals_status                ON deals(status);
CREATE INDEX IF NOT EXISTS idx_tasks_contact_id            ON tasks(contact_id);
CREATE INDEX IF NOT EXISTS idx_tasks_deal_id               ON tasks(deal_id);
CREATE INDEX IF NOT EXISTS idx_tasks_due_at                ON tasks(due_at);
CREATE INDEX IF NOT EXISTS idx_tasks_status                ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_notes_contact_id            ON notes(contact_id);
CREATE INDEX IF NOT EXISTS idx_broadcast_recipients_contact_id ON broadcast_recipients(contact_id);

-- =============================================================================
-- CRM seed data (idempotent: fixed UUIDs + ON CONFLICT DO NOTHING)
-- =============================================================================

-- 6 deal stages ----------------------------------------------------------------
INSERT INTO deal_stages (id, name, sort_order, color, is_default) VALUES
    ('2d000000-0000-4000-8000-000000000001', 'New Lead', 1, '#6366f1', true),
    ('2d000000-0000-4000-8000-000000000002', 'Contacted', 2, '#3b82f6', false),
    ('2d000000-0000-4000-8000-000000000003', 'Qualified', 3, '#8b5cf6', false),
    ('2d000000-0000-4000-8000-000000000004', 'Negotiation', 4, '#f59e0b', false),
    ('2d000000-0000-4000-8000-000000000005', 'Won', 5, '#22c55e', false),
    ('2d000000-0000-4000-8000-000000000006', 'Lost', 6, '#ef4444', false)
ON CONFLICT (id) DO NOTHING;

-- 3 sample contacts ------------------------------------------------------------
INSERT INTO contacts (id, phone_whatsapp, name, email, company, tags, owner_id, lead_status) VALUES
    ('1c000000-0000-4000-8000-000000000001', '+15550100401', 'Amina Diallo', 'amina@example.com', 'Dakar Logistics', '["prospect", "fleet"]', 'sales', 'prospect'),
    ('1c000000-0000-4000-8000-000000000002', '+15550100402', 'Carlos Mendez', 'carlos@example.com', 'Andes Hauling', '["lead"]', 'sales', 'lead'),
    ('1c000000-0000-4000-8000-000000000003', '+15550100403', 'Wei Chen', 'wei@example.com', 'Pearl River Freight', '["customer"]', 'sales', 'customer')
ON CONFLICT (id) DO NOTHING;

-- 3 sample deals ---------------------------------------------------------------
INSERT INTO deals (id, contact_id, title, value_usd, stage, status, expected_close, owner_id) VALUES
    ('3e000000-0000-4000-8000-000000000001', '1c000000-0000-4000-8000-000000000001', 'Dakar fleet renewal', 420000.00, 'Negotiation', 'open', '2027-01-31', 'sales'),
    ('3e000000-0000-4000-8000-000000000002', '1c000000-0000-4000-8000-000000000002', 'Andes single unit', 85000.00, 'Contacted', 'open', '2027-02-15', 'sales'),
    ('3e000000-0000-4000-8000-000000000003', '1c000000-0000-4000-8000-000000000003', 'Pearl River annual contract', 310000.00, 'Won', 'won', '2026-11-30', 'sales')
ON CONFLICT (id) DO NOTHING;

-- 3 sample tasks ---------------------------------------------------------------
INSERT INTO tasks (id, contact_id, deal_id, type, title, description, due_at, status, owner_id, attempts) VALUES
    ('4f000000-0000-4000-8000-000000000001', '1c000000-0000-4000-8000-000000000001', '3e000000-0000-4000-8000-000000000001', 'call', 'Follow up on fleet quote', 'Send revised pricing for 10 units', now() + interval '3 days', 'open', 'sales', 0),
    ('4f000000-0000-4000-8000-000000000002', '1c000000-0000-4000-8000-000000000002', '3e000000-0000-4000-8000-000000000002', 'whatsapp', 'Confirm test drive', 'Share available slots for Actros demo', now() + interval '1 day', 'open', 'sales', 0),
    ('4f000000-0000-4000-8000-000000000003', '1c000000-0000-4000-8000-000000000003', NULL, 'meeting', 'Annual contract review', 'Q1 2027 renewal discussion', now() - interval '2 days', 'done', 'sales', 0)
ON CONFLICT (id) DO NOTHING;

-- =============================================================================
-- Studio & Cloud Platform Extensions
-- =============================================================================

-- Ensure tasks.created_at has a default
ALTER TABLE tasks ALTER COLUMN created_at SET DEFAULT now();

-- Extend conversations for multilingual AI sales agent & human takeover
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS ai_paused BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS detected_language VARCHAR(16) NOT NULL DEFAULT 'en';
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS active_strategy VARCHAR(80);
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS source_channel VARCHAR(32) NOT NULL DEFAULT 'whatsapp';
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS last_inbound_at TIMESTAMPTZ;

-- Prevent duplicate transport group members under concurrency
CREATE UNIQUE INDEX IF NOT EXISTS uq_tgm_phone ON transport_group_members(phone_whatsapp);

-- Pitches & distributions (used by studio)
CREATE TABLE IF NOT EXISTS pitches (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    vehicle_id      UUID REFERENCES vehicles(id) ON DELETE CASCADE,
    channel         VARCHAR(32) NOT NULL CHECK (channel IN ('whatsapp', 'facebook', 'instagram', 'generic')),
    title           TEXT NOT NULL,
    body            TEXT NOT NULL,
    images          JSONB NOT NULL DEFAULT '[]'::jsonb,
    status          VARCHAR(32) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending', 'published', 'failed', 'sent')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at    TIMESTAMPTZ,
    error           TEXT,
    metadata        JSONB
);
CREATE INDEX IF NOT EXISTS idx_pitches_vehicle_id ON pitches(vehicle_id);
CREATE INDEX IF NOT EXISTS idx_pitches_channel_status ON pitches(channel, status);

CREATE TABLE IF NOT EXISTS distributions (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pitch_id            UUID NOT NULL REFERENCES pitches(id) ON DELETE CASCADE,
    channel             VARCHAR(32) NOT NULL,
    target              TEXT NOT NULL,
    status              VARCHAR(32) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'delivered', 'failed', 'draft-only')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at             TIMESTAMPTZ,
    provider_message_id TEXT,
    error               TEXT
);
CREATE INDEX IF NOT EXISTS idx_distributions_pitch_id ON distributions(pitch_id);

-- RBAC users
CREATE TABLE IF NOT EXISTS users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email           VARCHAR(255) UNIQUE NOT NULL,
    name            VARCHAR(160) NOT NULL,
    role            VARCHAR(32) NOT NULL DEFAULT 'sales_rep' CHECK (role IN ('admin', 'sales_manager', 'sales_rep', 'support_agent')),
    password_hash   TEXT NOT NULL,
    active          BOOLEAN NOT NULL DEFAULT true,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at   TIMESTAMPTZ
);

-- Policy Box & Guardrails
CREATE TABLE IF NOT EXISTS chat_policies (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name                VARCHAR(160) NOT NULL,
    channel             VARCHAR(32) NOT NULL DEFAULT 'all',
    language            VARCHAR(16) NOT NULL DEFAULT 'all',
    brand_name          VARCHAR(160) NOT NULL DEFAULT 'Truck Dede',
    system_instructions TEXT NOT NULL DEFAULT '',
    tone                VARCHAR(80) NOT NULL DEFAULT 'helpful_professional',
    max_discount_pct    NUMERIC(5,2) NOT NULL DEFAULT 5.00,
    max_reply_chars     INTEGER NOT NULL DEFAULT 1200,
    forbidden_terms     JSONB NOT NULL DEFAULT '[]'::jsonb,
    escalation_keywords JSONB NOT NULL DEFAULT '[]'::jsonb,
    tool_permissions    JSONB NOT NULL DEFAULT '{"search_vehicles": true, "get_vehicle_media": true, "create_or_update_deal": true, "schedule_followup": true, "create_support_ticket": true, "escalate_to_human": true}'::jsonb,
    working_hours       JSONB NOT NULL DEFAULT '{"enabled": false, "start": "09:00", "end": "20:00", "timezone": "Asia/Kolkata", "after_hours_message": "Our team is offline right now. Leave your requirement and we will call you back soon!"}'::jsonb,
    version             INTEGER NOT NULL DEFAULT 1,
    status              VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'archived')),
    is_active           BOOLEAN NOT NULL DEFAULT false,
    updated_by          VARCHAR(160),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at        TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS policy_versions (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    policy_id   UUID NOT NULL REFERENCES chat_policies(id) ON DELETE CASCADE,
    version     INTEGER NOT NULL,
    snapshot    JSONB NOT NULL,
    created_by  VARCHAR(160),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_policy_versions_policy_id ON policy_versions(policy_id);

CREATE TABLE IF NOT EXISTS policy_audit_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID,
    policy_id       UUID,
    channel         VARCHAR(32),
    language        VARCHAR(16),
    strategy        VARCHAR(80),
    action          VARCHAR(32) NOT NULL CHECK (action IN ('allow', 'block', 'escalate', 'tool_call', 'publish', 'rollback')),
    reason          TEXT,
    triggered_rules JSONB NOT NULL DEFAULT '[]'::jsonb,
    input_excerpt   TEXT,
    output_excerpt  TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_policy_audit_created_at ON policy_audit_logs(created_at DESC);

-- Multilingual sales playbooks
CREATE TABLE IF NOT EXISTS sales_playbooks (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    language            VARCHAR(16) NOT NULL,
    name                VARCHAR(160) NOT NULL,
    currency            VARCHAR(8) NOT NULL DEFAULT 'INR',
    greeting_style      TEXT NOT NULL,
    strategy_prompt     TEXT NOT NULL,
    objection_handlers  JSONB NOT NULL DEFAULT '{}'::jsonb,
    closing_cta         TEXT NOT NULL,
    active              BOOLEAN NOT NULL DEFAULT true,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (language, name)
);

-- Connected social accounts & synced rich media (images, videos, reels)
CREATE TABLE IF NOT EXISTS social_accounts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    platform        VARCHAR(20) NOT NULL CHECK (platform IN ('instagram', 'facebook', 'whatsapp')),
    account_name    VARCHAR(160) NOT NULL,
    external_id     VARCHAR(160) NOT NULL,
    access_token    TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'connected' CHECK (status IN ('connected', 'disconnected', 'error')),
    last_synced_at  TIMESTAMPTZ,
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS social_media_assets (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    social_account_id UUID REFERENCES social_accounts(id) ON DELETE SET NULL,
    vehicle_id        UUID REFERENCES vehicles(id) ON DELETE SET NULL,
    platform          VARCHAR(20) NOT NULL CHECK (platform IN ('instagram', 'facebook', 'upload')),
    external_media_id VARCHAR(160),
    media_type        VARCHAR(20) NOT NULL CHECK (media_type IN ('image', 'video', 'reel', 'carousel', 'document')),
    title             VARCHAR(255),
    caption           TEXT,
    source_url        TEXT,
    mirrored_url      TEXT,
    thumbnail_url     TEXT,
    permalink         TEXT,
    duration_sec      INTEGER,
    size_bytes        BIGINT,
    tags              JSONB NOT NULL DEFAULT '[]'::jsonb,
    language          VARCHAR(16) NOT NULL DEFAULT 'all',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (platform, external_media_id)
);
CREATE INDEX IF NOT EXISTS idx_social_media_vehicle ON social_media_assets(vehicle_id);
CREATE INDEX IF NOT EXISTS idx_social_media_type ON social_media_assets(media_type);

-- After-sales support tickets, messages & lifecycle events
CREATE TABLE IF NOT EXISTS support_tickets (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_number VARCHAR(32) UNIQUE NOT NULL,
    contact_id    UUID REFERENCES contacts(id) ON DELETE SET NULL,
    deal_id       UUID REFERENCES deals(id) ON DELETE SET NULL,
    vehicle_id    UUID REFERENCES vehicles(id) ON DELETE SET NULL,
    category      VARCHAR(32) NOT NULL DEFAULT 'general' CHECK (category IN ('delivery', 'warranty', 'documents', 'service', 'complaint', 'refund', 'general')),
    priority      VARCHAR(20) NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
    status        VARCHAR(32) NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'in_progress', 'waiting_customer', 'resolved', 'closed')),
    subject       VARCHAR(255) NOT NULL,
    description   TEXT,
    assigned_to   VARCHAR(80) NOT NULL DEFAULT 'support',
    sla_due_at    TIMESTAMPTZ,
    resolved_at   TIMESTAMPTZ,
    csat_score    INTEGER CHECK (csat_score IS NULL OR (csat_score >= 1 AND csat_score <= 5)),
    csat_comment  TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_support_tickets_status ON support_tickets(status);
CREATE INDEX IF NOT EXISTS idx_support_tickets_contact ON support_tickets(contact_id);

CREATE TABLE IF NOT EXISTS ticket_messages (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id   UUID NOT NULL REFERENCES support_tickets(id) ON DELETE CASCADE,
    sender_type VARCHAR(20) NOT NULL CHECK (sender_type IN ('customer', 'agent', 'system', 'ai')),
    sender_name VARCHAR(160) NOT NULL DEFAULT 'support',
    body        TEXT NOT NULL,
    is_internal BOOLEAN NOT NULL DEFAULT false,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_ticket_messages_ticket_id ON ticket_messages(ticket_id);

CREATE TABLE IF NOT EXISTS after_sales_events (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_id      UUID REFERENCES deals(id) ON DELETE CASCADE,
    contact_id   UUID REFERENCES contacts(id) ON DELETE SET NULL,
    milestone    VARCHAR(64) NOT NULL,
    status       VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'completed', 'overdue')),
    notes        TEXT,
    due_at       TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Webhook deduplication
CREATE TABLE IF NOT EXISTS webhook_events (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider          VARCHAR(32) NOT NULL,
    provider_event_id VARCHAR(191) NOT NULL,
    received_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (provider, provider_event_id)
);

-- Seed default sales playbooks (English, Hindi, Hinglish)
INSERT INTO sales_playbooks (id, language, name, currency, greeting_style, strategy_prompt, objection_handlers, closing_cta, active) VALUES
    ('5a000000-0000-4000-8000-000000000001', 'en', 'Consultative Commercial Fleet (English)', 'INR',
     'Warm, concise, professional greeting focused on understanding payload, route, and budget.',
     'Lead with verified truck specs, condition, inspection status, and transparent pricing. Offer matching photos or walkaround reels early. Qualify budget, city, and timeline before quoting.',
     '{"price": "Highlight verified condition, fuel efficiency, and EMI/financing options without exceeding the approved discount cap.", "trust": "Offer a live video walkaround reel and yard inspection booking.", "delivery": "Explain RC/insurance transfer and transport timeline clearly."}'::jsonb,
     'Would you like me to share the walkaround reel or book a quick call with our sales manager?', true),
    ('5a000000-0000-4000-8000-000000000002', 'hi', 'Bharosa-First Sales (Hindi)', 'INR',
     'Namaste ji! Warm respectful Hindi greeting offering full help with truck photos, reels, and prices.',
     'Reply naturally in clear Hindi (Devanagari). Build trust first, share vehicle model/year/price/city clearly, and offer walkaround videos/reels to verify condition. Ask budget and city politely.',
     '{"price": "Sirf approved discount limit ke andar hi offer karein; financing aur EMI option batayein.", "trust": "Asli photos aur Instagram Reel / video walkaround bhejne ka offer dein.", "delivery": "RC transfer, insurance aur delivery process saaf-saaf samjhayein."}'::jsonb,
     'Kya main aapko is truck ka video/reel bheju ya hamare sales expert se call fix kar du?', true),
    ('5a000000-0000-4000-8000-000000000003', 'hi-en', 'Friendly Hinglish Closer', 'INR',
     'Namaste sir! Friendly conversational Hinglish greeting — fast, helpful, and straight to the point.',
     'Reply in natural Hinglish (Roman Hindi + English terms like price, mileage, EMI, RC, video reel). Keep WhatsApp messages short and punchy. Share matching photos/reels, qualify budget + location + usage, and nudge toward inspection or callback.',
     '{"price": "Value, low maintenance, aur EMI option highlight karo; max discount cap kabhi cross mat karo.", "trust": "Direct yard reel/video bhejo aur physical inspection offer karo.", "delivery": "Fast RC transfer aur pan-India delivery support explain karo."}'::jsonb,
     'Boliyega sir — iska walkaround reel bheju ya sales team se callback arrange karoon?', true)
ON CONFLICT (id) DO NOTHING;

-- Seed default published policy
INSERT INTO chat_policies (id, name, channel, language, brand_name, system_instructions, tone, max_discount_pct, max_reply_chars, forbidden_terms, escalation_keywords, version, status, is_active, updated_by, published_at) VALUES
    ('6a000000-0000-4000-8000-000000000001', 'Default Global Sales Policy', 'all', 'all', 'Truck Dede',
     'You are the official Truck Dede AI Sales & After-Sales Assistant. Always be honest, concise, and helpful on WhatsApp and social DMs. Quote ONLY verified prices from the database tool. Offer vehicle photos, videos, or social media Reels whenever relevant. Never fabricate financing approval, warranty promises, or unapproved discounts.',
     'helpful_professional', 5.00, 1200,
     '["guaranteed approval", "100% free", "zero risk", "secret deal"]'::jsonb,
     '["refund", "court", "legal", "fraud", "scam", "police", "consumer forum", "complaint", "talk to human", "manager"]'::jsonb,
     1, 'published', true, 'system', now())
ON CONFLICT (id) DO NOTHING;