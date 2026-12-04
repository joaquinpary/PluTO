from django.db import migrations, models
from django.db.models import OuterRef, Subquery


def keep_latest_state(apps, schema_editor):
    """Each board keeps the document of its latest state; the rest of the history goes."""
    Rotor = apps.get_model('server_core', 'Rotor')
    RotorState = apps.get_model('server_core', 'RotorState')
    latest = RotorState.objects.filter(rotor=OuterRef('pk')).order_by('-received_at', '-pk').values('payload')[:1]
    Rotor.objects.filter(last_state_at__isnull=False).update(last_state=Subquery(latest))


class Migration(migrations.Migration):

    dependencies = [
        ('server_core', '0009_move_station_to_rotor'),
    ]

    operations = [
        migrations.AddField(
            model_name='rotor',
            name='last_state',
            field=models.JSONField(blank=True, null=True),
        ),
        # Backwards there is no history to bring back.
        migrations.RunPython(keep_latest_state, migrations.RunPython.noop),
        migrations.DeleteModel(
            name='RotorState',
        ),
    ]
