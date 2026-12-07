"""RoomBook frontend, written in Python with Streamlit.
Run with:  streamlit run app.py
All data and rules come from backend.py (SQLite)."""
import html
import os
import time
from datetime import date, datetime, time as dtime

import pandas as pd
import streamlit as st
from streamlit_carousel import carousel
import backend as B

st.set_page_config(page_title="RoomBook", page_icon="🏢", layout="wide")
B.init_db()

st.markdown("""
<style>
.hero{background:linear-gradient(135deg,#0f766e,#4338ca);color:#fff;padding:18px 24px;border-radius:16px}
.hero h1{margin:0;color:#fff;font-size:1.8rem}
.hero span{opacity:.85}
.stButton>button[kind="primary"]{background:#1d4ed8;border-color:#1d4ed8}
</style>""", unsafe_allow_html=True)

if "user" not in st.session_state:
    st.session_state.user = None


# ------------------------------------------------------------------ small helpers
def path(p):
    return p if os.path.isabs(p) else os.path.join(B.BASE, p)


def show_photo(room, width=170):
    if room["photo"] and os.path.exists(path(room["photo"])):
        st.image(path(room["photo"]), width=width)
    else:
        st.markdown("## 🏢")


def hm(t):
    return t.strftime("%H:%M")


def ago(ts):
    mins = int((datetime.now() - datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")).total_seconds() // 60)
    return "Just now" if mins < 1 else f"{mins} min ago" if mins < 60 else f"{mins // 60} h ago" if mins < 1440 else ts[:10]


def flash(kind, text):
    st.session_state.flash = (kind, text)


def show_flash():
    f = st.session_state.pop("flash", None)
    if f:
        getattr(st, f[0])(f[1])


def _fill(email, pw):
    st.session_state.login_email = email
    st.session_state.login_pw = pw


# ------------------------------------------------------------------ login (split screen)
def login_page():
    left, right = st.columns([1.15, 1], gap="large")
    with left:
        if os.path.exists(path("images/logo.png")):
            st.image(path("images/logo.png"), width=170)
        st.markdown("# Find & Book Your **Perfect Space**")
        st.write("Book meeting rooms and shared equipment without clashes.")
        for t in ["Conflict-free scheduling", "Conference Room, Project Room and more",
                  "Live availability by date and time", "Notifications and meeting reminders"]:
            st.markdown("✅ " + t)
        carousel(
            items=[
                {"title": "Bedroom Suite", "text": "Quiet & comfortable rest space", "img": path("images/bedroom.jpg")},
                {"title": "Training Hall", "text": "Large capacity for workshops", "img": path("images/training_hall.jpg")},
                {"title": "Conference Room", "text": "Equipped for team meetings", "img": path("images/conference_room.jpg")},
            ],
            interval=3000,
        )
    with right:
        with st.container(border=True):
            st.subheader("Login")
            st.caption("Welcome back! Please login to continue.")
            st.text_input("Email", key="login_email", placeholder="Email")
            st.text_input("Password", type="password", key="login_pw", placeholder="Password")
            if st.button("Login", type="primary", key="do_login"):
                u = B.login(st.session_state.login_email, st.session_state.login_pw)
                if u:
                    st.session_state.user = dict(u)
                    st.rerun()
                else:
                    st.error("Wrong email or password.")
            
            with st.expander("Create an account"):
                n = st.text_input("Name", key="reg_name")
                e = st.text_input("Email", key="reg_email")
                p = st.text_input("Password (6+ characters)", type="password", key="reg_pw")
                if st.button("Sign Up", key="do_reg"):
                    err = B.register(n, e, p)
                    st.error(err) if err else st.success("Account created. You can login now.")


# ------------------------------------------------------------------ availability
def availability_tab():
    c1, c2, c3 = st.columns(3)
    day = c1.date_input("Date", value=date.today(), key="av_day").isoformat()
    mincap = c2.selectbox("Room size", [0, 4, 10, 20], key="av_cap",
                          format_func=lambda n: "Any size" if n == 0 else f"{n}+ people")
    use_slot = c3.checkbox("Search by time slot", key="av_slot")
    s = e = None
    if use_slot:
        t1, t2 = st.columns(2)
        s = hm(t1.time_input("Free from", dtime(14, 0), key="av_from", step=900))
        e = hm(t2.time_input("Free until", dtime(15, 0), key="av_to", step=900))
        if e <= s:
            st.error("The end time must be after the start time.")
            use_slot = False
    todays = B.bookings_on(day)
    shown = 0
    for r in B.rooms():
        if r["capacity"] < mincap:
            continue
        if use_slot and B.room_clash(r["id"], day, s, e):
            continue
        shown += 1
        with st.container(border=True):
            a, b = st.columns([1, 3])
            with a:
                show_photo(r)
            with b:
                st.markdown(f"**{r['name']}** · {r['capacity']} people · {r['location']}")
                st.caption(r["amenities"] or "")
                mine = [x for x in todays if x["room_id"] == r["id"]]
                if mine:
                    for x in mine:
                        st.markdown(f"🟦 **{x['start_time']}-{x['end_time']}** {x['title']} · _{x['user_name']}_")
                else:
                    st.success("Free all day")
    if use_slot:
        st.info(f"{shown} room(s) free on {day} from {s} to {e}.")
    elif shown == 0:
        st.warning("No rooms match.")


# ------------------------------------------------------------------ booking form with live availability
def book_tab(user):
    st.subheader("Book a room")
    title = st.text_input("Meeting title", key="bk_title", placeholder="e.g. Sprint planning")
    c1, c2 = st.columns(2)
    day = c1.date_input("Date", value=date.today(), min_value=date.today(), key="bk_day").isoformat()
    att = int(c2.number_input("Attendees", 1, 500, 2, key="bk_att"))
    c3, c4 = st.columns(2)
    s = hm(c3.time_input("Start time", dtime(9, 0), key="bk_s", step=900))
    e = hm(c4.time_input("End time", dtime(10, 0), key="bk_e", step=900))
    if e <= s:
        st.warning("The end time must be after the start time.")
        return
    avail, blocked = {}, []
    for r in B.rooms():
        why = B.room_unavailable_reason(r, day, s, e, att)
        if why:
            blocked.append(f"❌ **{r['name']}**: {why}")
        else:
            avail[r["id"]] = f"{r['name']} ({r['capacity']} people)"
    if avail:
        room_id = st.selectbox("Available rooms", list(avail), format_func=lambda i: avail[i], key="bk_room")
    else:
        room_id = None
        st.warning("No room is free for that slot. Try another time.")
    if blocked:
        with st.expander(f"Rooms not available for this slot ({len(blocked)})"):
            for line in blocked:
                st.markdown(line)
    st.markdown("**Add shared resources**")
    res = {}
    for r in B.resources():
        free = max(0, r["quantity"] - B.resource_used(r["id"], day, s, e))
        res[r["id"]] = int(st.number_input(f"{r['name']} ({free} of {r['quantity']} free)", 0, free, 0, 1,
                                           key=f"bk_res_{r['id']}_{free}", disabled=free == 0))
    if st.button("Confirm reservation", type="primary", key="bk_go", disabled=room_id is None):
        err = B.create_booking(user, room_id, title, day, s, e, att, res)
        if err:
            st.error(err)
        else:
            st.success("Reservation confirmed. Check the bell for your confirmation.")


# ------------------------------------------------------------------ reservations
def booking_card(b, user, prefix):
    bid = b["id"]
    with st.container(border=True):
        st.markdown(f"**{b['title']}**  \n{b['room_name']} · {b['date']} · {b['start_time']}-{b['end_time']}"
                    + (f" · {b['user_name']}" if prefix == "adm" else ""))
        tags = " ".join(f"`{r['name']} ×{r['qty']}`" for r in B.booking_resources(bid))
        if tags:
            st.markdown(tags)
        if not B.is_upcoming(b):
            st.caption("Completed")
            return
        with st.expander("Modify time"):
            d = st.date_input("Date", value=date.fromisoformat(b["date"]), min_value=date.today(), key=f"{prefix}d{bid}")
            c1, c2 = st.columns(2)
            s = c1.time_input("Start", datetime.strptime(b["start_time"], "%H:%M").time(), key=f"{prefix}s{bid}", step=900)
            e = c2.time_input("End", datetime.strptime(b["end_time"], "%H:%M").time(), key=f"{prefix}e{bid}", step=900)
            if st.button("Save changes", key=f"{prefix}sv{bid}"):
                err = B.update_booking(bid, user, d.isoformat(), hm(s), hm(e))
                if err:
                    st.error(err)
                else:
                    flash("success", "Reservation updated.")
                    st.rerun()
        with st.popover("Cancel booking"):
            st.write("Cancel this reservation?")
            if st.button("Yes, cancel it", key=f"{prefix}cx{bid}"):
                B.cancel_booking(bid, user)
                flash("success", "Reservation cancelled.")
                st.rerun()


def mine_tab(user):
    rows = B.bookings_for_user(user["id"])
    up = [b for b in rows if B.is_upcoming(b)]
    past = [b for b in rows if not B.is_upcoming(b)]
    st.subheader(f"Upcoming ({len(up)})")
    for b in up:
        booking_card(b, user, "my")
    if not up:
        st.caption("Nothing upcoming. Use the Book a room tab.")
    st.subheader(f"History ({len(past)})")
    for b in reversed(past):
        booking_card(b, user, "hs")
    if not past:
        st.caption("Past reservations appear here.")


# ------------------------------------------------------------------ admin
def admin_tab(user):
    st.subheader("Admin tools")
    a1, a2 = st.columns(2)
    with a1:
        with st.expander("➕ Add New Room"):
            with st.form("add_room", clear_on_submit=True):
                name = st.text_input("Room name")
                cap = st.number_input("Capacity (people)", 1, 500, 6)
                loc = st.text_input("Location / floor")
                am = st.text_input("Amenities")
                up = st.file_uploader("Photo (optional)", type=["jpg", "jpeg", "png"])
                if st.form_submit_button("Add room"):
                    photo = None
                    if up is not None:
                        os.makedirs(os.path.join(B.BASE, "images", "uploads"), exist_ok=True)
                        photo = f"images/uploads/room_{int(time.time())}{os.path.splitext(up.name)[1].lower()}"
                        with open(path(photo), "wb") as f:
                            f.write(up.getbuffer())
                    err = B.add_room(user, name, cap, loc, am, photo)
                    if err:
                        st.error(err)
                    else:
                        flash("success", f"Room added: {name}")
                        st.rerun()
    with a2:
        with st.expander("➕ Add Equipment"):
            with st.form("add_res", clear_on_submit=True):
                rn = st.text_input("Equipment name")
                rq = st.number_input("Quantity in stock", 1, 500, 2)
                if st.form_submit_button("Add equipment"):
                    err = B.add_resource(user, rn, rq)
                    if err:
                        st.error(err)
                    else:
                        flash("success", f"Equipment added: {rn}")
                        st.rerun()

    st.markdown("### Rooms")
    for r in B.rooms():
        with st.expander(f"{r['name']} · {r['capacity']} people · {r['location']}"):
            with st.form(f"er{r['id']}"):
                n = st.text_input("Name", r["name"])
                c = st.number_input("Capacity", 1, 500, int(r["capacity"]))
                l = st.text_input("Location", r["location"] or "")
                a = st.text_input("Amenities", r["amenities"] or "")
                if st.form_submit_button("Save room"):
                    err = B.update_room(user, r["id"], n, c, l, a)
                    if err:
                        st.error(err)
                    else:
                        flash("success", "Room saved.")
                        st.rerun()
            with st.popover("Delete room"):
                st.write("Delete this room and its bookings?")
                if st.button("Yes, delete", key=f"dr{r['id']}"):
                    B.delete_room(user, r["id"])
                    flash("success", "Room deleted.")
                    st.rerun()

    st.markdown("### Shared equipment")
    for r in B.resources():
        with st.expander(f"{r['name']} · {r['quantity']} in stock"):
            with st.form(f"eq{r['id']}"):
                n = st.text_input("Name", r["name"])
                c = st.number_input("Quantity", 1, 500, int(r["quantity"]))
                if st.form_submit_button("Save equipment"):
                    err = B.update_resource(user, r["id"], n, c)
                    if err:
                        st.error(err)
                    else:
                        flash("success", "Equipment saved.")
                        st.rerun()
            with st.popover("Delete equipment"):
                if st.button("Yes, delete", key=f"dq{r['id']}"):
                    B.delete_resource(user, r["id"])
                    flash("success", "Equipment deleted.")
                    st.rerun()

    st.markdown("### Usage analytics")
    df = pd.DataFrame(B.hours_per_room(), columns=["Room", "Booked hours"]).set_index("Room")
    st.bar_chart(df)

    st.markdown("### All upcoming reservations")
    ups = [b for b in B.all_bookings() if B.is_upcoming(b)]
    for b in ups:
        booking_card(b, user, "adm")
    if not ups:
        st.caption("No upcoming reservations.")


# ------------------------------------------------------------------ main page
def app_page():
    user = st.session_state.user
    admin = user["role"] == "admin"
    B.gen_reminders(user["id"])
    h1, h2, h3 = st.columns([6, 1, 1])
    with h1:
        st.markdown(f'<div class="hero"><h1>🏢 RoomBook</h1><span>Hello, {html.escape(user["name"])} · {user["role"]}</span></div>',
                    unsafe_allow_html=True)
    with h2:
        n = B.unread_count(user["id"])
        with st.popover(f"🔔 {n}" if n else "🔔"):
            st.markdown("**Notifications**")
            icons = {"confirm": "✅", "remind": "⏰", "admin": "🛡️", "info": "🔔"}
            items = B.notes(user["id"])
            for it in items:
                st.markdown(f"{icons.get(it['kind'], '🔔')} {'**' if not it['is_read'] else ''}{it['text']}{'**' if not it['is_read'] else ''}")
                st.caption(ago(it["created_at"]))
            if not items:
                st.caption("No notifications yet.")
            if n and st.button("Mark all read", key="mark_read"):
                B.mark_all_read(user["id"])
                st.rerun()
    with h3:
        if st.button("Sign out", key="logout"):
            st.session_state.user = None
            st.rerun()
    show_flash()
    names = ["Availability", "Book a room", "My bookings"] + (["Admin"] if admin else [])
    tabs = st.tabs(names)
    with tabs[0]:
        availability_tab()
    with tabs[1]:
        book_tab(user)
    with tabs[2]:
        mine_tab(user)
    if admin:
        with tabs[3]:
            admin_tab(user)


if st.session_state.user is None:
    login_page()
else:
    app_page()
