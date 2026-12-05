"""Límites de fecha y zonas fiscales sin conexiones externas ni PAC."""
import unittest
from datetime import datetime, timezone

from app.services import fiscal_time
from scripts.build_fiscal_timezones import build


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
        for cp in ('', '1100', '00000', '31001', None, '11 00', '１１０００'):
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

    def test_prepared_evidence_can_disambiguate_fall_back_but_rejects_wrong_zone(self):
        wall = datetime(2026, 11, 1, 1, 30)
        self.assertTrue(fiscal_time.prepared_wall_time_matches('32690', wall, datetime(2026, 11, 1, 7, 30, 10, tzinfo=timezone.utc)))
        self.assertTrue(fiscal_time.prepared_wall_time_matches('32690', wall, datetime(2026, 11, 1, 8, 30, 10, tzinfo=timezone.utc)))
        self.assertFalse(fiscal_time.prepared_wall_time_matches('32690', wall, datetime(2026, 11, 1, 9, 30, 10, tzinfo=timezone.utc)))
        self.assertFalse(fiscal_time.prepared_wall_time_matches('32690', datetime(2026, 3, 8, 2, 30), datetime(2026, 3, 8, 9, 30, tzinfo=timezone.utc)))

    def test_catalog_ranges_do_not_overlap(self):
        data, _ = fiscal_time._catalog()
        previous = -1
        for start, end, zone, valid_from in data['ranges']:
            self.assertTrue(previous < start <= end <= 99999)
            self.assertTrue(0 <= zone < len(data['zones']))
            datetime.fromisoformat(valid_from)
            previous = end

    def test_rebuilder_uses_law_for_chihuahua_and_omits_unknown_places(self):
        def row(cp, state, municipality, label):
            return (f"INSERT INTO cfdi_40_codigos_postales VALUES('{cp}','{state}','{municipality}',"
                    f"'',0,'2019-01-07','','{label}','','','','-6','','','','-6');")
        postal = '\n'.join([row('11000', 'CMX', '016', 'Tiempo del Centro'),
                            row('32880', 'CHH', '052', 'Tiempo del Centro'),
                            row('32000', 'CHH', '037', 'Tiempo del Centro en Frontera'),
                            row('31001', 'CHH', '', 'Tiempo del Centro')])
        muni = "\n".join(["INSERT INTO cfdi_40_municipios VALUES('052','CHH','Ojinaga','2022-01-01','');",
                           "INSERT INTO cfdi_40_municipios VALUES('037','CHH','Juárez','2022-01-01','');"])
        headers = 'codigo_postal,asentamiento,tipo,municipio,estado,ciudad,zona,url\n'
        sep = {name: headers for name in ('coahuila', 'nuevo-leon', 'tamaulipas', 'nayarit', 'chihuahua')}
        sep['chihuahua'] += '32880,Centro,Colonia,Ojinaga,Chihuahua,,,\n32000,Centro,Colonia,Juárez,Chihuahua,,,\n'
        result, accepted, excluded = build(postal, muni, sep)
        self.assertEqual((accepted, excluded), (3, 1))
        self.assertEqual([(r[0], result['zones'][r[2]]) for r in result['ranges']],
                         [(11000, 'America/Mexico_City'), (32000, 'America/Ciudad_Juarez'), (32880, 'America/Ojinaga')])


if __name__ == '__main__':
    unittest.main()
