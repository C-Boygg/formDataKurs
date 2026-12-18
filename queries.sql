SELECT id, route_code, service_date,
       printf('%02d:%02d', departure_minute / 60, departure_minute % 60) AS departure
FROM trip
WHERE status = 'scheduled' AND service_date = :day AND departure_minute >= :minute
ORDER BY service_date, departure_minute, id;

SELECT id, route_code, service_date, status
FROM trip WHERE service_date BETWEEN :start AND :end
ORDER BY service_date, departure_minute, id;

SELECT t.id, r.label AS route, c.name AS carrier, t.service_date, t.status
FROM trip AS t JOIN route AS r ON r.code = t.route_code
JOIN carrier AS c ON c.code = r.carrier_code
ORDER BY t.service_date, t.departure_minute, t.id;

SELECT rs.position, s.name, s.city,
       datetime(t.service_date, printf('+%d minutes', t.departure_minute + rs.minutes_after_departure)) AS local_time
FROM trip AS t JOIN route_stop AS rs ON rs.route_code = t.route_code
JOIN stop AS s ON s.code = rs.stop_code
WHERE t.id = :trip ORDER BY rs.position;

SELECT t.id, t.route_code,
       datetime(t.service_date, printf('+%d minutes', t.departure_minute + a.minutes_after_departure)) AS boarding_time,
       datetime(t.service_date, printf('+%d minutes', t.departure_minute + b.minutes_after_departure)) AS alighting_time
FROM trip AS t
JOIN route_stop AS a ON a.route_code = t.route_code AND a.stop_code = :origin
JOIN route_stop AS b ON b.route_code = t.route_code AND b.stop_code = :destination AND a.position < b.position
WHERE t.status = 'scheduled'
  AND date(t.service_date, printf('+%d minutes', t.departure_minute + a.minutes_after_departure)) = :day
ORDER BY boarding_time, t.id;

SELECT r.code, r.label, COUNT(t.id) AS trip_count
FROM route AS r LEFT JOIN trip AS t ON t.route_code = r.code
GROUP BY r.code, r.label ORDER BY r.code;

SELECT status, COUNT(*) AS trip_count FROM trip GROUP BY status ORDER BY status;

SELECT c.code, c.name, COUNT(t.id) AS trip_count
FROM carrier AS c JOIN route AS r ON r.carrier_code = c.code JOIN trip AS t ON t.route_code = r.code
GROUP BY c.code, c.name HAVING COUNT(t.id) >= :minimum
ORDER BY trip_count DESC, c.code;

SELECT r.code, r.label FROM route AS r
WHERE NOT EXISTS (SELECT 1 FROM trip AS t WHERE t.route_code = r.code)
ORDER BY r.code;

SELECT r.code, r.label FROM route AS r
WHERE EXISTS (SELECT 1 FROM route_stop AS rs WHERE rs.route_code = r.code AND rs.stop_code = :stop)
ORDER BY r.code;

UPDATE trip SET status = :status WHERE id = :trip AND status = 'scheduled';

INSERT INTO trip_event(trip_id, old_status, new_status) VALUES(:trip, 'scheduled', :status);
