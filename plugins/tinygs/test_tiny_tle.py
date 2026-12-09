import base64
import unittest
from datetime import datetime, timedelta, timezone

from skyfield.api import EarthSatellite

from tiny_tle import PACKED_SIZE, decode, epoch_datetime, to_satellite
from trajectory import timescale

NOAA_19_LINES = (
    '1 33591U 09005A   26265.59422357 -.00000002  00000+0  22595-4 0  9992',
    '2 33591  98.9435 336.4970 0014750 113.5139 246.7585 14.13486520908247',
)
# Those NOAA 19 elements packed in the 34-byte layout AioP13 decodes.
NOAA_19 = 'GgEJA4q2lQAAAAAPGPszWGoAADmeEVIjJacBVEAXuAFiyA=='

# The sample commented out in tinyGS/src/Radio/Radio.cpp. The comment calls it
# the ISS, but it decodes to a sun-synchronous satellite with a 2021 epoch.
RADIO_CPP_SAMPLE = bytes([
    0x15, 0x01, 0x62, 0x05, 0x4D, 0xB5, 0xED, 0x00, 0x00, 0x04, 0xBB, 0x0E, 0xE8, 0xD3, 0x2C, 0x7D, 0x47,
    0x00, 0x00, 0x48, 0x5A, 0x18, 0xE0, 0xEE, 0x1E, 0x14, 0xCD, 0x59, 0xA4, 0x45, 0x1C, 0x00, 0x1A, 0x4F,
])


def packed(raw):
    return base64.b64encode(raw).decode()


class DecodeTests(unittest.TestCase):
    def test_reads_every_element_at_its_scale(self):
        tle = decode(NOAA_19)

        self.assertEqual(tle.year, 2026)
        self.assertAlmostEqual(tle.day, 265.59422357, places=8)
        self.assertAlmostEqual(tle.inc, 98.9435, places=6)
        self.assertAlmostEqual(tle.raan, 336.4970, places=6)
        self.assertAlmostEqual(tle.ecc, 0.0014750, places=9)
        self.assertAlmostEqual(tle.argp, 113.5139, places=6)
        self.assertAlmostEqual(tle.ma, 246.7585, places=6)
        self.assertAlmostEqual(tle.mean_motion, 14.13486520, places=8)

    def test_reads_the_sample_in_the_station_firmware(self):
        tle = decode(packed(RADIO_CPP_SAMPLE))

        self.assertEqual(tle.year, 2021)
        self.assertAlmostEqual(tle.inc, 97.7107, places=6)
        self.assertAlmostEqual(tle.mean_motion, 15.0393782, places=7)

    def test_two_digit_years_pivot_like_a_text_tle(self):
        raw = bytearray(RADIO_CPP_SAMPLE)
        raw[0] = 98

        self.assertEqual(decode(packed(bytes(raw))).year, 1998)

    def test_anything_but_34_bytes_is_rejected(self):
        for size in (0, 33, 35, 64):
            with self.subTest(size=size):
                raw = (RADIO_CPP_SAMPLE * 2)[:size]
                with self.assertRaises(ValueError):
                    decode(packed(raw))

    def test_text_that_is_not_base64_is_rejected(self):
        for text in ('not base64!', NOAA_19[:-3], None, 1234):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    decode(text)

    def test_values_no_orbit_can_have_are_rejected(self):
        def with_field(offset, value, size):
            raw = bytearray(RADIO_CPP_SAMPLE)
            raw[offset:offset + size] = value.to_bytes(size, 'big')
            return packed(bytes(raw))

        for label, text in (
            ('day 0', with_field(1, 0, 2)),
            ('inclination 200 deg', with_field(11, 2_000_000, 3)),
            ('eccentricity 1', with_field(17, 10_000_000, 4)),
            ('no mean motion', with_field(27, 0, 4)),
            ('mean anomaly 400 deg', with_field(24, 4_000_000, 3)),
            ('all zeros', packed(bytes(PACKED_SIZE))),
        ):
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    decode(text)


class EpochTests(unittest.TestCase):
    def test_the_day_of_year_counts_from_the_first_of_january(self):
        epoch = epoch_datetime(decode(NOAA_19))

        self.assertEqual(epoch.replace(microsecond=0), datetime(2026, 9, 22, 14, 15, 40, tzinfo=timezone.utc))


class ToSatelliteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.full = EarthSatellite(*NOAA_19_LINES, 'NOAA 19', timescale)
        cls.packed = to_satellite(decode(NOAA_19), 33591, 'NOAA 19', timescale)

    def distance_km(self, hours):
        t = timescale.from_datetime(epoch_datetime(decode(NOAA_19)) + timedelta(hours=hours))
        delta = self.full.at(t).position.km - self.packed.at(t).position.km
        return float((delta ** 2).sum() ** 0.5)

    def test_keeps_the_name_and_catalog_number(self):
        self.assertEqual((self.packed.name, self.packed.model.satnum), ('NOAA 19', 33591))

    def test_matches_the_full_element_set_at_the_epoch(self):
        # The packed scales keep every digit of a text TLE: only B* is missing.
        self.assertLess(self.distance_km(0), 0.1)

    def test_leaving_out_drag_stays_small_a_day_later(self):
        self.assertLess(self.distance_km(24), 0.5)


if __name__ == '__main__':
    unittest.main()
