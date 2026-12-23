# MailForge — minimal Flask + SQLite email marketing tool.
# Everything lives here: config, constants, schema, db, tokens, mailer, queue, validation, routes.

import os
import re
import csv
import io
import json
import smtplib
import sqlite3
import threading
import time
import socket
import webview
os.environ.setdefault("QT_API", "pyside6")
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from flask import Flask, request, jsonify, render_template, redirect, g, Response
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

app = Flask(__name__)

# ---------- 1. Config ----------
PORT = int(os.environ.get("PORT", "5000"))
DB_PATH = os.environ.get("MAILFORGE_DB", "mailforge.db")
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
MAIL_FROM = os.environ.get("MAIL_FROM", "noreply@mailforge.local")

app.config["SECRET_KEY"] = SECRET_KEY
_serializer = URLSafeTimedSerializer(SECRET_KEY)

# ---------- 2. Constants ----------
BLOCK_TYPES = ["header", "text", "image", "button", "footer", "divider"]
FLOW_NODE_TYPES = ["trigger", "condition", "action"]
FLOW_TRIGGERS = ["subscriber_joined", "campaign_opened", "link_clicked"]
FLOW_ACTIONS = ["send_email", "add_to_list", "wait"]
EVENT_TYPES = ["open", "click", "bounce", "unsubscribe"]
SUBSCRIBER_STATUS = ["active", "unsubscribed"]
CAMPAIGN_STATUS = ["draft", "sending", "sent"]

# ---------- 3. Schema ----------
SCHEMA = """
CREATE TABLE IF NOT EXISTS subscribers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL,
    name TEXT DEFAULT '',
    status TEXT DEFAULT 'active',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS lists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS list_subscribers (
    list_id INTEGER REFERENCES lists(id),
    subscriber_id INTEGER REFERENCES subscribers(id),
    PRIMARY KEY (list_id, subscriber_id)
);
CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    subject TEXT NOT NULL,
    blocks TEXT DEFAULT '[]',
    list_id INTEGER REFERENCES lists(id),
    status TEXT DEFAULT 'draft',
    sent_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS flows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    nodes TEXT DEFAULT '[]',
    edges TEXT DEFAULT '[]',
    status TEXT DEFAULT 'draft',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id INTEGER REFERENCES campaigns(id),
    subscriber_id INTEGER REFERENCES subscribers(id),
    type TEXT NOT NULL,
    token TEXT UNIQUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS send_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id INTEGER REFERENCES campaigns(id),
    subscriber_id INTEGER REFERENCES subscribers(id),
    status TEXT DEFAULT 'pending',
    attempts INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

def get_db():
    if "db" not in g:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        g.db = conn
    return g.db

@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()

def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    conn.commit()
    # seed if empty
    cur = conn.execute("SELECT COUNT(*) AS c FROM subscribers")
    if cur.fetchone()[0] == 0:
        seed(conn)
    conn.close()

def seed(conn):
    if conn.execute("SELECT COUNT(*) AS c FROM subscribers").fetchone()[0] > 0:
        return
    conn.execute("INSERT OR IGNORE INTO subscribers (email, name, status) VALUES (?,?,?)",
                 ("alice@example.com", "Alice", "active"))
    conn.execute("INSERT OR IGNORE INTO subscribers (email, name, status) VALUES (?,?,?)",
                 ("bob@example.com", "Bob", "active"))
    conn.execute("INSERT OR IGNORE INTO lists (name) VALUES (?)", ("Newsletter",))
    conn.execute("INSERT OR IGNORE INTO list_subscribers (list_id, subscriber_id) VALUES (1,1)")
    conn.execute("INSERT OR IGNORE INTO list_subscribers (list_id, subscriber_id) VALUES (1,2)")
    conn.execute("""INSERT INTO campaigns (name, subject, blocks, list_id, status)
                    VALUES (?,?,?,?,?)""",
                 ("Welcome", "Hello from MailForge",
                  json.dumps([{"type":"header","text":"Welcome"},{"type":"text","text":"Thanks for joining."}]),
                  1, "draft"))
    conn.execute("""INSERT INTO flows (name, nodes, edges, status) VALUES (?,?,?,?)""",
                 ("Welcome flow",
                  json.dumps([{"id":"t1","type":"trigger","label":"subscriber_joined"},
                              {"id":"a1","type":"action","label":"send_email"}]),
                  json.dumps([{"from":"t1","to":"a1"}]), "draft"))
    defaults = {
        "smtp_host": "", "smtp_port": "587", "smtp_user": "",
        "smtp_pass": "", "mail_from": "noreply@mailforge.local",
        "secret_key": "dev-secret-change-me",
    }
    for k, v in defaults.items():
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?,?)", (k, v))
    conn.commit()

# ---------- 4. Token helpers ----------
def make_token(payload):
    return _serializer.dumps(payload)

def verify_token(token, max_age=60*60*24*30):
    try:
        return _serializer.loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None

def get_smtp_settings():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    rows = db.execute("SELECT key, value FROM settings").fetchall()
    db.close()
    d = {r["key"]: r["value"] for r in rows}
    return {
        "host": d.get("smtp_host", "") or SMTP_HOST,
        "port": int(d.get("smtp_port", "587") or SMTP_PORT),
        "user": d.get("smtp_user", "") or SMTP_USER,
        "password": d.get("smtp_pass", "") or SMTP_PASS,
        "mail_from": d.get("mail_from", "") or MAIL_FROM,
    }

# ---------- 5. Mailer + queue ----------
def send_email(to, subject, html):
    cfg = get_smtp_settings()
    host = cfg["host"]
    if not host:
        print(f"[mail] (no SMTP) to={to} subject={subject}")
        return True
    try:
        msg = MIMEMultipart("alternative")
        msg["From"] = cfg["mail_from"]
        msg["To"] = to
        msg["Subject"] = subject
        msg.attach(MIMEText(html, "html"))
        with smtplib.SMTP(host, cfg["port"], timeout=20) as s:
            s.starttls()
            if cfg["user"]:
                s.login(cfg["user"], cfg["password"])
            s.sendmail(cfg["mail_from"], [to], msg.as_string())
        return True
    except Exception as e:
        print(f"[mail] error: {e}")
        return False

_queue_stop = threading.Event()

def process_queue():
    while not _queue_stop.is_set():
        try:
            db = sqlite3.connect(DB_PATH)
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT sq.id, sq.campaign_id, sq.subscriber_id, c.subject, c.blocks, s.email "
                "FROM send_queue sq JOIN campaigns c ON c.id=sq.campaign_id "
                "JOIN subscribers s ON s.id=sq.subscriber_id "
                "WHERE sq.status='pending' LIMIT 20").fetchall()
            for r in rows:
                cur = db.execute("UPDATE send_queue SET status='sending', attempts=attempts+1 WHERE id=? AND status='pending'",
                                 (r["id"],))
                db.commit()
                if cur.rowcount == 0:
                    continue  # claimed by another worker
                # render html with tracking tokens
                token = make_token({"c": r["campaign_id"], "s": r["subscriber_id"], "t": "open"})
                click_token = make_token({"c": r["campaign_id"], "s": r["subscriber_id"], "t": "click",
                                         "url": "https://example.com"})
                html = render_campaign_html(r["blocks"], r["campaign_id"], r["subscriber_id"],
                                            token, click_token)
                ok = send_email(r["email"], r["subject"], html)
                if ok:
                    db.execute("UPDATE send_queue SET status='sent' WHERE id=?", (r["id"],))
                else:
                    db.execute("UPDATE send_queue SET status='failed' WHERE id=?", (r["id"],))
                db.commit()
            db.close()
        except Exception as e:
            print(f"[queue] error: {e}")
        time.sleep(2)

def render_campaign_html(blocks_json, campaign_id, subscriber_id, open_token, click_token):
    try:
        blocks = json.loads(blocks_json or "[]")
    except Exception:
        blocks = []
    parts = []
    for b in blocks:
        t = b.get("type")
        if t == "header":
            parts.append(f"<h1>{esc(b.get('text',''))}</h1>")
        elif t == "text":
            parts.append(f"<p>{esc(b.get('text',''))}</p>")
        elif t == "image":
            parts.append(f"<img src='{esc(b.get('src',''))}' alt='' style='max-width:100%'/>")
        elif t == "button":
            url = b.get("url", "#")
            ct = make_token({"c": campaign_id, "s": subscriber_id, "t": "click", "url": url})
            parts.append(f"<a href='/track/click/{ct}' style='display:inline-block;padding:8px 16px;background:#2f81f7;color:#fff;border-radius:6px;text-decoration:none'>{esc(b.get('text','Click'))}</a>")
        elif t == "footer":
            parts.append(f"<hr/><p style='color:#8b949e;font-size:12px'>{esc(b.get('text',''))}</p>")
        elif t == "divider":
            parts.append("<hr/>")
    body = "\n".join(parts)
    pixel = f"<img src='/track/open/{open_token}' width='1' height='1' alt='' style='display:none'/>"
    return f"<!doctype html><html><body style='font-family:sans-serif;max-width:600px;margin:auto'>{body}{pixel}</body></html>"

def esc(s):
    return (str(s).replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")
            .replace('"',"&quot;"))

# ---------- 6. Validation helpers ----------
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

def valid_email(e):
    return bool(EMAIL_RE.match(e or ""))

def validate_blocks(blocks):
    if not isinstance(blocks, list):
        return None, "blocks must be array"
    out = []
    for b in blocks:
        if not isinstance(b, dict):
            return None, "block must be object"
        bt = b.get("type")
        if bt not in BLOCK_TYPES:
            return None, f"invalid block type: {bt}"
        out.append(b)
    return out, None

def clamp_progress(v):
    try:
        v = int(v)
    except (ValueError, TypeError):
        return 0
    return max(0, min(100, v))

def parse_json_body():
    try:
        data = request.get_json(force=True, silent=True)
    except Exception:
        data = None
    if data is None:
        return None
    return data

# ---------- 7. View routes ----------
@app.route("/")
def view_index():
    return render_template("index.html")

@app.route("/builder")
def view_builder():
    return render_template("builder.html")

@app.route("/flow")
def view_flow():
    return render_template("flow.html")

@app.route("/analytics")
def view_analytics():
    return render_template("analytics.html")

@app.route("/subscribers")
def view_subscribers():
    return render_template("subscribers.html")

@app.route("/settings")
def view_settings():
    return render_template("settings.html")

# ---------- 8. Subscribers + lists API ----------
@app.route("/api/subscribers", methods=["GET"])
def list_subscribers():
    db = get_db()
    rows = db.execute("SELECT * FROM subscribers ORDER BY id DESC").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/subscribers", methods=["POST"])
def create_subscriber():
    data = parse_json_body()
    if not data:
        return jsonify({"error": "invalid json"}), 400
    email = (data.get("email") or "").strip().lower()
    name = (data.get("name") or "").strip()
    if not valid_email(email):
        return jsonify({"error": "invalid email"}), 400
    db = get_db()
    try:
        cur = db.execute("INSERT INTO subscribers (email, name) VALUES (?,?)", (email, name))
        db.commit()
    except Exception as e:
        if "UNIQUE" in str(e):
            return jsonify({"error": "duplicate email"}), 409
        return jsonify({"error": str(e)}), 400
    row = db.execute("SELECT * FROM subscribers WHERE id=?", (cur.lastrowid,)).fetchone()
    return jsonify(dict(row)), 201

@app.route("/api/subscribers/<int:sid>", methods=["PATCH"])
def update_subscriber(sid):
    data = parse_json_body()
    if not data:
        return jsonify({"error": "invalid json"}), 400
    db = get_db()
    row = db.execute("SELECT * FROM subscribers WHERE id=?", (sid,)).fetchone()
    if not row:
        return jsonify({"error": "not found"}), 404
    email = data.get("email", row["email"])
    name = data.get("name", row["name"])
    status = data.get("status", row["status"])
    if email != row["email"]:
        if not valid_email(email):
            return jsonify({"error": "invalid email"}), 400
    if status not in SUBSCRIBER_STATUS:
        return jsonify({"error": "invalid status"}), 400
    try:
        db.execute("UPDATE subscribers SET email=?, name=?, status=? WHERE id=?",
                   (email.strip().lower(), name, status, sid))
        db.commit()
    except Exception as e:
        if "UNIQUE" in str(e):
            return jsonify({"error": "duplicate email"}), 409
        return jsonify({"error": str(e)}), 400
    row = db.execute("SELECT * FROM subscribers WHERE id=?", (sid,)).fetchone()
    return jsonify(dict(row))

@app.route("/api/subscribers/<int:sid>", methods=["DELETE"])
def delete_subscriber(sid):
    db = get_db()
    cur = db.execute("DELETE FROM subscribers WHERE id=?", (sid,))
    db.commit()
    if cur.rowcount == 0:
        return jsonify({"error": "not found"}), 404
    return "", 204

@app.route("/api/subscribers/import", methods=["POST"])
def import_subscribers():
    # accept CSV text in body or file
    text = None
    if request.files.get("file"):
        text = request.files["file"].read().decode("utf-8", errors="replace")
    else:
        text = request.get_data(as_text=True)
    if not text:
        return jsonify({"error": "no csv"}), 400
    reader = csv.reader(io.StringIO(text))
    inserted = 0
    skipped = 0
    db = get_db()
    for row in reader:
        if not row:
            continue
        # skip header
        if row and row[0].strip().lower() in ("email", "e-mail"):
            continue
        email = row[0].strip().lower() if len(row) > 0 else ""
        name = row[1].strip() if len(row) > 1 else ""
        if not valid_email(email):
            skipped += 1
            continue
        try:
            db.execute("INSERT INTO subscribers (email, name) VALUES (?,?)", (email, name))
            inserted += 1
        except Exception:
            skipped += 1
    db.commit()
    return jsonify({"inserted": inserted, "skipped": skipped})

@app.route("/api/lists", methods=["GET"])
def list_lists():
    db = get_db()
    rows = db.execute("SELECT * FROM lists ORDER BY id DESC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        cnt = db.execute("SELECT COUNT(*) AS c FROM list_subscribers WHERE list_id=?", (r["id"],)).fetchone()["c"]
        d["subscriber_count"] = cnt
        out.append(d)
    return jsonify(out)

@app.route("/api/lists", methods=["POST"])
def create_list():
    data = parse_json_body()
    if not data or not (data.get("name") or "").strip():
        return jsonify({"error": "name required"}), 400
    db = get_db()
    cur = db.execute("INSERT INTO lists (name) VALUES (?)", (data["name"].strip(),))
    db.commit()
    row = db.execute("SELECT * FROM lists WHERE id=?", (cur.lastrowid,)).fetchone()
    return jsonify(dict(row)), 201

@app.route("/api/lists/<int:lid>/subscribers", methods=["POST"])
def add_to_list(lid):
    data = parse_json_body()
    if not data or "subscriber_id" not in data:
        return jsonify({"error": "subscriber_id required"}), 400
    db = get_db()
    try:
        db.execute("INSERT OR IGNORE INTO list_subscribers (list_id, subscriber_id) VALUES (?,?)",
                   (lid, data["subscriber_id"]))
        db.commit()
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True}), 201

# ---------- 9. Campaigns API ----------
@app.route("/api/campaigns", methods=["GET"])
def list_campaigns():
    db = get_db()
    rows = db.execute("SELECT * FROM campaigns ORDER BY id DESC").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/campaigns", methods=["POST"])
def create_campaign():
    data = parse_json_body()
    if not data:
        return jsonify({"error": "invalid json"}), 400
    name = (data.get("name") or "").strip()
    subject = (data.get("subject") or "").strip()
    if not name or not subject:
        return jsonify({"error": "name and subject required"}), 400
    blocks, err = validate_blocks(data.get("blocks", []))
    if err:
        return jsonify({"error": err}), 400
    list_id = data.get("list_id")
    db = get_db()
    cur = db.execute("INSERT INTO campaigns (name, subject, blocks, list_id) VALUES (?,?,?,?)",
                     (name, subject, json.dumps(blocks), list_id))
    db.commit()
    row = db.execute("SELECT * FROM campaigns WHERE id=?", (cur.lastrowid,)).fetchone()
    return jsonify(dict(row)), 201

@app.route("/api/campaigns/<int:cid>", methods=["PATCH"])
def update_campaign(cid):
    data = parse_json_body()
    if not data:
        return jsonify({"error": "invalid json"}), 400
    db = get_db()
    row = db.execute("SELECT * FROM campaigns WHERE id=?", (cid,)).fetchone()
    if not row:
        return jsonify({"error": "not found"}), 404
    name = data.get("name", row["name"])
    subject = data.get("subject", row["subject"])
    list_id = data.get("list_id", row["list_id"])
    status = data.get("status", row["status"])
    if status not in CAMPAIGN_STATUS:
        return jsonify({"error": "invalid status"}), 400
    blocks = row["blocks"]
    if "blocks" in data:
        b, err = validate_blocks(data["blocks"])
        if err:
            return jsonify({"error": err}), 400
        blocks = json.dumps(b)
    db.execute("UPDATE campaigns SET name=?, subject=?, blocks=?, list_id=?, status=? WHERE id=?",
               (name, subject, blocks, list_id, status, cid))
    db.commit()
    row = db.execute("SELECT * FROM campaigns WHERE id=?", (cid,)).fetchone()
    return jsonify(dict(row))

@app.route("/api/campaigns/<int:cid>/send", methods=["POST"])
def send_campaign(cid):
    db = get_db()
    row = db.execute("SELECT * FROM campaigns WHERE id=?", (cid,)).fetchone()
    if not row:
        return jsonify({"error": "not found"}), 404
    list_id = row["list_id"]
    if list_id:
        subs = db.execute(
            "SELECT s.id FROM subscribers s JOIN list_subscribers ls ON ls.subscriber_id=s.id "
            "WHERE ls.list_id=? AND s.status='active'", (list_id,)).fetchall()
    else:
        subs = db.execute("SELECT id FROM subscribers WHERE status='active'").fetchall()
    if not subs:
        return jsonify({"error": "no recipients"}), 400
    for s in subs:
        db.execute("INSERT INTO send_queue (campaign_id, subscriber_id) VALUES (?,?)",
                   (cid, s["id"]))
    db.execute("UPDATE campaigns SET status='sending' WHERE id=?", (cid,))
    db.commit()
    return jsonify({"queued": len(subs)}), 202

# ---------- 10. Flows API ----------
@app.route("/api/flows", methods=["GET"])
def list_flows():
    db = get_db()
    rows = db.execute("SELECT * FROM flows ORDER BY id DESC").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/flows", methods=["POST"])
def create_flow():
    data = parse_json_body()
    if not data:
        return jsonify({"error": "invalid json"}), 400
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "name required"}), 400
    nodes = data.get("nodes", [])
    edges = data.get("edges", [])
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return jsonify({"error": "nodes/edges must be arrays"}), 400
    db = get_db()
    cur = db.execute("INSERT INTO flows (name, nodes, edges) VALUES (?,?,?)",
                     (name, json.dumps(nodes), json.dumps(edges)))
    db.commit()
    row = db.execute("SELECT * FROM flows WHERE id=?", (cur.lastrowid,)).fetchone()
    return jsonify(dict(row)), 201

@app.route("/api/flows/<int:fid>", methods=["PATCH"])
def update_flow(fid):
    data = parse_json_body()
    if not data:
        return jsonify({"error": "invalid json"}), 400
    db = get_db()
    row = db.execute("SELECT * FROM flows WHERE id=?", (fid,)).fetchone()
    if not row:
        return jsonify({"error": "not found"}), 404
    name = data.get("name", row["name"])
    status = data.get("status", row["status"])
    nodes = row["nodes"]
    edges = row["edges"]
    if "nodes" in data:
        if not isinstance(data["nodes"], list):
            return jsonify({"error": "nodes must be array"}), 400
        nodes = json.dumps(data["nodes"])
    if "edges" in data:
        if not isinstance(data["edges"], list):
            return jsonify({"error": "edges must be array"}), 400
        edges = json.dumps(data["edges"])
    db.execute("UPDATE flows SET name=?, nodes=?, edges=?, status=? WHERE id=?",
               (name, nodes, edges, status, fid))
    db.commit()
    row = db.execute("SELECT * FROM flows WHERE id=?", (fid,)).fetchone()
    return jsonify(dict(row))

# ---------- 11. Analytics API ----------
@app.route("/api/analytics/overview", methods=["GET"])
def analytics_overview():
    db = get_db()
    total_subs = db.execute("SELECT COUNT(*) AS c FROM subscribers").fetchone()["c"]
    active_subs = db.execute("SELECT COUNT(*) AS c FROM subscribers WHERE status='active'").fetchone()["c"]
    campaigns = db.execute("SELECT COUNT(*) AS c FROM campaigns").fetchone()["c"]
    sent = db.execute("SELECT COUNT(*) AS c FROM campaigns WHERE status='sent'").fetchone()["c"]
    opens = db.execute("SELECT COUNT(*) AS c FROM events WHERE type='open'").fetchone()["c"]
    clicks = db.execute("SELECT COUNT(*) AS c FROM events WHERE type='click'").fetchone()["c"]
    return jsonify({
        "subscribers": total_subs,
        "active_subscribers": active_subs,
        "campaigns": campaigns,
        "sent_campaigns": sent,
        "opens": opens,
        "clicks": clicks,
    })

@app.route("/api/analytics/campaigns/<int:cid>", methods=["GET"])
def analytics_campaign(cid):
    db = get_db()
    row = db.execute("SELECT * FROM campaigns WHERE id=?", (cid,)).fetchone()
    if not row:
        return jsonify({"error": "not found"}), 404
    queued = db.execute("SELECT COUNT(*) AS c FROM send_queue WHERE campaign_id=?", (cid,)).fetchone()["c"]
    sent = db.execute("SELECT COUNT(*) AS c FROM send_queue WHERE campaign_id=? AND status='sent'", (cid,)).fetchone()["c"]
    opens = db.execute("SELECT COUNT(*) AS c FROM events WHERE campaign_id=? AND type='open'", (cid,)).fetchone()["c"]
    clicks = db.execute("SELECT COUNT(*) AS c FROM events WHERE campaign_id=? AND type='click'", (cid,)).fetchone()["c"]
    return jsonify({
        "campaign": dict(row),
        "queued": queued,
        "sent": sent,
        "opens": opens,
        "clicks": clicks,
        "open_rate": (opens / sent * 100) if sent else 0,
        "click_rate": (clicks / sent * 100) if sent else 0,
    })

# ---------- 11b. Settings API ----------
@app.route("/api/settings/smtp", methods=["GET"])
def get_smtp_api():
    cfg = get_smtp_settings()
    # don't leak password? return masked? Spec wants editable; return as-is (local app)
    db = get_db()
    rows = db.execute("SELECT key, value FROM settings WHERE key LIKE 'smtp_%' OR key='mail_from'").fetchall()
    d = {r["key"]: r["value"] for r in rows}
    return jsonify(d)

@app.route("/api/settings/smtp", methods=["POST"])
def save_smtp_api():
    data = parse_json_body()
    if not data:
        return jsonify({"error": "invalid json"}), 400
    mapping = {
        "host": "smtp_host", "port": "smtp_port", "user": "smtp_user",
        "pass": "smtp_pass", "password": "smtp_pass", "from": "mail_from",
        "mail_from": "mail_from",
    }
    db = get_db()
    for k, v in data.items():
        key = mapping.get(k, k)
        db.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, str(v)))
    db.commit()
    return jsonify({"ok": True})

# ---------- 12. Tracking routes ----------
@app.route("/track/open/<token>")
def track_open(token):
    payload = verify_token(token)
    if not payload or payload.get("t") != "open":
        return "bad token", 400
    db = get_db()
    # log if not already (unique token)
    exists = db.execute("SELECT id FROM events WHERE token=?", (token,)).fetchone()
    if not exists:
        db.execute("INSERT OR IGNORE INTO events (campaign_id, subscriber_id, type, token) VALUES (?,?,?,?)",
                   (payload.get("c"), payload.get("s"), "open", token))
        db.commit()
    gif = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00"
           b"!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")
    return Response(gif, mimetype="image/gif")

@app.route("/track/click/<token>")
def track_click(token):
    payload = verify_token(token)
    if not payload or payload.get("t") != "click":
        return "bad token", 400
    db = get_db()
    exists = db.execute("SELECT id FROM events WHERE token=?", (token,)).fetchone()
    if not exists:
        db.execute("INSERT OR IGNORE INTO events (campaign_id, subscriber_id, type, token) VALUES (?,?,?,?)",
                   (payload.get("c"), payload.get("s"), "click", token))
        db.commit()
    url = payload.get("url", "/")
    if not (isinstance(url, str) and url.startswith(("http://", "https://", "/"))):
        url = "/"
    return redirect(url, code=302)

# ---------- 13. Run block ----------
def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def main():
    init_db()
    port = find_free_port()
    t = threading.Thread(target=process_queue, daemon=True)
    t.start()
    import threading as _th
    def run_flask():
        app.run(host="127.0.0.1", port=port, use_reloader=False)
    flask_thread = _th.Thread(target=run_flask, daemon=True)
    flask_thread.start()
    import time
    time.sleep(0.5)
    if os.environ.get("MAILFORGE_NO_WINDOW"):
        print(f"MailForge running at http://127.0.0.1:{port}")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return
    url = f"http://127.0.0.1:{port}"
    window = webview.create_window("MailForge", url, width=1280, height=800,
                                    min_size=(1024, 700))

    def _pick_gui():
        gui = os.environ.get("PYWEBVIEW_GUI")
        if gui:
            return gui
        # try GTK first
        try:
            import gi
            gi.require_version("WebKit2", "4.1")
            return "gtk"
        except Exception:
            pass
        try:
            import gi
            gi.require_version("WebKit2", "4.0")
            return "gtk"
        except Exception:
            pass
        return "qt"

    gui = _pick_gui()
    os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
    try:
        webview.start(gui=gui)
    except Exception:
        # fallback
        other = "qt" if gui == "gtk" else "gtk"
        webview.start(gui=other)
    # graceful shutdown
    _queue_stop.set()

if __name__ == "__main__":
    main()
