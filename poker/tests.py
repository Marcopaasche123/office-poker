from datetime import date, time
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Player, PokerSession, SessionEntry


class AdminSmokeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("admin", "admin@example.com", "pw")
        cls.alice = Player.objects.create(name="Alice", department="Eng")
        cls.bob = Player.objects.create(name="Bob", department="Sales")
        cls.session = PokerSession.objects.create(date=date(2026, 11, 1), default_buy_in=Decimal("20"))
        SessionEntry.objects.create(session=cls.session, player=cls.alice, buy_in_total=20, cash_out=35)
        SessionEntry.objects.create(session=cls.session, player=cls.bob, rebuys=1, cash_out=25)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_blank_buy_in_uses_session_default_times_rebuys(self):
        self.assertEqual(SessionEntry.objects.get(player=self.bob).buy_in_total, Decimal("40"))

    def test_session_discrepancy(self):
        self.assertEqual(self.session.discrepancy, Decimal("0"))

    def test_admin_pages_render(self):
        for url in [
            reverse("admin:index"),
            reverse("admin:poker_pokersession_changelist"),
            reverse("admin:poker_pokersession_change", args=[self.session.pk]),
            reverse("admin:poker_pokersession_add"),
            reverse("admin:poker_player_changelist") + "?o=-5",
            reverse("admin:poker_player_change", args=[self.alice.pk]),
            reverse("admin:poker_sessionentry_changelist"),
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_duration_from_times_crosses_midnight(self):
        s = PokerSession.objects.create(date=date(2026, 11, 2), start_time=time(21, 30), end_time=time(1, 0))
        self.assertEqual(s.duration_hours, Decimal("3.50"))

    def test_hourly_roi_and_bb(self):
        s = PokerSession.objects.create(
            date=date(2026, 11, 3), start_time=time(18), end_time=time(22), big_blind=Decimal("0.50")
        )
        full = SessionEntry.objects.create(session=s, player=self.alice, buy_in_total=20, cash_out=60)
        late = SessionEntry.objects.create(session=s, player=self.bob, buy_in_total=40, cash_out=0, hours_played=2)
        self.assertEqual(full.hourly_rate, Decimal("10.00"))  # +40 over 4h
        self.assertEqual(full.roi, Decimal("200.0"))
        self.assertEqual(full.bb_per_hour, Decimal("20.0"))
        self.assertEqual(late.hourly_rate, Decimal("-20.00"))  # -40 over 2h
        resp = self.client.get(reverse("admin:poker_pokersession_change", args=[s.pk]))
        self.assertContains(resp, "Biggest winner")
        self.assertContains(resp, "+10.00/h")
        # Leaderboard: Alice played 4h (first session had no times), so hourly = +40/4h.
        resp = self.client.get(reverse("admin:poker_player_changelist"))
        self.assertContains(resp, "4h 00m")
        self.assertContains(resp, "+10.00/h")
        self.assertContains(resp, "100% (2/2)")

    def test_player_leaderboard_net(self):
        resp = self.client.get(reverse("admin:poker_player_changelist"))
        self.assertContains(resp, "+15.00")  # Alice
        self.assertContains(resp, "-15.00")  # Bob
