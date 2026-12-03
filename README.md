# Office Poker

A small Django app to run a recurring office poker game: log sessions, buy-ins and cash-outs, settle who owes what, and see a leaderboard with per-player stats. It is built entirely on the Django admin (themed with [Unfold](https://github.com/unfoldadmin/django-unfold)), so there is no custom frontend to maintain.

## Features

- **Sessions:** date, start/end time (handles games that run past midnight), game type (Hold'em, etc.), cash or tournament format, default buy-in and big blind.
- **Entries per player:** buy-ins, rebuys, cash-out, hours played and tournament finish position. A blank buy-in falls back to the session default × rebuys.
- **Settlement check:** each session flags a *discrepancy* when total cash-out does not match total money in, so mistakes are caught before anyone gets paid.
- **Player stats:** net result, hourly rate, ROI and big blinds per hour.
- **Dashboard:** totals (money moved, sessions, hours, unsettled sessions) and a leaderboard on the admin home page.
- **Phone-friendly:** in development the app adds the PC's LAN address to `ALLOWED_HOSTS`, so anyone on the same Wi-Fi can open the admin from their phone.

## Quickstart

```bash
python -m venv .venv && .venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate && python manage.py createsuperuser
python manage.py runserver 0.0.0.0:8000             # open http://localhost:8000/admin/
```

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_DEBUG` | `true` | Set to `false` outside local use. |
| `DJANGO_SECRET_KEY` | dev-only key | **Required** when `DJANGO_DEBUG=false`. |
| `DJANGO_ALLOWED_HOSTS` | — | Extra hosts, comma-separated. |

## Tests

```bash
python manage.py test
```

Covers buy-in defaults, settlement discrepancies, durations across midnight, hourly/ROI/bb-per-hour maths, the leaderboard and that every admin page renders.

## Design notes

- **Admin-only UI.** For a handful of trusted users, the Django admin gives auth, CRUD, filters and search for free. Unfold makes it look like a product instead of a back office.
- **Money as `Decimal`.** All amounts and rates use `Decimal` with explicit rounding, never floats.
- **Derived fields computed on save** (duration, buy-in totals) so the database stays queryable for the dashboard aggregates.

## Stack

Python · Django 6 · django-unfold · SQLite

## License

MIT
