from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Sum

TWO_PLACES = Decimal("0.01")


def _per_hour(amount, hours):
    if amount is None or not hours:
        return None
    return (Decimal(str(amount)) / Decimal(str(hours))).quantize(TWO_PLACES, ROUND_HALF_UP)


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
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True, help_text="Can be past midnight.")
    duration_hours = models.DecimalField(
        "duration (hours)",
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Worked out from the start and end times. Fill in by hand only if you didn't record the times.",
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

    def save(self, *args, **kwargs):
        if self.start_time and self.end_time:
            start = datetime.combine(self.date, self.start_time)
            end = datetime.combine(self.date, self.end_time)
            if end <= start:  # finished after midnight
                end += timedelta(days=1)
            hours = Decimal((end - start).total_seconds()) / 3600
            self.duration_hours = hours.quantize(TWO_PLACES, ROUND_HALF_UP)
        super().save(*args, **kwargs)

    @property
    def discrepancy(self):
        """Cash out minus money in. Should be 0 for a correctly recorded cash game."""
        agg = self.entries.aggregate(i=Sum("buy_in_total"), o=Sum("cash_out"))
        return (agg["o"] or 0) - (agg["i"] or 0)


class SessionEntry(models.Model):
    session = models.ForeignKey(PokerSession, on_delete=models.CASCADE, related_name="entries")
    player = models.ForeignKey(Player, on_delete=models.PROTECT, related_name="entries")
    buy_in_total = models.DecimalField(
        "total bought in",
        max_digits=8,
        decimal_places=2,
        blank=True,
        help_text="Initial buy-in plus all rebuys. Leave blank to use the session's default buy-in.",
    )
    rebuys = models.PositiveSmallIntegerField(default=0)
    cash_out = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    hours_played = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Leave blank if they played the whole session.",
    )
    finish_position = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Tournaments only.")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session", "player"], name="one_entry_per_player_per_session"),
        ]
        verbose_name_plural = "session entries"

    def __str__(self):
        return f"{self.player} in {self.session}"

    @property
    def net(self):
        if self.buy_in_total is None:
            return None
        return Decimal(str(self.cash_out or 0)) - Decimal(str(self.buy_in_total))

    @property
    def hours(self):
        if self.hours_played is not None:
            return self.hours_played
        return self.session.duration_hours if self.session_id else None

    @property
    def hourly_rate(self):
        return _per_hour(self.net, self.hours)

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
        return (self.net / Decimal(str(bb)) / Decimal(str(self.hours))).quantize(Decimal("0.1"), ROUND_HALF_UP)

    def save(self, *args, **kwargs):
        if self.buy_in_total is None:
            self.buy_in_total = self.session.default_buy_in * (1 + self.rebuys)
        super().save(*args, **kwargs)

    def clean(self):
        if self.buy_in_total is not None and self.buy_in_total < 0:
            raise ValidationError({"buy_in_total": "Can't be negative."})
        if self.cash_out is not None and self.cash_out < 0:
            raise ValidationError({"cash_out": "Can't be negative."})
        if self.hours_played is not None and self.hours_played <= 0:
            raise ValidationError({"hours_played": "Must be more than 0."})
