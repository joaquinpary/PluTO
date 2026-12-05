"""Deciding when a new pass is worth computing, and computing it off the MQTT thread.

The tracking message arrives retained, again on every reconnect of the station,
and every 15 minutes as a heartbeat even when nothing changed. Acting on each
one would mean pointing at the same pass over and over. And the work cannot
run on paho's network thread: propagating a pass there would also stall the rx
forwarding this plugin already owes the server.

The orbit comes in the message itself: the station forwards the elements
TinyGS sent it with the assignment (tiny_tle.py), so nothing leaves the host.
"""
import logging
import threading
from collections import namedtuple
from datetime import datetime, timezone

import tiny_tle
from trajectory import build_raw_payload, next_pass, timescale

logger = logging.getLogger(__name__)

# What the station reports before the TinyGS server has assigned it anything:
# the name is a placeholder and the NORAD is the compiled-in default
# (FossaSat-3), not a satellite anybody asked to follow.
UNASSIGNED = 'Waiting'


def utc_now():
    return datetime.now(timezone.utc)


def assigned_norad(document):
    """The catalog number a tracking message asks to follow, or None."""
    if not isinstance(document, dict) or document.get('satellite') == UNASSIGNED:
        return None

    norad = document.get('NORAD')
    # bool is an int in Python, and True is not a catalog number.
    if isinstance(norad, bool) or not isinstance(norad, int) or norad <= 0:
        return None

    return norad


# What one tracking message asks for: the satellite and the elements to follow it with.
Assignment = namedtuple('Assignment', 'norad name tle')


def assignment(document):
    """The Assignment a tracking message carries, or None if it names no satellite."""
    norad = assigned_norad(document)
    if norad is None:
        return None
    name = document.get('satellite')
    tle = document.get('tle')
    return Assignment(
        norad=norad,
        name=name if isinstance(name, str) and name else str(norad),
        tle=tle if isinstance(tle, str) and tle else None,
    )


class Tracker:
    """Turns the satellite the station is following into a pass for the antenna."""

    def __init__(self, station, submit, min_elevation_deg=10.0,
                 lookahead_minutes=20, sample_seconds=1, clock=utc_now, compute=next_pass):
        self.station = station
        self.min_elevation_deg = min_elevation_deg
        self.lookahead_minutes = lookahead_minutes
        self.sample_seconds = sample_seconds
        # pluto_sdk.Antenna.submit: takes the raw pass and returns at once.
        self._submit = submit
        self._clock = clock
        self._compute = compute

        self.last_norad = None
        self.last_pass_end = None

        # A one-slot mailbox: only the latest satellite matters, so several
        # tracking messages in a row never queue repeated work.
        self._lock = threading.Lock()
        self._pending = None
        self._wake = threading.Event()

    def start(self):
        threading.Thread(target=self._run, name='tinygs-tracker', daemon=True).start()

    def on_tracking(self, document):
        """Queue a recompute if this tracking message calls for one."""
        request = assignment(document)
        if request is None:
            logger.info('The station has no satellite assigned yet, nothing to track')
            return

        # A fresh TLE for the satellite already being followed waits for its
        # next pass: re-planning the one in progress would gain nothing.
        if not self.needs_recompute(request.norad):
            logger.debug('Still following %s and its pass is not over, nothing to do', request.norad)
            return

        with self._lock:
            self._pending = request
        self._wake.set()

    def needs_recompute(self, norad):
        if norad != self.last_norad:
            return True
        # Same satellite, but the pass we published is over: the 15 minute
        # heartbeat is the tick that catches its next one.
        return self.last_pass_end is None or self._clock() >= self.last_pass_end

    def take_pending(self):
        with self._lock:
            request, self._pending = self._pending, None
        return request

    def process(self, request):
        """Hand the next pass of an Assignment to the antenna, unless one is already out. Returns whether it did."""
        norad, name = request.norad, request.name
        # Checked again here and not only when queued: the retained message and
        # the one the station sends on reconnect can land together, before the
        # first pass has been recorded.
        if not self.needs_recompute(norad):
            return False

        if request.tle is None:
            # A station without the forwarding fork, or one TinyGS sent no
            # elements: there is no other source to fall back on.
            logger.info('The station sent no TLE for %s (%s), nothing to track', name, norad)
            return False
        try:
            elements = tiny_tle.decode(request.tle)
        except ValueError as exc:
            logger.warning('Ignoring the TLE the station sent for %s (%s): %s', name, norad, exc)
            return False

        now = self._clock()
        # Logged on every computation to learn how fresh the TinyGS elements are,
        # since that is what bounds the error of leaving out B*.
        age_hours = (now - tiny_tle.epoch_datetime(elements)).total_seconds() / 3600
        logger.info('TLE of %s (%s): epoch %.1f h old', name, norad, age_hours)

        satellite = tiny_tle.to_satellite(elements, norad, name, timescale)
        points = self._compute(
            satellite, self.station, now,
            min_elevation_deg=self.min_elevation_deg,
            lookahead_minutes=self.lookahead_minutes,
            sample_seconds=self.sample_seconds,
        )
        if not points:
            # Nothing is recorded, so the next tracking message tries again.
            logger.info('No pass of %s (%s) starts within %s minutes', name, norad, self.lookahead_minutes)
            return False

        self._submit(build_raw_payload(self.station, points))
        self.last_norad = norad
        self.last_pass_end = points[-1][0]
        logger.info(
            'Pass of %s (%s) sent to the antenna: %s points from %s to %s',
            name, norad, len(points), points[0][0].isoformat(), points[-1][0].isoformat(),
        )
        return True

    def _run(self):
        while True:
            self._wake.wait()
            self._wake.clear()
            request = self.take_pending()
            if request is None:
                continue
            try:
                self.process(request)
            except Exception:
                # Log it and wait for the next tracking message rather than
                # lose the thread.
                logger.exception('Could not compute a pass for %s', request.norad)
