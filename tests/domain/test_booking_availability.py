import unittest
from datetime import date, timedelta

from lira_beaty.domain import booking

try:
    from tests._pg import TestDatabase, run
except ImportError:  # discover -s tests
    from _pg import TestDatabase, run


class BookingAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.db = TestDatabase()
        self.db.start()
        self.addCleanup(self.db.stop)
        self.day = (date.today() + timedelta(days=1)).isoformat()

    def test_service_duration_excludes_overlapping_slots(self):
        self.db.seed(
            "insert into services(id, name, duration, price, category, active) "
            "values (1, 'Длинная услуга', 150, 3000, 'волосы', 1)",
            "insert into services(id, name, duration, price, category, active) "
            "values (2, 'Стрижка', 60, 2500, 'волосы', 1)",
            (
                "insert into bookings(service_id, day, time, price, status, created) "
                "values (1, :day, '10:00', 3000, 'paid', 1000)",
                {"day": self.day},
            ),
            (
                "insert into bookings(service_id, day, time, price, status, created) "
                "values (2, :day, '14:00', 2500, 'paid', 1000)",
                {"day": self.day},
            ),
        )

        slots = run(booking.free_slots(self.day, duration=60))

        self.assertNotIn("10:00", slots)
        self.assertNotIn("11:00", slots)
        self.assertNotIn("12:00", slots)
        self.assertNotIn("14:00", slots)
        self.assertIn("13:00", slots)
        self.assertIn("15:00", slots)

    def test_service_must_fit_before_closing_time(self):
        slots = run(booking.free_slots(self.day, duration=150))

        self.assertIn("17:00", slots)
        self.assertNotIn("18:00", slots)
        self.assertNotIn("19:00", slots)

    def test_test_booking_does_not_block_a_slot(self):
        self.db.seed(
            "insert into services(id, name, duration, price, category, active) "
            "values (1, 'Стрижка', 60, 2500, 'волосы', 1)",
            (
                "insert into bookings(service_id, day, time, price, status, created) "
                "values (1, :day, '10:00', 2500, 'test', :created)",
                {"day": self.day, "created": 1.0},
            ),
        )

        slots = run(booking.free_slots(self.day, duration=60))

        self.assertIn("10:00", slots)

    def test_expired_pending_booking_does_not_block_a_slot(self):
        self.db.seed(
            "insert into services(id, name, duration, price, category, active) "
            "values (1, 'Стрижка', 60, 2500, 'волосы', 1)",
            (
                "insert into bookings(service_id, day, time, price, status, created) "
                "values (1, :day, '10:00', 2500, 'pending', :created)",
                {"day": self.day, "created": 1.0},
            ),
        )

        slots = run(booking.free_slots(self.day, duration=60))

        self.assertIn("10:00", slots)


if __name__ == "__main__":
    unittest.main()
