"""Guests, per-player arrive/leave times, and time stored in exact minutes.

Old data: session `duration_hours` becomes `duration_minutes`. A player's old
`hours_played` is kept exactly. If they played less than the whole session,
they are recorded as arriving at the session start and leaving that many
minutes later (the real arrival time was never stored, so correct it in the admin).
"""

from datetime import datetime, timedelta

import django.db.models.deletion
from django.db import migrations, models


def forwards(apps, schema_editor):
    PokerSession = apps.get_model("poker", "PokerSession")
    SessionEntry = apps.get_model("poker", "SessionEntry")

    for s in PokerSession.objects.all():
        if s.duration_hours is not None:
            s.duration_minutes = round(float(s.duration_hours) * 60)
            s.save(update_fields=["duration_minutes"])

    for e in SessionEntry.objects.select_related("session"):
        s = e.session
        if e.hours_played is None:
            e.minutes_played = s.duration_minutes
        else:
            e.minutes_played = round(float(e.hours_played) * 60)
            if e.minutes_played != s.duration_minutes and s.start_time:
                start = datetime.combine(s.date, s.start_time)
                e.left_at = (start + timedelta(minutes=e.minutes_played)).time()
                e.arrived_at = None  # blank = from the session start
        e.save(update_fields=["minutes_played", "arrived_at", "left_at"])


def backwards(apps, schema_editor):
    PokerSession = apps.get_model("poker", "PokerSession")
    SessionEntry = apps.get_model("poker", "SessionEntry")
    for s in PokerSession.objects.all():
        if s.duration_minutes is not None:
            s.duration_hours = round(s.duration_minutes / 60, 2)
            s.save(update_fields=["duration_hours"])
    for e in SessionEntry.objects.all():
        if e.minutes_played is not None:
            e.hours_played = round(e.minutes_played / 60, 2)
            e.save(update_fields=["hours_played"])


class Migration(migrations.Migration):
    dependencies = [
        ("poker", "0002_pokersession_big_blind_pokersession_duration_hours_and_more"),
    ]

    operations = [
        # New fields
        migrations.AddField(
            model_name="pokersession",
            name="duration_minutes",
            field=models.PositiveIntegerField(
                blank=True,
                help_text="Worked out from the start and end. Only type it (e.g. 4h30) if you didn't note the times.",
                null=True,
                verbose_name="length",
            ),
        ),
        migrations.AddField(
            model_name="sessionentry",
            name="guest_name",
            field=models.CharField(
                blank=True,
                help_text="Only for someone playing just this session. Guests don't go on the leaderboard.",
                max_length=100,
                verbose_name="guest",
            ),
        ),
        migrations.AddField(
            model_name="sessionentry",
            name="arrived_at",
            field=models.TimeField(
                blank=True, help_text="Leave blank if they were there from the start.", null=True, verbose_name="arrived"
            ),
        ),
        migrations.AddField(
            model_name="sessionentry",
            name="left_at",
            field=models.TimeField(
                blank=True, help_text="Leave blank if they stayed to the end.", null=True, verbose_name="left"
            ),
        ),
        migrations.AddField(
            model_name="sessionentry",
            name="minutes_played",
            field=models.PositiveIntegerField(blank=True, editable=False, null=True),
        ),
        # Copy the old hours over
        migrations.RunPython(forwards, backwards),
        # Drop the old hour fields
        migrations.RemoveField(model_name="pokersession", name="duration_hours"),
        migrations.RemoveField(model_name="sessionentry", name="hours_played"),
        # Players become optional (guests), with labels for the new form
        migrations.AlterField(
            model_name="sessionentry",
            name="player",
            field=models.ForeignKey(
                blank=True,
                help_text="A regular. For a one-off guest, leave this empty and type their name under Guest.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="entries",
                to="poker.player",
            ),
        ),
        migrations.AlterField(
            model_name="pokersession",
            name="start_time",
            field=models.TimeField(blank=True, null=True, verbose_name="starts"),
        ),
        migrations.AlterField(
            model_name="pokersession",
            name="end_time",
            field=models.TimeField(blank=True, help_text="Can be past midnight, e.g. 1am.", null=True, verbose_name="ends"),
        ),
        migrations.AddConstraint(
            model_name="sessionentry",
            constraint=models.UniqueConstraint(
                condition=~models.Q(guest_name=""),
                fields=("session", "guest_name"),
                name="one_entry_per_guest_per_session",
            ),
        ),
        migrations.AddConstraint(
            model_name="sessionentry",
            constraint=models.CheckConstraint(
                condition=(models.Q(player__isnull=False) & models.Q(guest_name=""))
                | (models.Q(player__isnull=True) & ~models.Q(guest_name="")),
                name="entry_is_player_or_guest",
            ),
        ),
    ]
