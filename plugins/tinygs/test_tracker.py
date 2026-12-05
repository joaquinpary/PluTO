import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from tracker import Assignment, Tracker, assigned_norad, assignment

NOW = datetime(2026, 9, 22, 15, 0, 0, tzinfo=timezone.utc)
STATION = {'lat': -31.4201, 'lon': -64.1888, 'alt': 470.0}

NOAA_19 = 33591
ISS = 25544


# The NOAA 19 elements of test_trajectory.py, packed the way TinyGS sends them.
NOAA_19_TLE = 'GgEJA4q2lQAAAAAPGPszWGoAADmeEVIjJacBVEAXuAFiyA=='


def tracking(norad=NOAA_19, satellite='NOAA 19', **extra):
    """What the station publishes on pluto/<device>/tracking (MQTT_Pluto.cpp)."""
    return dict({'station': 'My TinyGS', 'satellite': satellite, 'NORAD': norad, 'mode': 'LoRa',
                 'has_tle': True, 'tle': NOAA_19_TLE}, **extra)


def a_pass(start=NOW + timedelta(minutes=10), seconds=3):
    return [(start + timedelta(seconds=index), 120.0 + index, 20.0 + index, 1500.0) for index in range(seconds)]


class AssignedNoradTests(unittest.TestCase):
    def test_reads_the_catalog_number(self):
        self.assertEqual(assigned_norad(tracking()), NOAA_19)

    def test_the_boot_placeholder_is_not_a_satellite(self):
        # Before the TinyGS server assigns anything, the retained message says
        # "Waiting" with the compiled-in default NORAD, FossaSat-3.
        self.assertIsNone(assigned_norad(tracking(norad=46494, satellite='Waiting')))

    def test_anything_that_is_not_a_catalog_number_is_ignored(self):
        for document in (
            {'satellite': 'NOAA 19'},
            tracking(norad='33591'),
            tracking(norad=True),
            tracking(norad=0),
            tracking(norad=-5),
            'not a document',
            None,
        ):
            with self.subTest(document=document):
                self.assertIsNone(assigned_norad(document))


class AssignmentTests(unittest.TestCase):
    def test_carries_the_satellite_and_its_elements(self):
        self.assertEqual(assignment(tracking()), Assignment(NOAA_19, 'NOAA 19', NOAA_19_TLE))

    def test_a_station_without_the_forwarding_fork_sends_no_elements(self):
        document = tracking(has_tle=False)
        del document['tle']

        self.assertIsNone(assignment(document).tle)

    def test_the_boot_placeholder_is_no_assignment(self):
        self.assertIsNone(assignment(tracking(norad=46494, satellite='Waiting')))


class FakeClock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.compute = MagicMock(return_value=a_pass())
        self.submit = MagicMock()
        self.tracker = Tracker(
            station=STATION, submit=self.submit,
            min_elevation_deg=15.0, lookahead_minutes=25, sample_seconds=2,
            clock=self.clock, compute=self.compute,
        )

    def deliver(self, document):
        """What the worker thread does, run inline: queue and then process."""
        self.tracker.on_tracking(document)
        request = self.tracker.take_pending()
        return request is not None and self.tracker.process(request)

    def test_a_new_satellite_publishes_its_pass(self):
        self.assertTrue(self.deliver(tracking()))

        self.submit.assert_called_once()
        (document,) = self.submit.call_args.args
        self.assertEqual((document['type'], document['coord_format']), ('ENU', 'POLAR'))
        self.assertEqual(len(document['coordinates']), 3)

    def test_the_station_elements_and_the_settings_reach_the_propagator(self):
        self.deliver(tracking())

        satellite, station, now = self.compute.call_args.args
        self.assertEqual((satellite.model.satnum, satellite.name), (NOAA_19, 'NOAA 19'))
        self.assertAlmostEqual(satellite.model.no_kozai * 1440 / (2 * 3.141592653589793), 14.1348652, places=6)
        self.assertEqual((station, now), (STATION, NOW))
        self.assertEqual(self.compute.call_args.kwargs, {
            'min_elevation_deg': 15.0, 'lookahead_minutes': 25, 'sample_seconds': 2,
        })

    def test_logs_how_old_the_elements_are(self):
        # NOW is 2026-09-22 15:00 and the NOAA 19 epoch day 265.594, 14:15 the same day.
        with self.assertLogs('tracker', level='INFO') as logs:
            self.deliver(tracking())

        self.assertTrue(any('epoch 0.7 h old' in line for line in logs.output), logs.output)

    def test_without_elements_there_is_nothing_to_track(self):
        document = tracking(has_tle=False)
        del document['tle']

        with self.assertLogs('tracker', level='INFO') as logs:
            self.assertFalse(self.deliver(document))

        self.assertTrue(any('sent no TLE' in line for line in logs.output))
        self.compute.assert_not_called()
        self.submit.assert_not_called()

    def test_garbled_elements_are_skipped_with_a_warning(self):
        with self.assertLogs('tracker', level='WARNING'):
            self.assertFalse(self.deliver(tracking(tle='bm90IGEgVExF')))

        self.compute.assert_not_called()

    def test_the_heartbeat_does_not_republish_a_pass_that_is_still_ahead(self):
        self.deliver(tracking())
        self.clock.now = NOW + timedelta(minutes=5)

        self.assertFalse(self.deliver(tracking()))
        self.submit.assert_called_once()

    def test_fresh_elements_for_the_same_satellite_wait_for_its_next_pass(self):
        self.deliver(tracking())
        self.clock.now = NOW + timedelta(minutes=5)

        self.assertFalse(self.deliver(tracking(tle='FAEsBPP4WwAABf4H4WUItdsAAAaHCepQCyWRXFkGTQBimg==')))
        self.submit.assert_called_once()

    def test_a_different_satellite_publishes_again(self):
        self.deliver(tracking())

        self.assertTrue(self.deliver(tracking(norad=ISS, satellite='ISS')))
        self.assertEqual(self.submit.call_count, 2)

    def test_the_same_satellite_publishes_again_once_its_pass_is_over(self):
        self.deliver(tracking())
        # The 15 minute heartbeat after the pass ended is what catches the next.
        self.clock.now = a_pass()[-1][0] + timedelta(minutes=15)

        self.assertTrue(self.deliver(tracking()))
        self.assertEqual(self.submit.call_count, 2)

    def test_the_boot_placeholder_publishes_nothing(self):
        with self.assertLogs('tracker', level='INFO'):
            self.assertFalse(self.deliver(tracking(norad=46494, satellite='Waiting')))

        self.compute.assert_not_called()
        self.submit.assert_not_called()

    def test_no_pass_in_the_window_is_retried_on_the_next_message(self):
        self.compute.return_value = None

        with self.assertLogs('tracker', level='INFO'):
            self.assertFalse(self.deliver(tracking()))
        self.submit.assert_not_called()

        # Nothing was recorded, so the heartbeat tries again rather than being
        # taken for "already published".
        self.compute.return_value = a_pass()
        self.assertTrue(self.deliver(tracking()))

    def test_only_the_latest_satellite_waits_in_the_mailbox(self):
        self.tracker.on_tracking(tracking())
        self.tracker.on_tracking(tracking(norad=ISS, satellite='ISS'))

        self.assertEqual(self.tracker.take_pending().norad, ISS)
        self.assertIsNone(self.tracker.take_pending())

    def test_a_duplicate_queued_before_the_first_pass_was_recorded_is_dropped(self):
        # The retained message and the one sent on reconnect can both be queued
        # before the worker gets to the first; the second must not republish.
        request = assignment(tracking())
        self.assertTrue(self.tracker.process(request))

        self.assertFalse(self.tracker.process(request))
        self.submit.assert_called_once()


class WorkerThreadTests(unittest.TestCase):
    def test_a_failure_does_not_stop_the_worker(self):
        published = threading.Event()
        compute = MagicMock(side_effect=[RuntimeError('propagation failed'), a_pass()])
        tracker = Tracker(
            station=STATION, submit=lambda raw: published.set(),
            clock=FakeClock(), compute=compute,
        )
        tracker.start()

        with self.assertLogs('tracker', level='ERROR'):
            tracker.on_tracking(tracking())
            # Give the first, failing round time to run before the next message.
            for _ in range(100):
                if compute.call_count:
                    break
                threading.Event().wait(0.01)

        tracker.on_tracking(tracking(norad=ISS, satellite='ISS'))

        self.assertTrue(published.wait(timeout=5), 'the worker died after the first failure')


if __name__ == '__main__':
    unittest.main()
