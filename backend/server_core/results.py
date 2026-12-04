"""Thesis results: reception per day of a plugin instance."""
from datetime import timedelta, timezone

from .models import PluginData
from .payloads import payload_value


def _mean(values):
    return round(sum(values) / len(values), 1) if values else None


def reception_by_day(plugin, start, end):
    """Rx packets, CRC errors and mean RSSI/SNR per UTC day, empty days included."""
    days = {}
    day = start.astimezone(timezone.utc).date()
    last = (end - timedelta(microseconds=1)).astimezone(timezone.utc).date()
    while day <= last:
        days[day] = {'packets': 0, 'crc_errors': 0, 'rssi': [], 'snr': []}
        day += timedelta(days=1)

    rows = (PluginData.objects
            .filter(plugin=plugin, message_type='rx', created_at__gte=start, created_at__lt=end)
            .values_list('created_at', 'payload'))
    for created_at, payload in rows:
        stats = days[created_at.astimezone(timezone.utc).date()]
        stats['packets'] += 1
        if payload_value(payload, 'crc_error', bool):
            stats['crc_errors'] += 1
        for key in ('rssi', 'snr'):
            value = payload_value(payload, key, (int, float))
            if value is not None:
                stats[key].append(value)

    return [
        {
            'date': day,
            'packets': stats['packets'],
            'crc_errors': stats['crc_errors'],
            'rssi_mean': _mean(stats['rssi']),
            'snr_mean': _mean(stats['snr']),
        }
        for day, stats in days.items()
    ]
