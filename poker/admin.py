from django.contrib import admin, messages
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group, User
from django.db.models import (
    Count,
    DecimalField,
    F,
    FloatField,
    Max,
    Min,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Cast, Coalesce, Concat, NullIf
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from unfold.admin import ModelAdmin, TabularInline
from unfold.contrib.filters.admin import (
    BooleanRadioFilter,
    ChoicesDropdownFilter,
    RangeDateFilter,
    RelatedDropdownFilter,
)
from unfold.decorators import display
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

from .forms import EasyTimesMixin
from .models import Player, PokerSession, SessionEntry

ZERO = Value(0, output_field=DecimalField(max_digits=10, decimal_places=2))
ENTRY_NET = F("cash_out") - F("buy_in_total")


def signed(value, fmt="{:.2f}", suffix=""):
    """Render a signed number in green (up) / red (down)."""
    if value is None:
        return "–"
    cls = "num-pos" if value > 0 else "num-neg" if value < 0 else "num-zero"
    sign = "+" if value > 0 else ""
    return format_html('<span class="{}">{}{}{}</span>', cls, sign, fmt.format(value), suffix)


def minutes_fmt(minutes):
    if minutes is None:
        return "–"
    minutes = int(minutes)
    return f"{minutes // 60}h {minutes % 60:02d}m"


# ---------------------------------------------------------------- Auth (restyled with Unfold)

admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(BaseUserAdmin, ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm


@admin.register(Group)
class GroupAdmin(BaseGroupAdmin, ModelAdmin):
    pass


# ---------------------------------------------------------------- Shared entry metrics


class EntryMetricsMixin:
    """Read-only per-entry metric columns, shared by the inlines and the entry admin."""

    @admin.display(description="Net")
    def net_display(self, obj):
        return signed(obj.net) if obj.pk else "–"

    @admin.display(description="Time played")
    def hours_display(self, obj):
        return minutes_fmt(obj.minutes_played) if obj.pk else "–"

    @admin.display(description="Player", ordering="player__name")
    def name_display(self, obj):
        return obj.name

    @admin.display(description="Per hour")
    def hourly_display(self, obj):
        return signed(obj.hourly_rate, suffix="/h") if obj.pk else "–"

    @admin.display(description="ROI")
    def roi_display(self, obj):
        return signed(obj.roi, fmt="{:.1f}", suffix="%") if obj.pk else "–"

    @admin.display(description="BB/h")
    def bb_display(self, obj):
        return signed(obj.bb_per_hour, fmt="{:.1f}") if obj.pk else "–"


# ---------------------------------------------------------------- Sessions


class SessionEntryInline(EasyTimesMixin, EntryMetricsMixin, TabularInline):
    model = SessionEntry
    extra = 0
    tab = True
    show_title = False
    verbose_name = "player or guest"

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)
        formset.form.base_fields["player"].label = "Player (regular)"
        return formset
    verbose_name_plural = "Players & results"
    fields = (
        "player",
        "guest_name",
        "buy_in_total",
        "rebuys",
        "cash_out",
        "arrived_at",
        "left_at",
        "hours_display",
        "net_display",
        "hourly_display",
        "roi_display",
        "bb_display",
        "finish_position",
    )
    readonly_fields = ("hours_display", "net_display", "hourly_display", "roi_display", "bb_display")
    autocomplete_fields = ("player",)


def _top_entry(order):
    return (
        SessionEntry.objects.filter(session=OuterRef("pk"))
        .annotate(n=ENTRY_NET, who=Coalesce("player__name", Concat("guest_name", Value(" (guest)"))))
        .order_by(order)
    )


@admin.register(PokerSession)
class PokerSessionAdmin(EasyTimesMixin, ModelAdmin):
    list_display = (
        "session_header",
        "format_label",
        "duration_display",
        "player_count",
        "pot_display",
        "top_winner",
        "balance_display",
        "settled_label",
    )
    list_filter = (
        ("is_settled", BooleanRadioFilter),
        ("format", ChoicesDropdownFilter),
        ("game", ChoicesDropdownFilter),
        ("date", RangeDateFilter),
    )
    list_filter_submit = True
    search_fields = ("location", "notes", "entries__player__name", "entries__guest_name")
    date_hierarchy = "date"
    autocomplete_fields = ("host",)
    inlines = [SessionEntryInline]
    actions = ["mark_settled", "mark_unsettled"]
    readonly_fields = ("summary",)
    warn_unsaved_form = True
    compressed_fields = True
    fieldsets = (
        (
            "Session details",
            {
                "fields": (
                    ("date", "location"),
                    ("start_time", "end_time", "duration_minutes"),
                    ("game", "format"),
                    ("default_buy_in", "big_blind", "host"),
                    "is_settled",
                    "notes",
                ),
            },
        ),
    )

    def get_fieldsets(self, request, obj=None):
        fieldsets = tuple(super().get_fieldsets(request, obj))
        if obj and obj.entries.exists():
            return (("Results summary", {"fields": ("summary",)}),) + fieldsets
        return fieldsets

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .with_totals()
            .select_related("host")
            .annotate(
                _winner=Subquery(_top_entry("-n").values("who")[:1]),
                _winner_net=Subquery(_top_entry("-n").values("n")[:1]),
            )
        )

    def get_changeform_initial_data(self, request):
        return {"date": timezone.localdate(), **super().get_changeform_initial_data(request)}

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        session = form.instance
        if session.format == PokerSession.Format.CASH and session.discrepancy != 0:
            self.message_user(
                request,
                f"Heads up: cash-outs and buy-ins don't balance ({session.discrepancy:+.2f}).",
                messages.WARNING,
            )

    # -- list columns

    @display(description="Session", header=True, ordering="date")
    def session_header(self, obj):
        return f"{obj.date:%a %d %b %Y}", f"{obj.get_game_display()} · {obj.location}"

    @display(
        description="Format",
        ordering="format",
        label={PokerSession.Format.CASH.label: "info", PokerSession.Format.TOURNAMENT.label: "warning"},
    )
    def format_label(self, obj):
        return obj.get_format_display()

    @display(description="Status", ordering="is_settled", label={"Settled": "success", "Unpaid": "danger"})
    def settled_label(self, obj):
        return "Settled" if obj.is_settled else "Unpaid"

    @admin.display(description="Length", ordering="duration_minutes")
    def duration_display(self, obj):
        return minutes_fmt(obj.duration_minutes)

    @admin.display(description="Players", ordering="player_count")
    def player_count(self, obj):
        return obj.player_count

    @admin.display(description="Pot", ordering="total_in")
    def pot_display(self, obj):
        return f"{obj.total_in or 0:.2f}"

    @admin.display(description="Top winner", ordering="_winner_net")
    def top_winner(self, obj):
        if obj._winner is None:
            return "–"
        return format_html("{} {}", obj._winner, signed(obj._winner_net))

    @display(description="Balance", label={"Balanced": "success", "Off": "danger"})
    def balance_display(self, obj):
        if not obj.player_count:
            return None
        diff = (obj.total_out or 0) - (obj.total_in or 0)
        return "Balanced" if diff == 0 else "Off"

    # -- change-page summary

    @admin.display(description="")
    def summary(self, obj):
        entries = list(obj.entries.select_related("player", "session"))
        if not entries:
            return "–"
        total_in = sum(e.buy_in_total for e in entries)
        total_out = sum(e.cash_out for e in entries)
        ranked = sorted(entries, key=lambda e: e.net, reverse=True)
        winners = [e for e in entries if e.net > 0]
        losers = [e for e in entries if e.net < 0]
        rated = [e for e in entries if e.hourly_rate is not None]
        stats = [
            ("Length", minutes_fmt(obj.duration_minutes)),
            ("Players", f"{len(entries)}" + (f" ({sum(e.is_guest for e in entries)} guest)" if any(e.is_guest for e in entries) else "")),
            ("Total bought in", f"{total_in:.2f}"),
            ("Total cashed out", f"{total_out:.2f}"),
            ("Balance (should be 0)", signed(total_out - total_in)),
            ("Rebuys", sum(e.rebuys for e in entries)),
            ("Average buy-in", f"{total_in / len(entries):.2f}"),
            ("Money that changed hands", f"{sum(e.net for e in winners):.2f}"),
            ("Winners / losers", f"{len(winners)} / {len(losers)}"),
            ("Biggest winner", format_html("{}<br>{}", ranked[0].name, signed(ranked[0].net))),
            ("Biggest loser", format_html("{}<br>{}", ranked[-1].name, signed(ranked[-1].net))),
        ]
        if rated:
            best = max(rated, key=lambda e: e.hourly_rate)
            stats.append(("Best hourly rate", format_html("{}<br>{}", best.name, signed(best.hourly_rate, suffix="/h"))))
        return format_html(
            '<div class="poker-stats">{}</div>',
            format_html_join(
                "", '<div class="poker-stat"><div class="poker-stat-label">{}</div><div class="poker-stat-value">{}</div></div>', stats
            ),
        )

    # -- actions

    @admin.action(description="Mark selected sessions as settled")
    def mark_settled(self, request, queryset):
        n = queryset.update(is_settled=True)
        self.message_user(request, f"{n} session(s) marked as settled.")

    @admin.action(description="Mark selected sessions as not settled")
    def mark_unsettled(self, request, queryset):
        n = queryset.update(is_settled=False)
        self.message_user(request, f"{n} session(s) marked as not settled.")


# ---------------------------------------------------------------- Players


class PlayerEntryInline(EntryMetricsMixin, TabularInline):
    model = SessionEntry
    extra = 0
    tab = True
    show_title = False
    fields = (
        "session",
        "buy_in_total",
        "cash_out",
        "hours_display",
        "net_display",
        "hourly_display",
        "roi_display",
        "bb_display",
    )
    readonly_fields = fields
    can_delete = False
    ordering = ("-session__date",)
    verbose_name_plural = "Session history"

    def has_add_permission(self, request, obj=None):
        return False


def _float(expr):
    return Cast(expr, FloatField())


@admin.register(Player)
class PlayerAdmin(ModelAdmin):
    list_display = (
        "player_header",
        "sessions_played",
        "hours_display",
        "total_in_display",
        "total_out_display",
        "net_display",
        "hourly_display",
        "roi_display",
        "win_rate_display",
        "best_display",
        "worst_display",
        "last_played",
        "active_label",
    )
    list_filter = (("active", BooleanRadioFilter), "department")
    list_filter_submit = True
    search_fields = ("name", "email", "department")
    inlines = [PlayerEntryInline]
    ordering = ("name",)
    compressed_fields = True

    def get_queryset(self, request):
        timed = Q(entries__minutes_played__isnull=False)
        entry_net = F("entries__cash_out") - F("entries__buy_in_total")
        return (
            super()
            .get_queryset(request)
            .annotate(
                _sessions=Count("entries", distinct=True),
                _wins=Count("entries", filter=Q(entries__cash_out__gt=F("entries__buy_in_total"))),
                _minutes=Sum("entries__minutes_played"),
                _total_in=Coalesce(Sum("entries__buy_in_total"), ZERO),
                _total_out=Coalesce(Sum("entries__cash_out"), ZERO),
                _timed_net=Sum(entry_net, filter=timed),
                _best=Max(entry_net),
                _worst=Min(entry_net),
                _last_played=Max("entries__session__date"),
            )
            .annotate(
                _net=F("_total_out") - F("_total_in"),
                # Hourly only counts sessions where we know how long they played.
                _hourly=_float("_timed_net") * 60.0 / NullIf(_float("_minutes"), 0.0),
                _roi=_float(F("_total_out") - F("_total_in")) * 100.0 / NullIf(_float("_total_in"), 0.0),
                _win_rate=_float("_wins") * 100.0 / NullIf(_float("_sessions"), 0.0),
            )
        )

    @display(description="Player", header=True, ordering="name")
    def player_header(self, obj):
        initials = "".join(part[0] for part in obj.name.split()[:2]).upper()
        return obj.name, obj.department or "—", initials

    @display(description="Active", ordering="active", label={"Active": "success", "Retired": "danger"})
    def active_label(self, obj):
        return "Active" if obj.active else "Retired"

    @admin.display(description="Sessions", ordering="_sessions")
    def sessions_played(self, obj):
        return obj._sessions

    @admin.display(description="Time played", ordering="_minutes")
    def hours_display(self, obj):
        return minutes_fmt(obj._minutes)

    @admin.display(description="Bought in", ordering="_total_in")
    def total_in_display(self, obj):
        return f"{obj._total_in:.2f}"

    @admin.display(description="Cashed out", ordering="_total_out")
    def total_out_display(self, obj):
        return f"{obj._total_out:.2f}"

    @admin.display(description="Lifetime net", ordering="_net")
    def net_display(self, obj):
        return signed(obj._net)

    @admin.display(description="Per hour", ordering="_hourly")
    def hourly_display(self, obj):
        return signed(obj._hourly, suffix="/h")

    @admin.display(description="ROI", ordering="_roi")
    def roi_display(self, obj):
        return signed(obj._roi, fmt="{:.1f}", suffix="%")

    @admin.display(description="Winning sessions", ordering="_win_rate")
    def win_rate_display(self, obj):
        if obj._win_rate is None:
            return "–"
        return f"{obj._win_rate:.0f}% ({obj._wins}/{obj._sessions})"

    @admin.display(description="Best session", ordering="_best")
    def best_display(self, obj):
        return signed(obj._best)

    @admin.display(description="Worst session", ordering="_worst")
    def worst_display(self, obj):
        return signed(obj._worst)

    @admin.display(description="Last played", ordering="_last_played")
    def last_played(self, obj):
        return obj._last_played or "–"


# ---------------------------------------------------------------- Entries


@admin.register(SessionEntry)
class SessionEntryAdmin(EasyTimesMixin, EntryMetricsMixin, ModelAdmin):
    list_display = (
        "session",
        "name_display",
        "buy_in_total",
        "rebuys",
        "cash_out",
        "hours_display",
        "net_display",
        "hourly_display",
        "roi_display",
        "finish_position",
    )
    list_filter = (
        ("session__format", ChoicesDropdownFilter),
        ("player", RelatedDropdownFilter),
        ("session__date", RangeDateFilter),
    )
    list_filter_submit = True
    search_fields = ("player__name", "guest_name", "session__location")
    autocomplete_fields = ("player", "session")
    list_select_related = ("player", "session")
