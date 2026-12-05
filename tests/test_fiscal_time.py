"""Límites de fecha y zonas fiscales sin conexiones externas ni PAC."""
import unittest
from datetime import datetime, timezone

from app.services import fiscal_time


class FiscalTimeTests(unittest.TestCase):
    def test_winter_instant_across_mexico(self):
        instant = datetime(2026, 12, 5, 1, 49, 13, tzinfo=timezone.utc)
        expected = {
            '11000': '2026-12-04 19:49:13',  # CDMX
            '77000': '2026-12-04 20:49:13',  # Quintana Roo
            '85000': '2026-12-04 18:49:13',  # Sonora
            '22000': '2026-12-04 17:49:13',  # Baja California
            '32690': '2026-12-04 18:49:13',  # Ciudad Juárez
            '32880': '2026-12-04 19:49:13',  # Ojinaga
            '26000': '2026-12-04 19:49:13',  # Piedras Negras
            '63735': '2026-12-04 19:49:13',  # Bahía de Banderas
        }
        for cp, wanted in expected.items():
            with self.subTest(cp=cp):
                self.assertEqual(fiscal_time.local_time(cp, instant).strftime('%F %T'), wanted)

    def test_summer_frontier_and_stable_centre(self):
        instant = datetime(2026, 7, 15, 12, tzinfo=timezone.utc)
        expected = {'11000': 6, '77000': 7, '85000': 5, '22000': 5,
                    '32690': 6, '32880': 7, '26000': 7, '63735': 6}
        for cp, hour in expected.items():
            with self.subTest(cp=cp):
                self.assertEqual(fiscal_time.local_time(cp, instant).hour, hour)

    def test_year_rollover_uses_issuer_zone(self):
        instant = datetime(2027, 1, 1, 2, 30, tzinfo=timezone.utc)
        self.assertEqual(fiscal_time.local_time('11000', instant).strftime('%F %T'), '2026-12-31 20:30:00')

    def test_unknown_ambiguous_and_naive_inputs_fail_closed(self):
        for cp in ('', '1100', '00000', '31001', None, '11 00'):
            with self.subTest(cp=cp), self.assertRaises(fiscal_time.FiscalTimeError):
                fiscal_time.zone_name(cp)
        with self.assertRaises(fiscal_time.FiscalTimeError):
            fiscal_time.local_time('11000', datetime(2026, 1, 1))

    def test_daylight_gap_and_fold_are_not_guessed(self):
        with self.assertRaises(fiscal_time.FiscalTimeError):
            fiscal_time.local_wall_time_to_utc('32690', datetime(2026, 3, 8, 2, 30))
        with self.assertRaises(fiscal_time.FiscalTimeError):
            fiscal_time.local_wall_time_to_utc('32690', datetime(2026, 11, 1, 1, 30))
        self.assertEqual(fiscal_time.local_wall_time_to_utc('32690', datetime(2026, 11, 1, 3, 30)),
                         datetime(2026, 11, 1, 10, 30, tzinfo=timezone.utc))

    def test_catalog_ranges_do_not_overlap(self):
        data, _ = fiscal_time._catalog()
        previous = -1
        for start, end, zone, valid_from in data['ranges']:
            self.assertTrue(previous < start <= end <= 99999)
            self.assertTrue(0 <= zone < len(data['zones']))
            datetime.fromisoformat(valid_from)
            previous = end


if __name__ == '__main__':
    unittest.main()
