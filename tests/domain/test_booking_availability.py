import sqlite3
import unittest
from datetime import date, timedelta
from unittest.mock import Mock, patch

from lira_beaty.domain import booking


class BookingAvailabilityTests(unittest.TestCase):
    def test_service_duration_excludes_overlapping_slots(self):
        database = Mock()
        database.execute.return_value.fetchall.return_value = [
            {"time": "10:00", "duration": 150},
            {"time": "14:00", "duration": 60},
        ]
        day = (date.today() + timedelta(days=1)).isoformat()

        with patch.object(booking, "db", database):
            slots = booking.free_slots(day, duration=60)

        self.assertNotIn("10:00", slots)
        self.assertNotIn("11:00", slots)
        self.assertNotIn("12:00", slots)
        self.assertNotIn("14:00", slots)
        self.assertIn("13:00", slots)
        self.assertIn("15:00", slots)

    def test_service_must_fit_before_closing_time(self):
        database = Mock()
        database.execute.return_value.fetchall.return_value = []
        day = (date.today() + timedelta(days=1)).isoformat()

        with patch.object(booking, "db", database):
            slots = booking.free_slots(day, duration=150)

        self.assertIn("17:00", slots)
        self.assertNotIn("18:00", slots)
        self.assertNotIn("19:00", slots)

    def test_test_booking_does_not_block_a_slot(self):
        database = sqlite3.connect(":memory:")
        database.row_factory = sqlite3.Row
        database.executescript(
            """
            create table services(id integer primary key, duration int);
            create table bookings(
                id integer primary key, service_id int, day text, time text,
                status text, created real
            );
            insert into services values(1, 60);
            """
        )
        day = (date.today() + timedelta(days=1)).isoformat()
        database.execute(
            "insert into bookings(service_id,day,time,status,created) "
            "values(1,?,'10:00','test',?)",
            (day, 1),
        )

        with patch.object(booking, "db", database):
            slots = booking.free_slots(day, duration=60)

        self.assertIn("10:00", slots)


if __name__ == "__main__":
    unittest.main()
