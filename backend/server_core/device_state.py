"""What the boards report about themselves (docs/contracts/device-state.md).

Pure parsing plus the ORM writes for what the board publishes on
device/<device_id>/status and device/<device_id>/state. The plugin bound to the
board forwards both to /api/device/... (server_core/api/ingest.py), and the board scan
reads the retained status directly (board_scan.py).
"""
import json
import logging
import re

from django.db.models.functions import Now
from django.utils import timezone as django_timezone

from .models import Rotor

logger = logging.getLogger(__name__)

DEVICE_STATUS_TOPIC = 'device/+/status'
DEVICE_STATE_TOPIC = 'device/+/state'

DEVICE_ID_RE = re.compile(r'^[0-9a-f]{12}$')
STATUSES = {'online': True, 'offline': False}


def parse_device_topic(topic):
    """'device/<device_id>/<status|state>' -> (device_id, leaf), or None."""
    parts = topic.split('/')
    if len(parts) != 3:
        return None

    namespace, device_id, leaf = parts
    if namespace != 'device' or not DEVICE_ID_RE.match(device_id) or leaf not in ('status', 'state'):
        return None

    return device_id, leaf


def store_status(device_id, payload):
    """Apply an online/offline message; False if it is neither."""
    online = STATUSES.get(payload.decode('utf-8', errors='replace').strip())
    if online is None:
        logger.warning('Ignoring unknown status %r from %s', payload[:32], device_id)
        return False

    rotor, _ = Rotor.objects.get_or_create(device_id=device_id)
    # The status is retained, so it comes again on every reconnection of the
    # plugin that forwards it and on every scan: only a real change moves
    # status_changed_at.
    if rotor.online != online or rotor.status_changed_at is None:
        rotor.online = online
        rotor.status_changed_at = django_timezone.now()
        rotor.save(update_fields=['online', 'status_changed_at'])
    return True


def _int(value):
    # bool is an int in Python.
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _bool(value):
    return value if isinstance(value, bool) else None


def _text(value, limit):
    return value[:limit] if isinstance(value, str) else ''


def store_state(device_id, payload):
    """Keep a state document as the board's latest; False if not a JSON object."""
    try:
        document = json.loads(payload.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning('Ignoring undecodable state from %s: %s', device_id, exc)
        return False

    if not isinstance(document, dict):
        logger.warning('Ignoring non-object state from %s', device_id)
        return False

    rotor, _ = Rotor.objects.get_or_create(device_id=device_id)
    # update() rather than save(): a PATCH of the board's settings must not
    # write back a stale state, nor this a stale setting.
    Rotor.objects.filter(pk=rotor.pk).update(last_state=document, last_state_at=Now())
    return True


def live_state(document, received_at):
    """The fields of a stored state document the front shows. Badly typed fields come out empty."""
    batch = document.get('batch') if isinstance(document.get('batch'), dict) else {}
    rejected_total = _int(document.get('rejected_total'))
    return {
        'received_at': received_at,
        'mode': _text(document.get('mode'), 16),
        'az_cdeg': _int(document.get('az_cdeg')),
        'el_cdeg': _int(document.get('el_cdeg')),
        'pan_mode': _text(document.get('pan_mode'), 16),
        'batch_accepted': _bool(batch.get('accepted')),
        'batch_error': _text(batch.get('error'), 32),
        'clock_synced': document.get('clock_synced') is True,
        'rejected_total': rejected_total if rejected_total and rejected_total > 0 else 0,
        'meas': measured_position(document),
        'err_cdeg': tracking_error(document),
    }


def measured_position(document):
    """meas as {'az_cdeg', 'el_cdeg'}, or None if missing or malformed (encoders only, KAN-22)."""
    meas = document.get('meas') if isinstance(document, dict) else None
    if not isinstance(meas, dict):
        return None
    az_cdeg, el_cdeg = _int(meas.get('az_cdeg')), _int(meas.get('el_cdeg'))
    if az_cdeg is None or el_cdeg is None:
        return None
    return {'az_cdeg': az_cdeg, 'el_cdeg': el_cdeg}


def tracking_error(document):
    """err_cdeg of a state document, or None."""
    return _int(document.get('err_cdeg')) if isinstance(document, dict) else None
