import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from main import ROOT, analytics, benchmark, change_status, connect, load, select, snapshot

NETWORK = ROOT / "data/network.csv"
TRIPS = ROOT / "data/trips.json"


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.addCleanup(self.conn.close)
        self.initial = load(self.conn, NETWORK, TRIPS)

    def test_import_counts_and_reject(self):
        self.assertEqual(self.initial["route_stops_added"], 7)
        self.assertEqual(self.initial["trips_added"], 4)
        self.assertEqual(len(self.initial["rejected"]), 1)
        self.assertEqual(self.initial["rejected"][0]["id"], "T999")
        for table, count in (("carrier", 2), ("stop", 4), ("route", 3), ("trip", 4)):
            self.assertEqual(self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0], count)

    def test_retry_is_idempotent(self):
        tables = ("stop", "carrier", "route", "route_stop", "trip", "trip_event")
        def contents():
            return [self.conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall() for table in tables[:-1]]
        before = contents(), snapshot(self.conn)
        again = load(self.conn, NETWORK, TRIPS)
        self.assertEqual((again["route_stops_added"], again["trips_added"]), (0, 0))
        self.assertEqual((again["route_stops_unchanged"], again["trips_unchanged"]), (7, 4))
        self.assertEqual(again["rejected"], self.initial["rejected"])
        self.assertEqual((contents(), snapshot(self.conn)), before)

    def test_foreign_key(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO trip VALUES ('X','R99','2026-12-01',120,'scheduled')")

    def test_unique_departure_and_trip_id(self):
        for sql in (
            "INSERT INTO trip VALUES ('T001','R02','2026-12-02',120,'scheduled')",
            "INSERT INTO trip VALUES ('T005','R01','2026-12-01',480,'scheduled')",
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(sql)

    def test_bad_date_minute_and_status(self):
        for day, depart, status in (
            ("2026-02-29", 120, "scheduled"), ("2026-12-01", 1440, "scheduled"),
            ("2026-12-01", 120, "unknown"), ("2026-13-01", 120, "scheduled"),
        ):
            with self.subTest(day=day, depart=depart, status=status), self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute("INSERT INTO trip VALUES ('X','R01',?,?,?)", (day, depart, status))

    def test_stop_trigger_and_no_repeat(self):
        for sql in (
            "INSERT INTO route_stop VALUES ('R01',4,'S04',100)",
            "INSERT INTO route_stop VALUES ('R01',4,'S03',200)",
            "UPDATE route_stop SET minutes_after_departure=170 WHERE route_code='R01' AND position=2",
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(sql)

    def test_csv_group_rollback_on_conflicting_stop(self):
        header = NETWORK.read_text(encoding="utf-8").splitlines()[0]
        rows = (header + "\nCX,Новый,RX,Испытание,1,SX,Новая,Москва,0\n"
                "CX,Новый,RX,Испытание,2,S03,Другое название,Тверь,30\n")
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "network.csv"
            p.write_text(rows, encoding="utf-8")
            result = load(self.conn, p, TRIPS)
        self.assertEqual(result["route_stops_added"], 0)
        self.assertEqual(result["rejected"][0]["id"], "RX")
        self.assertIsNone(self.conn.execute("SELECT * FROM route WHERE code='RX'").fetchone())
        self.assertIsNone(self.conn.execute("SELECT * FROM carrier WHERE code='CX'").fetchone())
        self.assertIsNone(self.conn.execute("SELECT * FROM stop WHERE code='SX'").fetchone())

    def test_csv_oversized_offset_rejects_only_one_group(self):
        rows = NETWORK.read_text(encoding="utf-8").replace(
            ",Учебный автовокзал,Торжок,65", ",Учебный автовокзал,Торжок,9223372036854775808"
        )
        self.assertIn("9223372036854775808", rows)
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "network.csv"
            p.write_text(rows, encoding="utf-8")
            conn = connect(":memory:")
            self.addCleanup(conn.close)
            result = load(conn, p, TRIPS)
        self.assertEqual(result["route_stops_added"], 5)
        self.assertEqual(result["trips_added"], 2)
        self.assertEqual(result["rejected"][0]["id"], "R02")
        self.assertIn("2880", result["rejected"][0]["reason"])
        self.assertEqual([r[0] for r in conn.execute("SELECT code FROM route ORDER BY code")], ["R01", "R03"])

    def test_first_two_selection_results(self):
        rows = select(self.conn, "departures", day="2026-12-01", minute=480)
        self.assertEqual([(r["id"], r["departure"]) for r in rows], [("T001", "08:00"), ("T002", "23:30")])
        self.assertEqual(select(self.conn, "departures", day="2026-12-02", minute=0), [])
        self.assertEqual([r["id"] for r in select(self.conn, "date_range", start="2026-12-02", end="2026-12-02")], ["T004"])

    def test_midnight_and_direction(self):
        stops = select(self.conn, "trip_stops", trip="T002")
        self.assertEqual([r["local_time"] for r in stops],
                         ["2026-12-01 23:30:00", "2026-12-02 01:05:00", "2026-12-02 02:15:00"])
        args = dict(origin="S02", destination="S03", day="2026-12-02")
        self.assertEqual([r["id"] for r in select(self.conn, "direct", **args)], ["T002"])
        self.assertEqual(select(self.conn, "direct", origin="S03", destination="S02", day=args["day"]), [])

    def test_zero_and_unused(self):
        rows = select(self.conn, "counts_by_route")
        self.assertEqual([(r["code"], r["trip_count"]) for r in rows], [("R01", 2), ("R02", 2), ("R03", 0)])
        self.assertEqual([r["code"] for r in select(self.conn, "unused_routes")], ["R03"])
        self.assertEqual([r["code"] for r in select(self.conn, "routes_at_stop", stop="S02")], ["R01"])
        self.assertEqual([r["code"] for r in select(self.conn, "busy_carriers", minimum=2)], ["C01", "C02"])
        self.assertEqual(len(select(self.conn, "trip_catalog")), 4)
        self.assertEqual(len(select(self.conn, "counts_by_status")), 3)

    def test_status_rollback_and_terminal(self):
        before = snapshot(self.conn)
        with self.assertRaisesRegex(ValueError, "контрольный"):
            change_status(self.conn, "T001", "cancelled", fail=True)
        self.assertEqual(snapshot(self.conn), before)
        change_status(self.conn, "T001", "cancelled")
        after = snapshot(self.conn)
        self.assertEqual(after["trips"][0]["status"], "cancelled")
        self.assertEqual(len(after["events"]), 1)
        self.assertEqual(after["events"][0]["old_status"], "scheduled")
        self.assertEqual(after["events"][0]["new_status"], "cancelled")
        self.assertTrue(after["events"][0]["recorded_at"].endswith("Z"))
        with self.assertRaises(ValueError):
            change_status(self.conn, "T001", "completed")
        self.assertEqual(snapshot(self.conn), after)

    def test_json_round_trip(self):
        change_status(self.conn, "T001", "completed")
        before = snapshot(self.conn)
        self.assertEqual(json.loads(json.dumps(before, ensure_ascii=False)), before)
        self.assertEqual(before["trips"][0]["departure"], "08:00")
        self.assertEqual(len(before["events"]), 1)

    def test_cli_export_preserves_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "demo.db"
            destination = Path(directory) / "export.json"
            command = [sys.executable, str(ROOT / "main.py"), "--db", str(database)]
            result = subprocess.run([*command, "export", str(destination)], capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(database.exists())
            self.assertFalse(destination.exists())
            subprocess.run([*command, "load"], check=True, capture_output=True)
            result = subprocess.run([*command, "export", str(database)], capture_output=True)
            self.assertEqual(result.returncode, 2)
            result = subprocess.run([*command, "export", str(destination)], check=True, capture_output=True)
            self.assertTrue(json.loads(result.stdout)["reread_matches"])
            self.assertEqual(len(json.loads(destination.read_text(encoding="utf-8"))["trips"]), 4)
            before = destination.read_bytes()
            result = subprocess.run([*command, "export", str(destination)], capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(destination.read_bytes(), before)

    def test_analytics_and_empty_denominator(self):
        result = analytics(self.conn)
        self.assertTrue(result["reconciled"])
        self.assertEqual(result["totals"], dict(trip_count=4, completed_count=1, cancelled_count=1))
        self.assertIsNone(result["by_route"][2]["cancelled_pct"])
        self.assertEqual(result["by_route"][1]["cancelled_pct"], 50.0)
        change_status(self.conn, "T001", "cancelled")
        self.assertEqual(analytics(self.conn)["totals"]["cancelled_count"], 2)

    def test_index_keeps_ordered_results(self):
        result = benchmark(n=2000, repeats=2)
        self.assertTrue(result["results_equal"])
        self.assertEqual(result["rows_returned"], 16)
        self.assertTrue(any("ix_scheduled_day_minute" in line for line in result["after"]["plan"]))


if __name__ == "__main__":
    unittest.main()
