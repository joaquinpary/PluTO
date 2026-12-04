import json
from datetime import datetime, timezone

from django.test import SimpleTestCase, TestCase

from ..device_state import live_state, parse_device_topic, store_state, store_status
from ..models import Rotor

DEVICE_ID = 'a1b2c3d4e5f6'

# What the firmware publishes after accepting a batch.
STATE = {
    'v': 1,
    'ts_ms': 1789763398140,
    'clock_synced': True,
    'mode': 'tracking',
    'az_cdeg': 27000,
    'el_cdeg': 3000,
    'pan_mode': 'flipped',
    'batch': {
        't_sent_ms': 1789763398000,
        'received_ms': 1789763398140,
        'latency_ms': 140,
        'accepted': True,
        'error': None,
    },
    'rejected_total': 2,
}


def state(**overrides):
    document = dict(STATE, **overrides)
    return json.dumps(document).encode()


class ParseDeviceTopicTests(SimpleTestCase):
    def test_parses_status_and_state(self):
        self.assertEqual(parse_device_topic(f'device/{DEVICE_ID}/status'), (DEVICE_ID, 'status'))
        self.assertEqual(parse_device_topic(f'device/{DEVICE_ID}/state'), (DEVICE_ID, 'state'))

    def test_rejects_anything_else(self):
        for topic in (
            'device/subscription',
            f'device/{DEVICE_ID}/coordinates/polar',
            f'device/{DEVICE_ID.upper()}/state',
            f'device/{DEVICE_ID[:-1]}/state',
            f'device/{DEVICE_ID}/health',
            f'plugin/{DEVICE_ID}/state',
        ):
            with self.subTest(topic=topic):
                self.assertIsNone(parse_device_topic(topic))


class StoreStatusTests(TestCase):
    def test_online_registers_the_board(self):
        self.assertTrue(store_status(DEVICE_ID, b'online'))

        rotor = Rotor.objects.get(device_id=DEVICE_ID)
        self.assertTrue(rotor.online)
        self.assertIsNotNone(rotor.status_changed_at)

    def test_a_repeated_retained_status_does_not_move_the_timestamp(self):
        store_status(DEVICE_ID, b'online')
        first = Rotor.objects.get().status_changed_at

        store_status(DEVICE_ID, b'online')

        self.assertEqual(Rotor.objects.get().status_changed_at, first)

    def test_offline_from_the_last_will(self):
        store_status(DEVICE_ID, b'online')

        self.assertTrue(store_status(DEVICE_ID, b'offline'))

        self.assertFalse(Rotor.objects.get().online)

    def test_anything_else_is_rejected_without_registering(self):
        with self.assertLogs('server_core.device_state', level='WARNING'):
            self.assertFalse(store_status(DEVICE_ID, b'maybe'))
        self.assertFalse(Rotor.objects.exists())


class StoreStateTests(TestCase):
    def test_keeps_the_whole_document(self):
        self.assertTrue(store_state(DEVICE_ID, state()))

        rotor = Rotor.objects.get()
        self.assertEqual(rotor.device_id, DEVICE_ID)
        self.assertEqual(rotor.last_state, STATE)
        self.assertIsNotNone(rotor.last_state_at)

    def test_only_the_latest_state_is_kept(self):
        store_state(DEVICE_ID, state())
        first_at = Rotor.objects.get().last_state_at

        store_state(DEVICE_ID, state(mode='idle', az_cdeg=0))

        rotor = Rotor.objects.get()
        self.assertEqual((rotor.last_state['mode'], rotor.last_state['az_cdeg']), ('idle', 0))
        self.assertGreaterEqual(rotor.last_state_at, first_at)

    def test_non_objects_are_rejected(self):
        for payload in (b'{"v": 1', b'[1, 2]', b'\xff'):
            with self.subTest(payload=payload), self.assertLogs('server_core.device_state', level='WARNING'):
                self.assertFalse(store_state(DEVICE_ID, payload))
        self.assertFalse(Rotor.objects.exists())


class LiveStateTests(SimpleTestCase):
    AT = datetime(2026, 9, 18, 20, 29, 58, tzinfo=timezone.utc)

    def test_the_fields_of_a_state(self):
        self.assertEqual(live_state(STATE, self.AT), {
            'received_at': self.AT, 'mode': 'tracking', 'az_cdeg': 27000, 'el_cdeg': 3000,
            'pan_mode': 'flipped', 'batch_accepted': True, 'batch_error': '', 'clock_synced': True,
            'rejected_total': 2, 'meas': None, 'err_cdeg': None,
        })

    def test_a_rejected_batch(self):
        batch = {'t_sent_ms': None, 'received_ms': 1, 'latency_ms': None, 'accepted': False, 'error': 'bad_magic'}
        live = live_state(dict(STATE, batch=batch), self.AT)
        self.assertEqual((live['batch_accepted'], live['batch_error']), (False, 'bad_magic'))

    def test_an_idle_board_without_position_or_batch(self):
        live = live_state(dict(STATE, mode='idle', az_cdeg=None, el_cdeg=None, pan_mode=None, batch=None), self.AT)
        self.assertEqual((live['az_cdeg'], live['el_cdeg'], live['pan_mode'], live['batch_accepted']),
                         (None, None, '', None))

    def test_unexpected_types_come_out_empty(self):
        live = live_state(dict(STATE, az_cdeg='27000', clock_synced='yes', rejected_total=True, mode=7), self.AT)
        self.assertEqual((live['az_cdeg'], live['clock_synced'], live['rejected_total'], live['mode']),
                         (None, False, 0, ''))

    def test_the_encoders_when_the_board_has_them(self):
        live = live_state(dict(STATE, meas={'az_cdeg': 26990, 'el_cdeg': 3010}, err_cdeg=14), self.AT)
        self.assertEqual((live['meas'], live['err_cdeg']), ({'az_cdeg': 26990, 'el_cdeg': 3010}, 14))
