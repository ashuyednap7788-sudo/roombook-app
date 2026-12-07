"""RoomBook backend: SQLite database + all business rules, in plain Python.
The Streamlit screens in app.py only call the functions in this file."""
import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "roombook.db")
FMT = "%Y-%m-%d %H:%M"


# ---------------------------------------------------------------- database helpers
def _conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c


def q(sql, args=(), one=False):
    """Run a SELECT. Returns a list of rows, or one row when one=True."""
    c = _conn()
    try:
        rows = c.execute(sql, args).fetchall()
    finally:
        c.close()
    return (rows[0] if rows else None) if one else rows


def run(sql, args=()):
    """Run an INSERT / UPDATE / DELETE. Returns the new row id."""
    c = _conn()
    try:
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid
    finally:
        c.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user');
CREATE TABLE IF NOT EXISTS rooms(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, capacity INTEGER NOT NULL,
  location TEXT, amenities TEXT, photo TEXT);
CREATE TABLE IF NOT EXISTS resources(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, quantity INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS bookings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  title TEXT NOT NULL, date TEXT NOT NULL, start_time TEXT NOT NULL, end_time TEXT NOT NULL,
  attendees INTEGER NOT NULL DEFAULT 1, reminded INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS booking_resources(
  booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
  resource_id INTEGER NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
  qty INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL, is_read INTEGER NOT NULL DEFAULT 0);
"""


def hash_pw(pw, salt=None):
    """Passwords are never stored as plain text: salted PBKDF2-SHA256."""
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100_000).hex()
    return salt + "$" + h


def check_pw(pw, stored):
    salt = stored.split("$")[0]
    return hmac.compare_digest(hash_pw(pw, salt), stored)


def init_db():
    c = _conn()
    c.executescript(SCHEMA)
    c.commit()
    c.close()
    if not q("SELECT 1 FROM users LIMIT 1"):
        _seed()


def _seed():
    run("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,?)", ("Admin User", "admin@demo.com", hash_pw("admin123"), "admin"))
    uid = run("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,?)", ("Demo User", "user@demo.com", hash_pw("user123"), "user"))
    rooms = [
        ("Bedroom", 6, "Floor 3", "Queen bed, lamps, quiet space", "images/bedroom.jpg"),
        ("Huddle Room", 4, "Floor 1", "Wall monitor, webcam, round table", "images/huddle_room.jpg"),
        ("Training Hall", 30, "Ground floor", "Projector, screen, rows of chairs", "images/training_hall.jpg"),
        ("Conference Room", 15, "Floor 2", "Video conferencing, large display, whiteboard", "images/conference_room.jpg"),
        ("Project Room", 12, "Floor 3", "Dual screens, writable walls", "images/project_room.jpg"),
    ]
    ids = [run("INSERT INTO rooms(name,capacity,location,amenities,photo) VALUES(?,?,?,?,?)", r) for r in rooms]
    for r in [("Portable Projector", 3), ("Video Conferencing Kit", 2), ("Rolling Whiteboard", 4), ("Loaner Laptop", 5)]:
        run("INSERT INTO resources(name,quantity) VALUES(?,?)", r)
    past = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")
    run("INSERT INTO bookings(user_id,room_id,title,date,start_time,end_time,attendees) VALUES(?,?,?,?,?,?,?)",
        (uid, ids[3], "Team retrospective (sample history)", past, "10:00", "11:00", 6))
    add_note(uid, "info", "Welcome to RoomBook. Confirmations and reminders will appear here.")
    add_note(1, "admin", "Admin tip: use Add New Room in the Admin tab to add rooms in future.")


# ---------------------------------------------------------------- users
def login(email, pw):
    u = q("SELECT * FROM users WHERE email=?", ((email or "").strip().lower(),), one=True)
    return u if u and check_pw(pw or "", u["password_hash"]) else None


def register(name, email, pw):
    """Returns an error message, or None when the account was created."""
    name, email = (name or "").strip(), (email or "").strip().lower()
    if not name or "@" not in email or len(pw or "") < 6:
        return "Enter a name, a valid email and a password of 6+ characters."
    if q("SELECT 1 FROM users WHERE email=?", (email,), one=True):
        return "That email is already registered."
    run("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,'user')", (name, email, hash_pw(pw)))
    return None


# ---------------------------------------------------------------- notifications
def add_note(user_id, kind, text):
    run("INSERT INTO notifications(user_id,kind,text,created_at) VALUES(?,?,?,?)",
        (user_id, kind, text, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))


def notify_admins(text, skip=None):
    for a in q("SELECT id FROM users WHERE role='admin'"):
        if a["id"] != skip:
            add_note(a["id"], "admin", text)


def notify_all(text):
    for u in q("SELECT id, role FROM users"):
        add_note(u["id"], "admin" if u["role"] == "admin" else "info", text)


def notes(user_id, limit=25):
    return q("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit))


def unread_count(user_id):
    return q("SELECT COUNT(*) AS n FROM notifications WHERE user_id=? AND is_read=0", (user_id,), one=True)["n"]


def mark_all_read(user_id):
    run("UPDATE notifications SET is_read=1 WHERE user_id=?", (user_id,))


def gen_reminders(user_id):
    """Reminder for your bookings that start within the next 24 hours (created once)."""
    now = datetime.now()
    for b in q("SELECT b.*, r.name AS room_name FROM bookings b JOIN rooms r ON r.id=b.room_id WHERE b.user_id=? AND b.reminded=0", (user_id,)):
        start = datetime.strptime(b["date"] + " " + b["start_time"], FMT)
        if now < start <= now + timedelta(hours=24):
            run("UPDATE bookings SET reminded=1 WHERE id=?", (b["id"],))
            add_note(user_id, "remind", f"Reminder: \"{b['title']}\" in {b['room_name']} starts {b['date']} at {b['start_time']}")


# ---------------------------------------------------------------- rooms and resources (admin)
def rooms():
    return q("SELECT * FROM rooms ORDER BY id")


def resources():
    return q("SELECT * FROM resources ORDER BY id")


def add_room(admin, name, capacity, location, amenities, photo=None):
    if not name.strip() or capacity < 1:
        return "Enter a room name and a capacity of 1 or more."
    run("INSERT INTO rooms(name,capacity,location,amenities,photo) VALUES(?,?,?,?,?)",
        (name.strip(), int(capacity), location.strip(), amenities.strip(), photo))
    notify_all(f"New room added: {name.strip()} (up to {int(capacity)} people)")
    return None


def update_room(admin, rid, name, capacity, location, amenities):
    if not name.strip() or capacity < 1:
        return "Enter a room name and a capacity of 1 or more."
    run("UPDATE rooms SET name=?, capacity=?, location=?, amenities=? WHERE id=?",
        (name.strip(), int(capacity), location.strip(), amenities.strip(), rid))
    notify_admins(f"Room updated by {admin['name']}: {name.strip()}", skip=admin["id"])
    return None


def delete_room(admin, rid):
    r = q("SELECT name FROM rooms WHERE id=?", (rid,), one=True)
    run("DELETE FROM rooms WHERE id=?", (rid,))  # its bookings are removed too (ON DELETE CASCADE)
    if r:
        notify_admins(f"Room removed by {admin['name']}: {r['name']}", skip=admin["id"])


def add_resource(admin, name, quantity):
    if not name.strip() or quantity < 1:
        return "Enter an equipment name and a quantity of 1 or more."
    run("INSERT INTO resources(name,quantity) VALUES(?,?)", (name.strip(), int(quantity)))
    notify_all(f"New equipment added: {name.strip()} ({int(quantity)} available)")
    return None


def update_resource(admin, rid, name, quantity):
    if not name.strip() or quantity < 1:
        return "Enter an equipment name and a quantity of 1 or more."
    run("UPDATE resources SET name=?, quantity=? WHERE id=?", (name.strip(), int(quantity), rid))
    notify_admins(f"Equipment updated by {admin['name']}: {name.strip()}", skip=admin["id"])
    return None


def delete_resource(admin, rid):
    run("DELETE FROM resources WHERE id=?", (rid,))


# ---------------------------------------------------------------- conflict-free booking engine
# Two bookings overlap when:  newStart < existingEnd  AND  newEnd > existingStart
def room_clash(room_id, day, start, end, ignore_id=0):
    return q("SELECT * FROM bookings WHERE room_id=? AND date=? AND id!=? AND start_time<? AND end_time>?",
             (room_id, day, ignore_id, end, start), one=True)


def resource_used(resource_id, day, start, end, ignore_id=0):
    return q("""SELECT COALESCE(SUM(br.qty),0) AS n FROM booking_resources br JOIN bookings b ON b.id=br.booking_id
                WHERE br.resource_id=? AND b.date=? AND b.id!=? AND b.start_time<? AND b.end_time>?""",
             (resource_id, day, ignore_id, end, start), one=True)["n"]


def room_unavailable_reason(room, day, start, end, attendees=1):
    """None when the room can be booked; otherwise a short reason (used to grey rooms out)."""
    if attendees > room["capacity"]:
        return f"Too small for {attendees} people"
    c = room_clash(room["id"], day, start, end)
    return f"Already booked {c['start_time']}-{c['end_time']}" if c else None


def validate(room_id, title, day, start, end, attendees, res, ignore_id=0):
    if not title or not title.strip():
        return "Please enter a meeting title."
    if end <= start:
        return "The end time must be after the start time."
    if datetime.strptime(day + " " + start, FMT) < datetime.now():
        return "The start time is in the past."
    room = q("SELECT * FROM rooms WHERE id=?", (room_id,), one=True)
    if not room:
        return "Please choose a room."
    if attendees > room["capacity"]:
        return f"{room['name']} holds up to {room['capacity']} people."
    c = room_clash(room_id, day, start, end, ignore_id)
    if c:
        return f"{room['name']} is already booked {c['start_time']}-{c['end_time']} (\"{c['title']}\")."
    for rid, n in (res or {}).items():
        if n > 0:
            r = q("SELECT * FROM resources WHERE id=?", (rid,), one=True)
            if not r or resource_used(rid, day, start, end, ignore_id) + n > r["quantity"]:
                return f"Not enough {r['name'] if r else 'equipment'} available for that time."
    return None


def create_booking(user, room_id, title, day, start, end, attendees, res):
    """Returns an error message, or None when the booking was saved."""
    err = validate(room_id, title, day, start, end, attendees, res)
    if err:
        return err
    bid = run("INSERT INTO bookings(user_id,room_id,title,date,start_time,end_time,attendees) VALUES(?,?,?,?,?,?,?)",
              (user["id"], room_id, title.strip(), day, start, end, attendees))
    for rid, n in (res or {}).items():
        if n > 0:
            run("INSERT INTO booking_resources(booking_id,resource_id,qty) VALUES(?,?,?)", (bid, rid, n))
    room = q("SELECT name FROM rooms WHERE id=?", (room_id,), one=True)["name"]
    what = f"\"{title.strip()}\" in {room}, {day} {start}-{end}"
    add_note(user["id"], "confirm", "Booking confirmed: " + what)
    notify_admins(f"New booking by {user['name']}: " + what, skip=user["id"])
    return None


def _can_touch(user, b):
    return user["role"] == "admin" or b["user_id"] == user["id"]


def update_booking(bid, user, day, start, end):
    b = q("SELECT * FROM bookings WHERE id=?", (bid,), one=True)
    if not b or not _can_touch(user, b):
        return "You cannot change this booking."
    res = {r["resource_id"]: r["qty"] for r in q("SELECT * FROM booking_resources WHERE booking_id=?", (bid,))}
    err = validate(b["room_id"], b["title"], day, start, end, b["attendees"], res, ignore_id=bid)
    if err:
        return err
    run("UPDATE bookings SET date=?, start_time=?, end_time=?, reminded=0 WHERE id=?", (day, start, end, bid))
    room = q("SELECT name FROM rooms WHERE id=?", (b["room_id"],), one=True)["name"]
    what = f"\"{b['title']}\" in {room} is now {day} {start}-{end}"
    add_note(b["user_id"], "confirm", "Booking updated: " + what)
    notify_admins(f"Booking modified by {user['name']}: " + what, skip=user["id"])
    return None


def cancel_booking(bid, user):
    b = q("SELECT * FROM bookings WHERE id=?", (bid,), one=True)
    if not b or not _can_touch(user, b):
        return "You cannot cancel this booking."
    run("DELETE FROM bookings WHERE id=?", (bid,))
    add_note(b["user_id"], "info", f"Booking cancelled: \"{b['title']}\" on {b['date']} {b['start_time']}")
    notify_admins(f"Booking cancelled by {user['name']}: \"{b['title']}\"", skip=user["id"])
    return None


# ---------------------------------------------------------------- reading bookings
_BOOKING_Q = """SELECT b.*, r.name AS room_name, u.name AS user_name FROM bookings b
                JOIN rooms r ON r.id=b.room_id JOIN users u ON u.id=b.user_id"""


def bookings_for_user(uid):
    return q(_BOOKING_Q + " WHERE b.user_id=? ORDER BY b.date, b.start_time", (uid,))


def all_bookings():
    return q(_BOOKING_Q + " ORDER BY b.date, b.start_time")


def bookings_on(day):
    return q(_BOOKING_Q + " WHERE b.date=? ORDER BY b.start_time", (day,))


def booking_resources(bid):
    return q("SELECT r.name, br.qty FROM booking_resources br JOIN resources r ON r.id=br.resource_id WHERE br.booking_id=?", (bid,))


def is_upcoming(b):
    return datetime.strptime(b["date"] + " " + b["end_time"], FMT) > datetime.now()


def hours_per_room():
    """For the admin chart: total booked hours per room."""
    out = {r["name"]: 0.0 for r in rooms()}
    for b in all_bookings():
        mins = (datetime.strptime(b["end_time"], "%H:%M") - datetime.strptime(b["start_time"], "%H:%M")).seconds / 60
        out[b["room_name"]] = out.get(b["room_name"], 0) + mins / 60
    return list(out.items())
