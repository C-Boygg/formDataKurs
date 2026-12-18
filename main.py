import argparse
import csv
import json
import re
import sqlite3
import statistics
import sys
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATUSES = ("scheduled", "completed", "cancelled")
COLS = (
    "carrier_code", "carrier_name", "route_code", "route_label",
    "position", "stop_code", "stop_name", "city", "minutes_after_departure",
)
DEPARTURE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
QUERY_NAMES = (
    "departures", "date_range", "trip_catalog", "trip_stops", "direct",
    "counts_by_route", "counts_by_status", "busy_carriers", "unused_routes",
    "routes_at_stop", "change_status", "add_event",
)
QUERY_TEXT = (ROOT / "queries.sql").read_text(encoding="utf-8").strip().removesuffix(";")
QUERIES = dict(zip(QUERY_NAMES, QUERY_TEXT.split(";"), strict=True))


def connect(path, read_only=False):
    if read_only:
        conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    if read_only:
        return conn
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    conn.executescript((ROOT / "analytics.sql").read_text(encoding="utf-8"))
    return conn


def required(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("ожидалась непустая строка")
    return value.strip()


def iso_day(value):
    value = required(value)
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("дата должна иметь формат ГГГГ-ММ-ДД")
    return value


def minute(value):
    value = required(value)
    if not DEPARTURE.fullmatch(value):
        raise ValueError("время должно иметь формат ЧЧ:ММ")
    hour, mins = map(int, value.split(":"))
    return hour * 60 + mins


def keep_row(conn, table, keys, values):
    where = " AND ".join(f"{key} = ?" for key in keys)
    found = conn.execute(f"SELECT * FROM {table} WHERE {where}", values[:len(keys)]).fetchone()
    if found is not None:
        if tuple(found) != values:
            raise ValueError(f"{table}: конфликт данных для ключа {values[:len(keys)]}")
        return False
    marks = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO {table} VALUES ({marks})", values)
    return True


def load_network(conn, filename):
    errors, groups = [], {}
    with open(filename, encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(COLS):
            raise ValueError("неверный заголовок network.csv")
        for number, row in enumerate(reader, 2):
            token = row["route_code"]
            if not token or not token.strip():
                errors.append({"file": "CSV", "row": number, "reason": "нет кода маршрута"})
                continue
            groups.setdefault(token.strip(), []).append((number, row))

    added, unchanged = 0, 0
    for code, rows in groups.items():
        row_number = rows[0][0]
        conn.execute("SAVEPOINT item")
        try:
            actual = sorted(int(required(row["position"])) for _, row in rows)
            if actual != list(range(1, len(rows) + 1)) or len(rows) < 2:
                raise ValueError("маршрут требует не менее двух остановок с позициями 1..n")
            add = same = 0
            existing = conn.execute(
                "SELECT COUNT(*) FROM route_stop WHERE route_code = ?", (code,)
            ).fetchone()[0]
            if existing and existing != len(rows):
                raise ValueError("изменилось число остановок существующего маршрута")
            for row_number, row in rows:
                if set(row) != set(COLS):
                    raise ValueError("лишние поля CSV")
                cc, cn, rc, rl, pos, sc, sn, city, delta = (
                    required(row[key]) for key in COLS
                )
                position, offset = int(pos), int(delta)
                if not 0 <= offset <= 2880:
                    raise ValueError("смещение остановки должно быть от 0 до 2880 минут")
                keep_row(conn, "carrier", ("code",), (cc, cn))
                keep_row(conn, "stop", ("code",), (sc, sn, city))
                keep_row(conn, "route", ("code",), (rc, cc, rl))
                if keep_row(conn, "route_stop", ("route_code", "position"),
                            (rc, position, sc, offset)):
                    add += 1
                else:
                    same += 1
            added += add
            unchanged += same
        except (ValueError, sqlite3.IntegrityError) as error:
            conn.execute("ROLLBACK TO item")
            errors.append({"file": "CSV", "row": row_number, "id": code, "reason": str(error)})
        finally:
            conn.execute("RELEASE item")
    return added, unchanged, errors


def load_trips(conn, filename):
    rows = json.loads(Path(filename).read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list):
        raise ValueError("ожидался массив рейсов в JSON")
    added, unchanged, errors = 0, 0, []
    for number, item in enumerate(rows, 1):
        conn.execute("SAVEPOINT item")
        try:
            if not isinstance(item, dict) or set(item) != {"id", "route_code", "service_date", "departure", "status"}:
                raise ValueError("неверный набор полей рейса")
            values = (
                required(item["id"]), required(item["route_code"]),
                iso_day(item["service_date"]), minute(item["departure"]), required(item["status"]),
            )
            if keep_row(conn, "trip", ("id",), values):
                added += 1
            else:
                unchanged += 1
        except (ValueError, sqlite3.IntegrityError) as error:
            conn.execute("ROLLBACK TO item")
            errors.append({"file": "JSON", "row": number, "id": item.get("id") if isinstance(item, dict) else None,
                           "reason": str(error)})
        finally:
            conn.execute("RELEASE item")
    return added, unchanged, errors


def load(conn, network, trips):
    conn.execute("BEGIN")
    try:
        added_stops, same_stops, errors_network = load_network(conn, network)
        added_trips, same_trips, errors_trips = load_trips(conn, trips)
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return {
        "route_stops_added": added_stops, "route_stops_unchanged": same_stops,
        "trips_added": added_trips, "trips_unchanged": same_trips,
        "rejected": [*errors_network, *errors_trips],
    }


def select(conn, query, **params):
    return [dict(row) for row in conn.execute(QUERIES[query], params)]


def change_status(conn, trip, status, fail=False):
    if status not in STATUSES[1:]:
        raise ValueError("можно только завершить или отменить рейс")
    conn.execute("BEGIN IMMEDIATE")
    try:
        params = dict(trip=trip, status=status)
        rows = conn.execute(QUERIES["change_status"], params).rowcount
        if rows != 1:
            raise ValueError("рейс не найден либо уже имеет конечный статус")
        if fail:
            raise ValueError("контрольный сбой после смены статуса")
        conn.execute(QUERIES["add_event"], params)
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def snapshot(conn):
    schedule = [dict(row) for row in conn.execute("""
        SELECT id, route_code, service_date,
               printf('%02d:%02d', departure_minute / 60, departure_minute % 60) AS departure, status
        FROM trip ORDER BY id
    """)]
    events = [dict(row) for row in conn.execute("SELECT * FROM trip_event ORDER BY event_id")]
    return {"trips": schedule, "events": events}


def analytics(conn):
    result = {}
    for dimension, table, join_key, select_key, label in (
        ("by_day", "dim_day", "day", "day", "day"),
        ("by_route", "dim_route", "route_code", "code", "label"),
        ("by_carrier", "dim_carrier", "carrier_code", "code", "name"),
    ):
        result[dimension] = [dict(row) for row in conn.execute(f"""
            SELECT d.{select_key} AS code, d.{label} AS label,
                   COALESCE(SUM(f.trip_count), 0) AS trip_count,
                   COALESCE(SUM(f.completed_count), 0) AS completed_count,
                   COALESCE(SUM(f.cancelled_count), 0) AS cancelled_count,
                   ROUND(100.0 * SUM(f.cancelled_count) / NULLIF(SUM(f.trip_count), 0), 2) AS cancelled_pct
            FROM {table} AS d LEFT JOIN fact_trip AS f ON f.{join_key} = d.{select_key}
            GROUP BY d.{select_key}, d.{label} ORDER BY d.{select_key}
        """)]
    counters = ("trip_count", "completed_count", "cancelled_count")
    op = conn.execute("""
        SELECT COUNT(*), COALESCE(SUM(status = 'completed'), 0),
               COALESCE(SUM(status = 'cancelled'), 0) FROM trip
    """).fetchone()
    facts = conn.execute("""
        SELECT COUNT(*), COALESCE(SUM(completed_count), 0), COALESCE(SUM(cancelled_count), 0)
        FROM fact_trip
    """).fetchone()
    result["totals"] = dict(zip(counters, tuple(facts)))
    result["reconciled"] = tuple(op) == tuple(facts) and all(
        tuple(sum(row[key] for row in group) for key in counters) == tuple(facts)
        for group in (result["by_day"], result["by_route"], result["by_carrier"])
    )
    return result


def benchmark(n=20000, repeats=9):
    conn = connect(":memory:")
    try:
        conn.execute("INSERT INTO carrier VALUES ('B', 'Учебный перевозчик')")
        conn.execute("INSERT INTO route VALUES ('RX', 'B', 'Учебный маршрут')")
        conn.execute("INSERT INTO stop VALUES ('A', 'Станция A', 'Город A'), ('Z', 'Станция Z', 'Город Z')")
        conn.execute("INSERT INTO route_stop VALUES ('RX', 1, 'A', 0), ('RX', 2, 'Z', 75)")
        base = date(2026, 1, 1)
        trips = (
            (f"B{i:06d}", "RX", (base + timedelta(days=i // 80)).isoformat(),
             i % 80 * 15, STATUSES[i % len(STATUSES)])
            for i in range(n)
        )
        conn.executemany("INSERT INTO trip VALUES (?, ?, ?, ?, ?)", trips)
        conn.commit()
        params = dict(day=base.isoformat(), minute=480)
        sql = QUERIES["departures"]

        def measure():
            plan = [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params)]
            warm = conn.execute(sql, params).fetchall()
            times = []
            for _ in range(repeats):
                start = time.perf_counter_ns()
                rows = conn.execute(sql, params).fetchall()
                times.append((time.perf_counter_ns() - start) / 1e6)
                assert rows == warm
            return warm, {"plan": plan, "median_ms": round(statistics.median(times), 6)}

        before, stats_before = measure()
        conn.execute("""
            CREATE INDEX ix_scheduled_day_minute ON trip(service_date, departure_minute, id)
            WHERE status = 'scheduled'
        """)
        after, stats_after = measure()
        return {"rows_seeded": n, "repeats": repeats, "parameters": params, "rows_returned": len(after),
                "results_equal": before == after, "before": stats_before, "after": stats_after}
    finally:
        conn.close()


def parser():
    p = argparse.ArgumentParser(description="Учебная БД междугородных автобусных рейсов")
    p.add_argument("--db", default="schedule.db", help="файл SQLite (по умолчанию schedule.db)")
    subs = p.add_subparsers(dest="command", required=True)
    s = subs.add_parser("load", help="загрузить CSV и JSON")
    s.add_argument("--network", type=Path, default=ROOT / "data/network.csv")
    s.add_argument("--trips", type=Path, default=ROOT / "data/trips.json")
    s = subs.add_parser("query", help="операции выборки 1–10")
    s.add_argument("number", type=int, choices=range(1, 11))
    for arg in ("day", "start", "end"):
        s.add_argument("--" + arg)
    s.add_argument("--time", default="00:00")
    for arg in ("trip", "origin", "destination", "stop"):
        s.add_argument("--" + arg)
    s.add_argument("--minimum", type=int, default=1)
    s = subs.add_parser("status", help="завершить или отменить рейс с записью журнала")
    s.add_argument("trip")
    s.add_argument("status", choices=STATUSES[1:])
    s.add_argument("--simulate-failure", action="store_true")
    s = subs.add_parser("export", help="снимок рейсов и журнала в JSON")
    s.add_argument("destination", type=Path)
    subs.add_parser("analytics", help="аналитика и сверка итогов")
    s = subs.add_parser("benchmark", help="замер на отдельной базе в памяти")
    s.add_argument("--rows", type=int, default=20000)
    s.add_argument("--repeats", type=int, default=9)
    return p


def main():
    args = parser().parse_args()
    conn = None
    try:
        if args.command == "benchmark":
            if args.rows < 80 or args.repeats < 1:
                raise ValueError("требуется не менее 80 строк и одного повторения")
            result = benchmark(args.rows, args.repeats)
        else:
            conn = connect(args.db, read_only=args.command == "export")
            if args.command == "load":
                result = load(conn, args.network, args.trips)
            elif args.command == "query":
                number = args.number
                params = {}
                if number in (1, 5):
                    params["day"] = iso_day(args.day)
                if number == 1:
                    params["minute"] = minute(args.time)
                if number == 2:
                    params = dict(start=iso_day(args.start), end=iso_day(args.end))
                    if params["end"] < params["start"]:
                        raise ValueError("конец интервала предшествует началу")
                if number == 4:
                    params["trip"] = required(args.trip)
                if number == 5:
                    params.update(origin=required(args.origin), destination=required(args.destination))
                if number == 8:
                    params["minimum"] = args.minimum
                if number == 10:
                    params["stop"] = required(args.stop)
                result = select(conn, QUERY_NAMES[number - 1], **params)
            elif args.command == "status":
                change_status(conn, args.trip, args.status, args.simulate_failure)
                result = {"trip": args.trip, "status": args.status}
            elif args.command == "export":
                expected = snapshot(conn)
                with args.destination.open("x", encoding="utf-8") as output:
                    json.dump(expected, output, ensure_ascii=False, indent=2)
                    output.write("\n")
                reread = json.loads(args.destination.read_text(encoding="utf-8"))
                result = {"trips": len(expected["trips"]), "events": len(expected["events"]), "reread_matches": reread == expected}
            else:
                result = analytics(conn)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2
    finally:
        if conn:
            conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
