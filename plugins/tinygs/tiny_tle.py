"""The orbital elements the station forwards, and the satellite built from them.

TinyGS sends each station the elements of the satellite it assigns, packed in 34
bytes, and the station fork forwards them base64-encoded as "tle" in its
tracking message. They are the elements of the very satellite the station
listens to, including those TinyGS gives a made-up NORAD, which no public
catalog has. The layout is the one P13Satellite_tGS::tle() decodes in AioP13
(tinyGS/lib/AioP13/src/AioP13.cpp): big-endian integers at fixed scales.

Pure: no network, no clock.
"""
import base64
import binascii
import math
from collections import namedtuple
from datetime import datetime, timedelta, timezone

from sgp4.api import WGS72, Satrec
from skyfield.api import EarthSatellite

PACKED_SIZE = 34

TinyTle = namedtuple('TinyTle', 'year day inc raan ecc argp ma mean_motion')

# SGP4 counts its epoch in days from this instant.
_SGP4_EPOCH_ZERO = datetime(1949, 12, 31, tzinfo=timezone.utc)


def _uint(raw, offset, size):
    return int.from_bytes(raw[offset:offset + size], 'big')


def decode(text):
    """The base64 "tle" of a tracking message -> TinyTle. Raises ValueError if it is not one."""
    if not isinstance(text, str):
        raise ValueError('the TLE must be a base64 string')
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f'the TLE is not valid base64: {exc}') from None
    if len(raw) != PACKED_SIZE:
        raise ValueError(f'the TLE must be {PACKED_SIZE} bytes, got {len(raw)}')

    two_digit_year = raw[0]
    # The same pivot as the two-digit years of a text TLE.
    year = two_digit_year + (2000 if two_digit_year < 58 else 1900)
    # Bytes 7-10 (first derivative of the mean motion) and 31-33 (revolution
    # number) are skipped: SGP4 does not use either.
    tle = TinyTle(
        year=year,
        day=_uint(raw, 1, 2) + _uint(raw, 3, 4) / 1e8,
        inc=_uint(raw, 11, 3) / 1e4,
        raan=_uint(raw, 14, 3) / 1e4,
        ecc=_uint(raw, 17, 4) / 1e7,
        argp=_uint(raw, 21, 3) / 1e4,
        ma=_uint(raw, 24, 3) / 1e4,
        mean_motion=_uint(raw, 27, 4) / 1e8,
    )

    # Zero bytes or a garbled field would still decode; these catch them
    # before SGP4 turns them into a satellite somewhere impossible.
    if not 1 <= tle.day < 367:
        raise ValueError(f'day of year {tle.day} is out of range')
    if not tle.inc <= 180:
        raise ValueError(f'inclination {tle.inc} is out of range')
    if not tle.ecc < 1:
        raise ValueError(f'eccentricity {tle.ecc} is not an ellipse')
    if not 0 < tle.mean_motion < 20:
        raise ValueError(f'mean motion {tle.mean_motion} rev/day is out of range')
    for name in ('raan', 'argp', 'ma'):
        if not getattr(tle, name) < 360:
            raise ValueError(f'{name} {getattr(tle, name)} is out of range')
    return tle


def epoch_datetime(tle):
    """The instant the elements describe, in UTC."""
    return datetime(tle.year, 1, 1, tzinfo=timezone.utc) + timedelta(days=tle.day - 1)


def to_satellite(tle, norad, name, ts):
    """A skyfield satellite propagated with SGP4 from the station's elements."""
    epoch = (epoch_datetime(tle) - _SGP4_EPOCH_ZERO).total_seconds() / 86400
    satrec = Satrec()
    # B* is not in the packed format, so drag is left out. Measured over passes
    # above Córdoba, that moves TIANQI-16 (~900 km) by 0.004 degrees with a
    # day-old TLE. The mean motion derivatives go in as zero too: SGP4 ignores
    # them, and the packed one has no sign anyway.
    satrec.sgp4init(
        WGS72, 'i', norad, epoch,
        0.0, 0.0, 0.0,
        tle.ecc,
        math.radians(tle.argp),
        math.radians(tle.inc),
        math.radians(tle.ma),
        tle.mean_motion * 2 * math.pi / 1440,
        math.radians(tle.raan),
    )
    satellite = EarthSatellite.from_satrec(satrec, ts)
    satellite.name = name
    return satellite
