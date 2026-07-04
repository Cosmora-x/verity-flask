# VerityOne API (Flask)

Multi-tenant community hall booking API — Phase 1 (spec §7). Pairs with the
`verity-react` frontend.

## Dev quick start

```bash
docker compose up -d                       # Postgres 16 on host port 55432
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
copy .env.example .env
set FLASK_APP=wsgi.py && .venv/Scripts/python -m flask db upgrade
.venv/Scripts/python seed.py               # demo venue, rooms, rates, users
.venv/Scripts/python wsgi.py               # API on http://127.0.0.1:8000
```

> Postgres is published on **55432** because this machine has native Postgres
> installs squatting on 5432 and 5433.

Seed accounts:

| Account | Email | Password |
|---|---|---|
| Org admin | admin@verityone.dev | admin1234 |
| Venue admin (Hazel) | hazel@verityone.dev | hazel1234 |
| Customer | customer@verityone.dev | customer1234 |

## Dev stubs

- **Payments** (`PAYMENTS_MODE=stub`): payment intents are fabricated and always
  succeed; refunds always succeed. The full flow (hold → intent → pay → webhook
  confirm → refund) is identical to live mode — `app/services/payments.py` is
  the only file to swap for real Stripe.
- **Email** (`EMAIL_MODE=console`): confirmation/cancellation/manager emails are
  logged to the Flask console instead of SendGrid.

## Architecture notes

- **Slot holds** (spec §3.6/§9.1): `HELD` rows with `locked_until`; availability
  reads filter lazily, stale holds are flipped opportunistically before each new
  hold insert. Overlap integrity is a Postgres `EXCLUDE USING gist` constraint —
  concurrent double-booking is impossible.
- **Money** in pence; rates snapshotted onto bookings at hold time.
- **Times** stored UTC (`timestamptz`), displayed Europe/London; recurring
  series expand per-date in venue-local time so BST is handled.
- Migrations are the schema source of truth (`flask db upgrade`); the initial
  migration is the spec §9 DDL verbatim.

## Smoke test

With the server running, exercise the whole API (booking flow, TEN rules,
double-book rejection, webhook idempotency, admin ops):
run the script in the session scratchpad or hit the endpoints per
`app/routes/`.
