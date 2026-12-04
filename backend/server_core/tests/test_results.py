from datetime import date, datetime, timezone

from django.test import TestCase

from ..models import PluginData, PluginInstance
from ..results import reception_by_day
from .test_api import FrontTestCase

START = datetime(2026, 9, 30, tzinfo=timezone.utc)
END = datetime(2026, 10, 2, tzinfo=timezone.utc)


def iso(value):
    return value.isoformat().replace('+00:00', 'Z')


class ReceptionByDayTests(TestCase):
    def setUp(self):
        self.plugin = PluginInstance.objects.create(name='tinygs-1', plugin_type='tinygs')

    def rx(self, created_at, payload, message_type='rx', plugin=None):
        PluginData.objects.create(plugin=plugin or self.plugin, message_type=message_type,
                                  payload=payload, created_at=created_at)

    def test_groups_the_rx_data_per_utc_day_and_keeps_quiet_days(self):
        day1 = datetime(2026, 10, 1, 10, tzinfo=timezone.utc)
        day2 = datetime(2026, 10, 2, 23, 59, tzinfo=timezone.utc)
        self.rx(day1, {'rssi': -100, 'snr': 5, 'crc_error': False})
        self.rx(day1, {'rssi': -110, 'snr': 3, 'crc_error': True})
        self.rx(day2, {'crc_error': False})                          # no rssi nor snr
        self.rx(day1, {'satellite': 'NOAA 19'}, message_type='tracking')
        other = PluginInstance.objects.create(name='tinygs-2', plugin_type='tinygs')
        self.rx(day1, {'rssi': -50}, plugin=other)

        days = reception_by_day(self.plugin, datetime(2026, 10, 1, tzinfo=timezone.utc),
                                datetime(2026, 10, 4, tzinfo=timezone.utc))

        self.assertEqual(days, [
            {'date': date(2026, 10, 1), 'packets': 2, 'crc_errors': 1, 'rssi_mean': -105.0, 'snr_mean': 4.0},
            {'date': date(2026, 10, 2), 'packets': 1, 'crc_errors': 0, 'rssi_mean': None, 'snr_mean': None},
            {'date': date(2026, 10, 3), 'packets': 0, 'crc_errors': 0, 'rssi_mean': None, 'snr_mean': None},
        ])


class ResultsApiTests(FrontTestCase):
    def setUp(self):
        super().setUp()
        self.plugin = PluginInstance.objects.create(name='tinygs-1', plugin_type='tinygs')

    def test_reception(self):
        PluginData.objects.create(plugin=self.plugin, message_type='rx', payload={'rssi': -100, 'snr': 2.5},
                                  created_at=datetime(2026, 10, 1, 12, tzinfo=timezone.utc))

        response = self.client.get('/api/results/reception', {
            'plugin': str(self.plugin.plugin_uuid), 'from': '2026-10-01T00:00:00Z', 'to': '2026-10-02T00:00:00Z',
        })

        self.assertEqual(response.json(), {'days': [
            {'date': '2026-10-01', 'packets': 1, 'crc_errors': 0, 'rssi_mean': -100.0, 'snr_mean': 2.5},
        ]})

    def test_reception_of_an_unknown_plugin_is_not_found(self):
        response = self.client.get('/api/results/reception', {
            'plugin': '00000000-0000-4000-8000-000000000000', 'from': iso(START), 'to': iso(END),
        })

        self.assertEqual(response.status_code, 404)

    def test_reception_csv(self):
        PluginData.objects.create(plugin=self.plugin, message_type='rx', payload={'rssi': -100, 'snr': 2.5},
                                  created_at=datetime(2026, 10, 1, 12, tzinfo=timezone.utc))

        response = self.client.get('/api/results/reception', {
            'plugin': str(self.plugin.plugin_uuid), 'from': '2026-10-01T00:00:00Z', 'to': '2026-10-03T00:00:00Z',
            'format': 'csv',
        })

        self.assertEqual(response['Content-Disposition'], 'attachment; filename="reception.csv"')
        self.assertEqual(response.content.decode().splitlines(), [
            'date,packets,crc_errors,rssi_mean,snr_mean',
            '2026-10-01,1,0,-100.0,2.5',
            '2026-10-02,0,0,,',
        ])
