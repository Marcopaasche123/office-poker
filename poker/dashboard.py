"""Data for the Unfold admin dashboard (see UNFOLD["DASHBOARD_CALLBACK"])."""

import json

from django.db.models import Count, F, Sum
from django.urls import reverse
from django.utils.html import format_html

from .admin import hours_fmt, signed
from .models import Player, PokerSession, SessionEntry


def dashboard_callback(request, context):
    entries = SessionEntry.objects.all()
    totals = entries.aggregate(money=Sum("buy_in_total"))
    sessions = PokerSession.objects.with_totals()
    session_count = sessions.count()
    hours = sum((s.duration_hours or 0) for s in PokerSession.objects.only("duration_hours"))
    unpaid = PokerSession.objects.filter(is_settled=False).count()

    # Leaderboard (lifetime net per player)
    board = list(
        Player.objects.annotate(
            n_sessions=Count("entries"),
            net=Sum(F("entries__cash_out") - F("entries__buy_in_total")),
        )
        .filter(n_sessions__gt=0)
        .order_by("-net")
    )

    def player_link(p):
        return format_html('<a class="font-medium" href="{}">{}</a>', reverse("admin:poker_player_change", args=[p.pk]), p.name)

    leaderboard = {
        "headers": ["#", "Player", "Sessions", "Net"],
        "rows": [[i, player_link(p), p.n_sessions, signed(p.net)] for i, p in enumerate(board[:8], start=1)],
    }

    # Recent sessions
    recent = sessions.order_by("-date")[:6]
    recent_table = {
        "headers": ["Date", "Game", "Players", "Length", "Pot"],
        "rows": [
            [
                format_html(
                    '<a class="font-medium" href="{}">{}</a>',
                    reverse("admin:poker_pokersession_change", args=[s.pk]),
                    f"{s.date:%d %b %Y}",
                ),
                s.get_game_display(),
                s.player_count,
                hours_fmt(s.duration_hours),
                f"{s.total_in or 0:.2f}",
            ]
            for s in recent
        ],
    }

    # Bar chart: lifetime net per player
    chart_players = board[:12]
    chart = {
        "labels": [p.name for p in chart_players],
        "datasets": [
            {
                "label": "Lifetime net",
                # Unfold's defaults draw 4px-wide bars; give them some body.
                "maxBarThickness": 56,
                "barPercentage": 0.6,
                "borderRadius": 4,
                "data": [float(p.net or 0) for p in chart_players],
                "backgroundColor": [
                    "#059669" if (p.net or 0) >= 0 else "#ef4444" for p in chart_players
                ],
            }
        ],
    }

    biggest = (
        entries.annotate(n=F("cash_out") - F("buy_in_total")).select_related("player", "session").order_by("-n").first()
    )

    context.update(
        {
            "kpis": [
                {"title": "Sessions played", "value": session_count, "sub": f"{unpaid} not settled yet"},
                {"title": "Hours at the table", "value": hours_fmt(hours) if hours else "–", "sub": "across all sessions"},
                {"title": "Money in play", "value": f"{totals['money'] or 0:.2f}", "sub": "total bought in, all time"},
                {
                    "title": "Biggest single win",
                    "value": signed(biggest.net) if biggest and biggest.net > 0 else "–",
                    "sub": f"{biggest.player} · {biggest.session.date:%d %b %Y}" if biggest and biggest.net > 0 else "no wins yet",
                },
            ],
            "leaderboard": leaderboard,
            "recent_sessions": recent_table,
            "net_chart": json.dumps(chart),
            "has_chart": bool(chart_players),
        }
    )
    return context
