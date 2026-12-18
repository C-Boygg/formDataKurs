CREATE VIEW IF NOT EXISTS dim_day AS
SELECT DISTINCT service_date AS day FROM trip;

CREATE VIEW IF NOT EXISTS dim_route AS
SELECT code, label FROM route;

CREATE VIEW IF NOT EXISTS dim_carrier AS
SELECT code, name FROM carrier;

CREATE VIEW IF NOT EXISTS fact_trip AS
SELECT t.id AS trip_id, t.service_date AS day, t.route_code, r.carrier_code,
       1 AS trip_count, t.status = 'completed' AS completed_count,
       t.status = 'cancelled' AS cancelled_count
FROM trip AS t JOIN route AS r ON r.code = t.route_code;
