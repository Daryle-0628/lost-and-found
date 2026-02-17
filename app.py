import os
import json
import uuid
import re
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from flask import Flask, render_template, request, redirect, session
from werkzeug.security import generate_password_hash, check_password_hash



# ---------------- CONFIG ----------------
app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "lost_and_found_secret_key")

DATA_FILE = "reports.json"
USERS_FILE = "users.json"

# ---------------- ADMIN ----------------
ADMINS = {
    os.environ.get("ADMIN_USER", "sslgadmin"):
        generate_password_hash(os.environ.get("ADMIN_PASS", "snmmsadminpass0628"))
}

# ---------------- EMAIL ----------------
EMAIL_USER = os.environ.get("EMAIL_USER", "lostandfoundsystemworker@gmail.com")
EMAIL_PASS = os.environ.get("EMAIL_PASS", "mcjxiqihgmiyyjtk")

print("EMAIL_USER:", EMAIL_USER)
print("EMAIL_PASS exists:", bool(EMAIL_PASS))

# ---------------- USERS ----------------
def load_users():
    if os.path.exists(USERS_FILE):
        with open(USERS_FILE, "r") as f:
            return json.load(f)
    return []

def save_users():
    with open(USERS_FILE, "w") as f:
        json.dump(users, f, indent=4)

users = load_users()

# ---------------- REPORTS ----------------
reports = []

def load_reports():
    global reports
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r") as f:
            reports = json.load(f)
        for i, r in enumerate(reports):
            r.setdefault("id", i)
            r.setdefault("item_name", "")
            r.setdefault("description", "")
            r.setdefault("location", "")
            r.setdefault("event_time", "Not provided")
            r.setdefault("report_time", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            r.setdefault("report_type", "Lost")
            r.setdefault("status", "Active")
            r.setdefault("email", "")
            r.setdefault("confirm_token", str(uuid.uuid4()))
            r.setdefault("pair_token", None)
            r.setdefault("match_score", None)

def save_reports():
    with open(DATA_FILE, "w") as f:
        json.dump(reports, f, indent=4)

# ---------------- TEXT / MATCHING ----------------
STOP_WORDS = {"a", "an", "the", "with", "and", "or", "of", "for", "to", "in", "on", "at", "is", "was", "were", "black", "blue", "red", "white"}
SYNONYMS = {
    "phone": ["cellphone", "mobile", "smartphone"],
    "cellphone": ["phone", "mobile", "smartphone"],
    "wallet": ["billfold", "purse"],
    "bag": ["backpack", "pack"],
    "backpack": ["bag", "pack"],
    "tumbler": ["bottle", "flask"],
}
GENERIC_KEYWORDS = {"water", "bottle", "umbrella", "wallet", "phone", "bag", "backpack", "tumbler"}

STOP_LOC_WORDS = {"building", "room", "hall", "floor"}

def clean_text(text):
    text = text.lower()
    text = re.sub(r"[^\w\s]", "", text)
    junk_words = {"the", "a", "an", "with", "and", "of", "at", "in"}
    return [w for w in text.split() if w not in junk_words]

def normalize_text(text):
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", "", text)
    return [w for w in text.split() if w not in STOP_WORDS]

def expand_with_synonyms(words):
    expanded = set(words)
    for w in words:
        if w in SYNONYMS:
            expanded.update(SYNONYMS[w])
    return expanded

def similarity_score(desc1, desc2):
    synonyms = {"phone": ["iphone", "cellphone", "mobile"], "bag": ["backpack", "tote", "pouch"], "tumbler": ["cup", "mug"]}
    words1 = clean_text(desc1)
    words2 = clean_text(desc2)
    matches = 0
    total = max(len(words1), len(words2))
    for w1 in words1:
        for w2 in words2:
            if w1 == w2:
                matches += 1
            else:
                for key, syns in synonyms.items():
                    if w1 == key and w2 in syns:
                        matches += 1
                    elif w2 == key and w1 in syns:
                        matches += 1
    return matches / total if total else 0

def similarity(a, b):
    return SequenceMatcher(None, a, b).ratio()

def score_match(report_a, report_b):
    score = 0
    score += similarity(report_a["item_name"].lower(), report_b["item_name"].lower()) * 50
    desc_a = expand_with_synonyms(normalize_text(report_a["description"]))
    desc_b = expand_with_synonyms(normalize_text(report_b["description"]))
    score += min(len(desc_a.intersection(desc_b))*10, 30)
    score += similarity(report_a["location"].lower(), report_b["location"].lower()) * 10
    try:
        t1 = datetime.fromisoformat(report_a["event_time"])
        t2 = datetime.fromisoformat(report_b["event_time"])
        if abs((t1 - t2).days) <= 7:
            score += 10
    except:
        pass
    return score

def clean_location(loc):
    words = loc.lower().split()
    return " ".join([w for w in words if w not in STOP_LOC_WORDS])

def location_score(loc1, loc2):
    w1 = set(clean_location(loc1).split())
    w2 = set(clean_location(loc2).split())
    if not w1 or not w2:
        return 0
    return len(w1 & w2) / len(w1 | w2)

# ---------------- EMAIL ----------------
def send_email(to_email, subject, body):
    if not EMAIL_USER or not EMAIL_PASS:
        print("Email credentials not set. Skipping email send.")
        return
    msg = MIMEMultipart()
    msg['From'] = EMAIL_USER
    msg['To'] = to_email
    msg['Subject'] = subject
    msg.attach(MIMEText(body, 'plain'))
    try:
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(EMAIL_USER, EMAIL_PASS)
        server.send_message(msg)
        server.quit()
        print(f"Email sent to {to_email}")
    except Exception as e:
        print("Error sending email:", e)

# ---------------- SUGGESTIONS ----------------
def generate_suggestions():
    suggestions = {}
    active_reports = [r for r in reports if r["status"] == "Active" and not r.get("pair_token")]
    for r in active_reports:
        candidates = []
        for other in active_reports:
            if r["id"] == other["id"]:
                continue
            if r["report_type"] == other["report_type"]:
                continue
            score = score_match(r, other) / 100
            if score > 0:
                candidates.append({"id": other["id"], "item_name": other["item_name"], "score": score})
        candidates.sort(key=lambda x: x["score"], reverse=True)
        suggestions[r["id"]] = candidates[:5]
    return suggestions

# ---------------- ROUTES ----------------
@app.route("/")
def home():
    logged_in = 'user_id' in session
    username = session.get('username', '')
    return render_template("index.html", logged_in=logged_in, username=username)

# ---------------- USER REGISTER / LOGIN ----------------
@app.route("/register", methods=["GET","POST"])
def register():
    error = None
    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]
        confirm = request.form.get("confirm_password")
        email = request.form["email"]

        if password != confirm:
            error = "Passwords do not match"
        elif any(u["email"] == email for u in users):
            error = "Email already registered"
        elif any(u["username"] == username for u in users):
            error = "Username already taken"
        else:
            hashed_pw = generate_password_hash(password)
            users.append({"username": username, "password": hashed_pw, "email": email})
            save_users()
            return redirect("/login")

    return render_template("register.html", error=error)

@app.route("/login", methods=["GET","POST"])
def login():
    error = None
    if request.method == "POST":
        username = request.form['username']
        password = request.form['password']

        user = next((u for u in users if u["username"] == username), None)
        if user and check_password_hash(user["password"], password):
            session.clear()
            session["user_email"] = user["email"]
            session["username"] = user["username"]
            session["user_id"] = username
            session["role"] = "user"
            return redirect("/")
        else:
            error = "Invalid username or password"

    return render_template("login.html", error=error)

@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")

# ---------------- ADMIN LOGIN ----------------
@app.route("/admin", methods=["GET","POST"])
def admin_login():
    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]
        if username in ADMINS and check_password_hash(ADMINS[username], password):
            session.clear()
            session["role"] = "admin"
            return redirect("/admin/dashboard")
        else:
            return "Invalid admin credentials"
    return render_template("admin_login.html")

# ---------------- ADMIN DASHBOARD / ACTIONS ----------------
@app.route("/admin/dashboard")
def admin_dashboard():
    if session.get("role") != "admin":
        return redirect("/admin")
    query = request.args.get("q", "").lower()
    status_filter = request.args.get("status", "")
    min_score = request.args.get("min_score", "")

    filtered_reports = reports
    if query:
        filtered_reports = [r for r in filtered_reports if query in r["item_name"].lower()
                            or query in r["email"].lower()
                            or query in r["location"].lower()]
    if status_filter:
        filtered_reports = [r for r in filtered_reports if r["status"] == status_filter]
    if min_score:
        try:
            min_score_val = float(min_score)
            filtered_reports = [r for r in filtered_reports if float(r.get("match_score", 0) or 0) >= min_score_val]
        except:
            pass
    for r in filtered_reports:
        if r.get("event_time") and r["event_time"] != "Not provided":
            try:
                dt = datetime.fromisoformat(r["event_time"])
                r["pretty_event_time"] = dt.strftime("%B %d, %Y at %I:%M %p")
            except:
                r["pretty_event_time"] = r["event_time"]
        else:
            r["pretty_event_time"] = "Not provided"
        try:
            rt = datetime.strptime(r["report_time"], "%Y-%m-%d %H:%M:%S")
            r["pretty_report_time"] = rt.strftime("%B %d, %Y at %I:%M %p")
        except:
            r["pretty_report_time"] = r["report_time"]

    suggestions = generate_suggestions()
    return render_template(
        "admin_dashboard.html",
        reports=filtered_reports,
        query=query,
        status_filter=status_filter,
        min_score=min_score,
        suggestions=suggestions
    )

@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect("/admin")

# ---------------- ADMIN CONFIRM / REOPEN / FORCE ----------------
@app.route("/admin/confirm/<token>")
def admin_confirm(token):
    if session.get("role") != "admin":
        return redirect("/admin")
    matched_reports = [r for r in reports if r.get("confirm_token") == token]
    if matched_reports:
        item_name = matched_reports[0]["item_name"].strip().lower()
        location = matched_reports[0]["location"].strip().lower()
        for r in reports:
            if r["item_name"].strip().lower() == item_name and r["location"].strip().lower() == location:
                r["status"] = "Returned (Admin Confirmed)"
        save_reports()
        return redirect("/admin/dashboard")
    return "Invalid token"

@app.route("/admin/reopen/<token>")
def admin_reopen(token):
    if session.get("role") != "admin":
        return redirect("/admin/dashboard")
    target_report = next((r for r in reports if r.get("confirm_token") == token), None)
    if not target_report or not target_report.get("pair_token"):
        return redirect("/admin/dashboard")
    pair_token = target_report["pair_token"]
    for r in reports:
        if r.get("pair_token") == pair_token:
            r["status"] = "Active"
            r.pop("match_score", None)
            r.pop("pair_token", None)
    save_reports()
    return redirect("/admin/dashboard")

@app.route("/admin/force_match", methods=["POST"])
def admin_force_match():
    if session.get("role") != "admin":
        return redirect("/admin")
    id1 = int(request.form["id1"])
    id2 = int(request.form["id2"])
    if id1 >= len(reports) or id2 >= len(reports):
        return redirect("/admin/dashboard")
    r1, r2 = reports[id1], reports[id2]
    if r1["report_type"] == r2["report_type"]:
        return "Cannot match two Lost or two Found reports."
    pair_token = str(uuid.uuid4())
    r1["pair_token"] = pair_token
    r2["pair_token"] = pair_token
    r1["status"] = r2["status"] = "Email Notified"
    r1["match_score"] = r2["match_score"] = "Manual"

    # ---- Send emails to both users ----
    subject = f"Lost & Found Match – {r1['item_name']}"
    body_template = """
Good news! A potential matching item has been found.

Item: {item_name}
Location: {location}

Finder Email: {finder_email}

Please coordinate within school premises or approach the SSLG office for assistance.

To confirm that the item has been returned, click here:
{confirm_url}

— Lost & Found System
"""
    # Determine who is finder / loser
    if r1["report_type"] == "Found":
        finder_email, loser_email = r1["email"], r2["email"]
    else:
        finder_email, loser_email = r2["email"], r1["email"]

    # Prepare confirm URL (you can pick either report’s token)
    confirm_url = f"http://localhost:5000/confirm/{r1['confirm_token']}"

    # Send email to the “loser”
    body = body_template.format(item_name=r1["item_name"], location=r1["location"], finder_email=finder_email, confirm_url=confirm_url)
    send_email(loser_email, subject, body)

    save_reports()
    return redirect("/admin/dashboard")

@app.route("/update_status/<int:index>")
def update_status(index):
    if session.get("role") != "admin":
        return redirect("/admin")
    if 0 <= index < len(reports):
        r = reports[index]
        r["status"] = "Returned (Admin Confirmed)"
        pair_token = r.get("pair_token")
        if pair_token:
            for p in reports:
                if p.get("pair_token") == pair_token and p != r:
                    p["status"] = "Returned (Admin Confirmed)"
        save_reports()
    return redirect("/admin/dashboard")

# ---------------- USER DASHBOARD / REPORTS ----------------
@app.route("/dashboard")
def dashboard():
    if "user_email" not in session:
        return redirect("/login")
    user_email = session["user_email"]
    user_reports = [r for r in reports if r["email"] == user_email]
    return render_template("dashboard.html", reports=user_reports)

@app.route("/report", methods=["GET","POST"])
def report():
    if "user_email" not in session:
        return redirect("/login")
    if request.method == "POST":
        item_name = request.form["item_name"].strip()
        description = request.form["description"].strip()
        location = request.form["location"].strip()
        event_time = request.form.get("event_time")
        report_type = request.form["report_type"]
        user_email = session.get("user_email")
        if not user_email:
            return "User not logged in or email not found", 400
        report_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        confirm_token = str(uuid.uuid4())
        new_report = {
            "id": len(reports),
            "item_name": item_name,
            "description": description,
            "location": location,
            "event_time": event_time if event_time else "Not provided",
            "report_time": report_time,
            "report_type": report_type,
            "status": "Active",
            "email": user_email,
            "confirm_token": confirm_token,
            "match_score": None,
            "pair_token": None
        }
        reports.append(new_report)
        save_reports()
        # ---- Smart Match ----
        for r in reports:
            if r["email"] == user_email: continue
            if r["status"] != "Active": continue
            if r["report_type"] == report_type: continue
            if r.get("status") == "Email Notified": continue
            name_s = similarity_score(item_name, r.get("item_name",""))
            desc_s = similarity_score(description, r.get("description",""))
            loc_s = location_score(location, r.get("location",""))
            overall_score = (name_s * 0.4) + (desc_s * 0.4) + (loc_s * 0.2)
            if overall_score >= 0.7:
                match_percentage = round(overall_score*100,2)
                r["match_score"] = match_percentage
                new_report["match_score"] = match_percentage
                r["status"] = new_report["status"] = "Email Notified"
                pair_token = str(uuid.uuid4())
                r["pair_token"] = pair_token
                new_report["pair_token"] = pair_token
                save_reports()
                if report_type == "Found":
                    finder_email, loser_email = user_email, r["email"]
                else:
                    finder_email, loser_email = r["email"], user_email
                confirm_url = f"http://localhost:5000/confirm/{r['confirm_token']}"
                subject = f"Lost & Found Match – {item_name}"
                body = f"""
Good news! A potential matching item has been found.

Item: {item_name}
Location: {location}
Match Confidence: {match_percentage}%

Finder Email: {finder_email}

Please coordinate within school premises or approach the SSLG office for assistance.

To confirm that the item has been returned, click here:
{confirm_url}

— Lost & Found System
"""
                send_email(loser_email, subject, body)
        return redirect("/reports")
    return render_template("report.html")

@app.route("/confirm/<token>")
def confirm_return_email(token):
    confirmed = False
    target_report = next((r for r in reports if r.get("confirm_token") == token), None)
    if target_report and target_report["status"] in ["Active", "Email Notified"]:
        target_report["status"] = "Returned (User Confirmed)"
        confirmed = True
        pair_token = target_report.get("pair_token")
        if pair_token:
            for r in reports:
                if r.get("pair_token") == pair_token and r != target_report:
                    if r["status"] not in ["Returned (User Confirmed)", "Returned (Admin Confirmed)"]:
                        r["status"] = "Returned (User Confirmed)"
        save_reports()
    return "Thank you! Both lost and found items have been marked as returned." if confirmed else "Invalid or expired confirmation link."

@app.route("/reports")
def show_reports():
    one_month_ago = datetime.now() - timedelta(days=30)
    filtered_reports = [r for r in reports if datetime.strptime(r["report_time"], "%Y-%m-%d %H:%M:%S") >= one_month_ago]
    for r in filtered_reports:
        if r.get("event_time") and r["event_time"] != "Not provided":
            try:
                dt = datetime.fromisoformat(r["event_time"])
                r["pretty_event_time"] = dt.strftime("%B %d, %Y at %I:%M %p")
            except:
                r["pretty_event_time"] = r["event_time"]
        else:
            r["pretty_event_time"] = "Not provided"
        try:
            rt = datetime.strptime(r["report_time"], "%Y-%m-%d %H:%M:%S")
            r["pretty_report_time"] = rt.strftime("%B %d, %Y at %I:%M %p")
        except:
            r["pretty_report_time"] = r["report_time"]
    return render_template("reports.html", reports=filtered_reports)

# ---------------- RUN ----------------
if __name__ == "__main__":
    load_reports()
    app.run(host="0.0.0.0", port=5000, debug=False)
