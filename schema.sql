PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS stop (
    code TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    city TEXT NOT NULL CHECK (length(trim(city)) > 0)
) STRICT;

CREATE TABLE IF NOT EXISTS carrier (
    code TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0)
) STRICT;

CREATE TABLE IF NOT EXISTS route (
    code TEXT PRIMARY KEY NOT NULL,
    carrier_code TEXT NOT NULL REFERENCES carrier(code),
    label TEXT NOT NULL CHECK (length(trim(label)) > 0)
) STRICT;

CREATE TABLE IF NOT EXISTS route_stop (
    route_code TEXT NOT NULL REFERENCES route(code),
    position INTEGER NOT NULL CHECK (position >= 1),
    stop_code TEXT NOT NULL REFERENCES stop(code),
    minutes_after_departure INTEGER NOT NULL,
    PRIMARY KEY (route_code, position),
    UNIQUE (route_code, stop_code),
    CHECK ((position = 1 AND minutes_after_departure = 0)
        OR (position > 1 AND minutes_after_departure BETWEEN 1 AND 2880))
) STRICT;

CREATE TRIGGER IF NOT EXISTS route_stop_order_insert
BEFORE INSERT ON route_stop
WHEN EXISTS (
    SELECT 1 FROM route_stop AS s
    WHERE s.route_code = NEW.route_code AND (
        (s.position < NEW.position AND s.minutes_after_departure >= NEW.minutes_after_departure)
        OR (s.position > NEW.position AND s.minutes_after_departure <= NEW.minutes_after_departure))
)
BEGIN
    SELECT RAISE(ABORT, 'route offsets must increase');
END;

CREATE TRIGGER IF NOT EXISTS route_stop_order_update
BEFORE UPDATE ON route_stop
WHEN EXISTS (
    SELECT 1 FROM route_stop AS s
    WHERE s.route_code = NEW.route_code
      AND NOT (s.route_code = OLD.route_code AND s.position = OLD.position) AND (
        (s.position < NEW.position AND s.minutes_after_departure >= NEW.minutes_after_departure)
        OR (s.position > NEW.position AND s.minutes_after_departure <= NEW.minutes_after_departure))
)
BEGIN
    SELECT RAISE(ABORT, 'route offsets must increase');
END;

CREATE TABLE IF NOT EXISTS trip (
    id TEXT PRIMARY KEY NOT NULL,
    route_code TEXT NOT NULL REFERENCES route(code),
    service_date TEXT NOT NULL
        CHECK (service_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
            AND date(service_date, '+0 days') IS NOT NULL
            AND date(service_date, '+0 days') = service_date),
    departure_minute INTEGER NOT NULL CHECK (departure_minute BETWEEN 0 AND 1439),
    status TEXT NOT NULL CHECK (status IN ('scheduled', 'completed', 'cancelled')),
    UNIQUE (route_code, service_date, departure_minute)
) STRICT;

CREATE TABLE IF NOT EXISTS trip_event (
    event_id INTEGER PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trip(id),
    old_status TEXT NOT NULL CHECK (old_status = 'scheduled'),
    new_status TEXT NOT NULL CHECK (new_status IN ('completed', 'cancelled')),
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (trip_id)
) STRICT;
