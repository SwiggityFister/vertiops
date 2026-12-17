"""Storage for pads and bookings.

PostgresStore relies on an exclusion constraint so two overlapping bookings
on the same pad are impossible even with several replicas writing at once.
MemoryStore does the same check under a lock (single process only).
"""
import threading
from datetime import datetime

# Fictional vertiports and pads used as seed data.
SEED_PADS = [
    ("KUL-SEN-A", "KL Sentral Vertiport", "Pad A"),
    ("KUL-SEN-B", "KL Sentral Vertiport", "Pad B"),
    ("SZB-SUB-A", "Subang Skypark Vertiport", "Pad A"),
    ("PTJ-PUT-A", "Putrajaya Waterfront Vertiport", "Pad A"),
]


class NotFound(Exception):
    pass


class PadClosed(Exception):
    pass


class BookingClash(Exception):
    pass


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


class MemoryStore:
    def __init__(self):
        self._lock = threading.Lock()
        self._pads = {}
        self._bookings = {}
        self._next_id = 1

    def init(self):
        for pad_id, vertiport, name in SEED_PADS:
            self._pads.setdefault(pad_id, {"id": pad_id, "vertiport": vertiport, "name": name, "status": "available"})

    def ping(self) -> bool:
        return True

    def list_pads(self):
        return sorted(self._pads.values(), key=lambda p: p["id"])

    def set_pad_status(self, pad_id, status):
        if pad_id not in self._pads:
            raise NotFound(f"pad {pad_id} not found")
        self._pads[pad_id]["status"] = status
        return self._pads[pad_id]

    def list_bookings(self):
        rows = sorted(self._bookings.values(), key=lambda b: b["_start"])
        return [{k: v for k, v in b.items() if not k.startswith("_")} for b in rows]

    def create_booking(self, pad_id, callsign, start, end):
        with self._lock:
            pad = self._pads.get(pad_id)
            if not pad:
                raise NotFound(f"pad {pad_id} not found")
            if pad["status"] == "closed":
                raise PadClosed(f"pad {pad_id} is closed")
            for b in self._bookings.values():
                if b["pad_id"] == pad_id and start < b["_end"] and end > b["_start"]:
                    raise BookingClash(f"pad {pad_id} already booked by {b['callsign']} in that window")
            booking = {
                "id": self._next_id, "pad_id": pad_id, "callsign": callsign,
                "start_utc": _iso(start), "end_utc": _iso(end), "_start": start, "_end": end,
            }
            self._bookings[self._next_id] = booking
            self._next_id += 1
        return {k: v for k, v in booking.items() if not k.startswith("_")}

    def delete_booking(self, booking_id):
        if self._bookings.pop(booking_id, None) is None:
            raise NotFound(f"booking {booking_id} not found")


class PostgresStore:
    SCHEMA = """
    CREATE EXTENSION IF NOT EXISTS btree_gist;
    CREATE TABLE IF NOT EXISTS pads (
        id        text PRIMARY KEY,
        vertiport text NOT NULL,
        name      text NOT NULL,
        status    text NOT NULL DEFAULT 'available'
                  CHECK (status IN ('available', 'occupied', 'closed'))
    );
    CREATE TABLE IF NOT EXISTS bookings (
        id        bigserial PRIMARY KEY,
        pad_id    text NOT NULL REFERENCES pads(id),
        callsign  text NOT NULL,
        start_utc timestamptz NOT NULL,
        end_utc   timestamptz NOT NULL,
        CHECK (end_utc > start_utc),
        -- no two bookings on the same pad may overlap in time
        EXCLUDE USING gist (pad_id WITH =, tstzrange(start_utc, end_utc) WITH &&)
    );
    """

    def __init__(self, url: str):
        import psycopg  # imported lazily so MemoryStore needs no driver

        self._psycopg = psycopg
        self._url = url

    def _conn(self):
        return self._psycopg.connect(self._url, connect_timeout=3, autocommit=True)

    def init(self):
        with self._conn() as c:
            # advisory lock so replicas starting together don't race on schema creation
            c.execute("SELECT pg_advisory_lock(42)")
            try:
                c.execute(self.SCHEMA)
                for pad_id, vertiport, name in SEED_PADS:
                    c.execute(
                        "INSERT INTO pads (id, vertiport, name) VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
                        (pad_id, vertiport, name),
                    )
            finally:
                c.execute("SELECT pg_advisory_unlock(42)")

    def ping(self) -> bool:
        try:
            with self._conn() as c:
                c.execute("SELECT 1")
            return True
        except Exception:
            return False

    def list_pads(self):
        with self._conn() as c:
            rows = c.execute("SELECT id, vertiport, name, status FROM pads ORDER BY id").fetchall()
        return [dict(zip(("id", "vertiport", "name", "status"), r)) for r in rows]

    def set_pad_status(self, pad_id, status):
        with self._conn() as c:
            row = c.execute(
                "UPDATE pads SET status = %s WHERE id = %s RETURNING id, vertiport, name, status", (status, pad_id)
            ).fetchone()
        if not row:
            raise NotFound(f"pad {pad_id} not found")
        return dict(zip(("id", "vertiport", "name", "status"), row))

    def list_bookings(self):
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, pad_id, callsign, start_utc, end_utc FROM bookings ORDER BY start_utc"
            ).fetchall()
        return [
            {"id": r[0], "pad_id": r[1], "callsign": r[2], "start_utc": _iso(r[3]), "end_utc": _iso(r[4])}
            for r in rows
        ]

    def create_booking(self, pad_id, callsign, start, end):
        errors = self._psycopg.errors
        with self._conn() as c:
            pad = c.execute("SELECT status FROM pads WHERE id = %s", (pad_id,)).fetchone()
            if not pad:
                raise NotFound(f"pad {pad_id} not found")
            if pad[0] == "closed":
                raise PadClosed(f"pad {pad_id} is closed")
            try:
                row = c.execute(
                    "INSERT INTO bookings (pad_id, callsign, start_utc, end_utc) VALUES (%s, %s, %s, %s) RETURNING id",
                    (pad_id, callsign, start, end),
                ).fetchone()
            except errors.ExclusionViolation:
                raise BookingClash(f"pad {pad_id} already has a booking in that window")
        return {"id": row[0], "pad_id": pad_id, "callsign": callsign, "start_utc": _iso(start), "end_utc": _iso(end)}

    def delete_booking(self, booking_id):
        with self._conn() as c:
            cur = c.execute("DELETE FROM bookings WHERE id = %s", (booking_id,))
        if cur.rowcount == 0:
            raise NotFound(f"booking {booking_id} not found")
