from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Sum

TWO_PLACES = Decimal("0.01")

# A time this many hours *before* the session start is read as "after midnight".
# E.g. session starts 18:00, someone leaves at 01:00 -> next day. Someone who
# arrives at 17:45 (just before the start) stays on the same day.
MIDNIGHT_SLACK = timedelta(hours=6)


def _per_hour(amount, minutes):
    if amount is None or not minutes:
        return None
    return (Decimal(str(amount)) * 60 / Decimal(minutes)).quantize(TWO_PLACES, ROUND_HALF_UP)


class Player(models.Model):
    name = models.CharField(max_length=100, unique=True)
    email = models.EmailField(blank=True)
    department = models.CharField(max_length=100, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SessionQuerySet(models.QuerySet):
    def with_totals(self):
        return self.annotate(
            player_count=models.Count("entries", distinct=True),
            total_in=Sum("entries__buy_in_total"),
            total_out=Sum("entries__cash_out"),
        )


class PokerSession(models.Model):
    class Game(models.TextChoices):
        HOLDEM = "holdem", "Texas Hold'em"
        OMAHA = "omaha", "Omaha"
        DEALERS_CHOICE = "dealers", "Dealer's choice"
        OTHER = "other", "Other"

    class Format(models.TextChoices):
        CASH = "cash", "Cash game"
        TOURNAMENT = "tournament", "Tournament"

    date = models.DateField()
    start_time = models.TimeField("starts", null=True, blank=True)
    end_time = models.TimeField("ends", null=True, blank=True, help_text="Can be past midnight, e.g. 1am.")
    duration_minutes = models.PositiveIntegerField(
        "length",
        null=True,
        blank=True,
        help_text="Worked out from the start and end. Only type it (e.g. 4h30) if you didn't note the times.",
    )
    location = models.CharField(max_length=100, default="Office")
    game = models.CharField(max_length=20, choices=Game.choices, default=Game.HOLDEM)
    format = models.CharField(max_length=20, choices=Format.choices, default=Format.CASH)
    default_buy_in = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("20.00"))
    big_blind = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Cash games: used to show results in big blinds per hour.",
    )
    host = models.ForeignKey(
        Player, on_delete=models.SET_NULL, null=True, blank=True, related_name="hosted_sessions"
    )
    is_settled = models.BooleanField(default=False, help_text="All payouts have been paid out.")
    notes = models.TextField(blank=True)

    objects = SessionQuerySet.as_manager()

    class Meta:
        ordering = ["-date"]
        verbose_name = "poker session"

    def __str__(self):
        return f"{self.date:%Y-%m-%d} – {self.get_game_display()} @ {self.location}"

    # -- time helpers (all clock times are on the session's date, or the day after if past midnight)

    @property
    def start_dt(self):
        return datetime.combine(self.date, self.start_time) if self.start_time else None

    @property
    def end_dt(self):
        if self.end_time:
            end = self.to_datetime(self.end_time)
            if self.start_dt and end <= self.start_dt:
                end += timedelta(days=1)
            return end
        if self.start_dt and self.duration_minutes:
            return self.start_dt + timedelta(minutes=self.duration_minutes)
        return None

    def to_datetime(self, t):
        """A clock time during this session, as a datetime (rolling past midnight when needed)."""
        dt = datetime.combine(self.date, t)
        if self.start_dt and dt < self.start_dt - MIDNIGHT_SLACK:
            dt += timedelta(days=1)
        return dt

    def save(self, *args, **kwargs):
        if self.start_time and self.end_time:
            self.duration_minutes = round((self.end_dt - self.start_dt).total_seconds() / 60)
        super().save(*args, **kwargs)
        # Session times feed into each player's time at the table.
        for entry in self.entries.all():
            minutes = entry.compute_minutes(self)
            if minutes != entry.minutes_played:
                SessionEntry.objects.filter(pk=entry.pk).update(minutes_played=minutes)

    @property
    def discrepancy(self):
        """Cash out minus money in. Should be 0 for a correctly recorded cash game."""
        agg = self.entries.aggregate(i=Sum("buy_in_total"), o=Sum("cash_out"))
        return (agg["o"] or 0) - (agg["i"] or 0)


class SessionEntry(models.Model):
    session = models.ForeignKey(PokerSession, on_delete=models.CASCADE, related_name="entries")
    player = models.ForeignKey(
        Player,
        on_delete=models.PROTECT,
        related_name="entries",
        null=True,
        blank=True,
        help_text="A regular. For a one-off guest, leave this empty and type their name under Guest.",
    )
    guest_name = models.CharField(
        "guest",
        max_length=100,
        blank=True,
        help_text="Only for someone playing just this session. Guests don't go on the leaderboard.",
    )
    buy_in_total = models.DecimalField(
        "total bought in",
        max_digits=8,
        decimal_places=2,
        blank=True,
        help_text="Initial buy-in plus all rebuys. Leave blank to use the session's default buy-in.",
    )
    rebuys = models.PositiveSmallIntegerField(default=0)
    cash_out = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    arrived_at = models.TimeField("arrived", null=True, blank=True, help_text="Leave blank if they were there from the start.")
    left_at = models.TimeField("left", null=True, blank=True, help_text="Leave blank if they stayed to the end.")
    minutes_played = models.PositiveIntegerField(null=True, blank=True, editable=False)
    finish_position = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Tournaments only.")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session", "player"], name="one_entry_per_player_per_session"),
            models.UniqueConstraint(
                fields=["session", "guest_name"],
                condition=~Q(guest_name=""),
                name="one_entry_per_guest_per_session",
            ),
            models.CheckConstraint(
                condition=(Q(player__isnull=False) & Q(guest_name=""))
                | (Q(player__isnull=True) & ~Q(guest_name="")),
                name="entry_is_player_or_guest",
            ),
        ]
        verbose_name_plural = "session entries"

    def __str__(self):
        return f"{self.name} in {self.session}"

    @property
    def is_guest(self):
        return self.player_id is None

    @property
    def name(self):
        if self.player_id:
            return self.player.name
        return f"{self.guest_name} (guest)"

    # -- time at the table

    def compute_minutes(self, session=None):
        session = session or self.session
        if self.arrived_at is None and self.left_at is None:
            return session.duration_minutes
        arrive = session.to_datetime(self.arrived_at) if self.arrived_at else session.start_dt
        leave = session.to_datetime(self.left_at) if self.left_at else session.end_dt
        if arrive is None or leave is None:
            return None
        if leave <= arrive:
            leave += timedelta(days=1)
        return round((leave - arrive).total_seconds() / 60)

    @property
    def net(self):
        if self.buy_in_total is None:
            return None
        return Decimal(str(self.cash_out or 0)) - Decimal(str(self.buy_in_total))

    @property
    def hourly_rate(self):
        return _per_hour(self.net, self.minutes_played)

    @property
    def roi(self):
        """Net result as a percentage of money put in."""
        if self.net is None or not self.buy_in_total:
            return None
        return (self.net / Decimal(str(self.buy_in_total)) * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)

    @property
    def bb_per_hour(self):
        bb = self.session.big_blind if self.session_id else None
        if not bb or self.hourly_rate is None:
            return None
        return (self.hourly_rate / Decimal(str(bb))).quantize(Decimal("0.1"), ROUND_HALF_UP)

    def save(self, *args, **kwargs):
        if self.buy_in_total is None:
            self.buy_in_total = self.session.default_buy_in * (1 + self.rebuys)
        self.guest_name = (self.guest_name or "").strip()
        self.minutes_played = self.compute_minutes()
        super().save(*args, **kwargs)

    def clean(self):
        self.guest_name = (self.guest_name or "").strip()
        if self.player_id and self.guest_name:
            raise ValidationError("Pick a regular player or type a guest name, not both.")
        if not self.player_id and not self.guest_name:
            raise ValidationError("Pick a player, or type a guest name.")
        if self.buy_in_total is not None and self.buy_in_total < 0:
            raise ValidationError({"buy_in_total": "Can't be negative."})
        if self.cash_out is not None and self.cash_out < 0:
            raise ValidationError({"cash_out": "Can't be negative."})
