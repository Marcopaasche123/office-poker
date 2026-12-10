from datetime import date, time
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .forms import format_minutes, format_time, parse_minutes, parse_time
from .models import Player, PokerSession, SessionEntry


class ParsingTests(SimpleTestCase):
    def test_times(self):
        cases = {
            "6pm": time(18, 0),
            "6 PM": time(18, 0),
            "6:30pm": time(18, 30),
            "6.30pm": time(18, 30),
            "6": time(18, 0),  # evening by default
            "7:45": time(19, 45),
            "18:30": time(18, 30),
            "1830": time(18, 30),
            "1": time(1, 0),  # 1 to 4 = after midnight
            "1am": time(1, 0),
            "2:15": time(2, 15),
            "12am": time(0, 0),
            "12pm": time(12, 0),
            "00:30": time(0, 30),
            "06:00": time(6, 0),
            "6am": time(6, 0),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_time(text), expected)

    def test_bad_times(self):
        for text in ["25", "6:75", "13pm", "six"]:
            with self.subTest(text=text), self.assertRaises(ValidationError):
                parse_time(text)

    def test_time_display(self):
        self.assertEqual(format_time(time(18, 0)), "6pm")
        self.assertEqual(format_time(time(18, 30)), "6:30pm")
        self.assertEqual(format_time(time(0, 15)), "12:15am")

    def test_lengths(self):
        cases = {"4h30": 270, "4h 30m": 270, "4:30": 270, "270m": 270, "90 min": 90, "4": 240, "4.5": 270, "4,5": 270, "45m": 45}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_minutes(text), expected)
        self.assertEqual(format_minutes(270), "4h30")
        self.assertEqual(format_minutes(240), "4h")


class TimeAtTableTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = Player.objects.create(name="Alice")
        cls.bob = Player.objects.create(name="Bob")
        cls.session = PokerSession.objects.create(
            date=date(2026, 11, 1), start_time=time(18), end_time=time(1, 30), big_blind=Decimal("0.50")
        )

    def test_session_length_past_midnight(self):
        self.assertEqual(self.session.duration_minutes, 450)  # 18:00 -> 01:30

    def test_whole_session_when_no_times(self):
        e = SessionEntry.objects.create(session=self.session, player=self.alice, buy_in_total=20, cash_out=65)
        self.assertEqual(e.minutes_played, 450)
        self.assertEqual(e.hourly_rate, Decimal("6.00"))  # +45 over 7.5h

    def test_arrive_late_leave_after_midnight(self):
        e = SessionEntry.objects.create(
            session=self.session, player=self.bob, buy_in_total=20, cash_out=0, arrived_at=time(19, 20), left_at=time(0, 50)
        )
        self.assertEqual(e.minutes_played, 330)  # 19:20 -> 00:50 = 5h30
        self.assertEqual(e.hourly_rate, Decimal("-3.64"))
        self.assertEqual(e.bb_per_hour, Decimal("-7.3"))

    def test_arrived_a_bit_before_start_is_same_day(self):
        e = SessionEntry.objects.create(session=self.session, player=self.bob, buy_in_total=20, arrived_at=time(17, 45))
        self.assertEqual(e.minutes_played, 465)  # 17:45 -> 01:30

    def test_changing_session_times_updates_players(self):
        e = SessionEntry.objects.create(session=self.session, player=self.alice, buy_in_total=20, cash_out=20)
        self.session.end_time = time(23)
        self.session.save()
        e.refresh_from_db()
        self.assertEqual(e.minutes_played, 300)

    def test_typed_length_without_times(self):
        s = PokerSession.objects.create(date=date(2026, 11, 2), duration_minutes=200)
        e = SessionEntry.objects.create(session=s, player=self.alice, buy_in_total=20)
        self.assertEqual(e.minutes_played, 200)


class GuestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.session = PokerSession.objects.create(date=date(2026, 11, 1), start_time=time(18), end_time=time(22))

    def test_guest_entry(self):
        e = SessionEntry.objects.create(session=self.session, guest_name="  Pepe ", buy_in_total=20, cash_out=30)
        self.assertEqual(e.name, "Pepe (guest)")
        self.assertTrue(e.is_guest)
        self.assertEqual(Player.objects.count(), 0)  # guests don't become players

    def test_player_or_guest_required(self):
        with self.assertRaises(ValidationError):
            SessionEntry(session=self.session, buy_in_total=20).clean()
        p = Player.objects.create(name="Alice")
        with self.assertRaises(ValidationError):
            SessionEntry(session=self.session, player=p, guest_name="Pepe", buy_in_total=20).clean()


class AdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("admin", "admin@example.com", "pw")
        cls.alice = Player.objects.create(name="Alice", department="Eng")
        cls.bob = Player.objects.create(name="Bob", department="Sales")
        cls.session = PokerSession.objects.create(
            date=date(2026, 11, 1), start_time=time(18), end_time=time(22), default_buy_in=Decimal("20")
        )
        SessionEntry.objects.create(session=cls.session, player=cls.alice, buy_in_total=20, cash_out=60)
        SessionEntry.objects.create(session=cls.session, player=cls.bob, rebuys=1, cash_out=0, left_at=time(20))
        SessionEntry.objects.create(session=cls.session, guest_name="Pepe", buy_in_total=20, cash_out=20)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_blank_buy_in_uses_default_times_rebuys(self):
        self.assertEqual(SessionEntry.objects.get(player=self.bob).buy_in_total, Decimal("40"))

    def test_pages_render(self):
        for url in [
            reverse("admin:index"),
            reverse("admin:poker_pokersession_changelist"),
            reverse("admin:poker_pokersession_change", args=[self.session.pk]),
            reverse("admin:poker_pokersession_add"),
            reverse("admin:poker_player_changelist"),
            reverse("admin:poker_player_change", args=[self.alice.pk]),
            reverse("admin:poker_sessionentry_changelist"),
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_session_page_shows_easy_times_and_guest(self):
        resp = self.client.get(reverse("admin:poker_pokersession_change", args=[self.session.pk]))
        self.assertContains(resp, 'value="6pm"')
        self.assertContains(resp, 'value="10pm"')
        self.assertContains(resp, 'value="Pepe"')
        self.assertContains(resp, "1 guest")  # players tile in the dashboard
        self.assertContains(resp, "Chip leaderboard")
        html = resp.content.decode()
        board = html[html.index("Chip leaderboard"):]
        # Ranked by final chips: Alice 60, Pepe 20, Bob 0 (bust)
        self.assertLess(board.index("Alice"), board.index("Pepe"))
        self.assertLess(board.index("Pepe"), board.index("Bob"))
        self.assertIn("🥇", board)

    def test_leaderboard_excludes_guests_and_uses_minutes(self):
        resp = self.client.get(reverse("admin:poker_player_changelist"))
        self.assertContains(resp, "+40.00")  # Alice
        self.assertContains(resp, "+10.00/h")  # +40 over 4h
        self.assertContains(resp, "-20.00/h")  # Bob: -40 over 2h (left at 8pm)
        self.assertNotContains(resp, "Pepe")

    def test_add_session_with_typed_times_and_guest(self):
        url = reverse("admin:poker_pokersession_add")
        data = {
            "date": "2026-11-20",
            "start_time": "6pm",
            "end_time": "1",
            "duration_minutes": "",
            "location": "Office",
            "game": "holdem",
            "format": "cash",
            "default_buy_in": "20",
            "big_blind": "",
            "host": "",
            "notes": "",
            "entries-TOTAL_FORMS": "2",
            "entries-INITIAL_FORMS": "0",
            "entries-MIN_NUM_FORMS": "0",
            "entries-MAX_NUM_FORMS": "1000",
            "entries-0-player": str(self.alice.pk),
            "entries-0-guest_name": "",
            "entries-0-buy_in_total": "20",
            "entries-0-rebuys": "0",
            "entries-0-cash_out": "35",
            "entries-0-arrived_at": "6:45pm",
            "entries-0-left_at": "12:15am",
            "entries-0-finish_position": "",
            "entries-1-player": "",
            "entries-1-guest_name": "Pepe",
            "entries-1-buy_in_total": "20",
            "entries-1-rebuys": "0",
            "entries-1-cash_out": "5",
            "entries-1-arrived_at": "",
            "entries-1-left_at": "",
            "entries-1-finish_position": "",
        }
        resp = self.client.post(url, data)
        self.assertEqual(resp.status_code, 302, resp.content.decode()[:3000] if resp.status_code != 302 else "")
        s = PokerSession.objects.get(date=date(2026, 11, 20))
        self.assertEqual((s.start_time, s.end_time, s.duration_minutes), (time(18), time(1), 420))
        alice = s.entries.get(player=self.alice)
        self.assertEqual(alice.minutes_played, 330)  # 6:45pm -> 12:15am
        self.assertEqual(s.entries.get(guest_name="Pepe").minutes_played, 420)
