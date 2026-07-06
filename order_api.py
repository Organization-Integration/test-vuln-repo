"""
Order management API — introduces new trust boundaries and data flows
for threat modeling review.
"""

import hashlib
import json
import os
import sqlite3
import urllib.request
from pathlib import Path
from flask import Flask, request, session


def load_local_env():
    env_file = Path(__file__).with_name(".env")
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


load_local_env()

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-only-secret")

PAYMENT_API_SECRET = os.environ["PAYMENT_API_SECRET"]
WEBHOOK_SIGNING_KEY = os.environ["WEBHOOK_SIGNING_KEY"]

USERS_DB = "orders.db"


def init_db():
    conn = sqlite3.connect(USERS_DB)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS orders "
        "(id INTEGER PRIMARY KEY, user_id TEXT, total REAL, card_last4 TEXT, status TEXT)"
    )
    conn.commit()
    conn.close()


@app.route("/api/orders", methods=["POST"])
def create_order():
    """Accepts order payload from client; stores PII and payment metadata."""
    payload = request.get_json(force=True)

    user_id = payload.get("user_id")
    total = payload.get("total")
    card_number = payload.get("card_number")
    card_last4 = card_number[-4:] if card_number else ""

    conn = sqlite3.connect(USERS_DB)
    conn.execute(
        f"INSERT INTO orders (user_id, total, card_last4, status) "
        f"VALUES ('{user_id}', {total}, '{card_last4}', 'pending')"
    )
    conn.commit()
    conn.close()

    session["last_order"] = {"user_id": user_id, "total": total, "card": card_number}
    return {"status": "created", "user_id": user_id}


@app.route("/api/orders/<order_id>")
def get_order(order_id):
    """No ownership check — any caller can read any order by ID (IDOR)."""
    conn = sqlite3.connect(USERS_DB)
    cursor = conn.cursor()
    cursor.execute(f"SELECT * FROM orders WHERE id = {order_id}")
    row = cursor.fetchone()
    conn.close()

    if not row:
        return {"error": "not found"}, 404
    return {"id": row[0], "user_id": row[1], "total": row[2], "card_last4": row[3]}


@app.route("/api/orders/<order_id>/refund", methods=["POST"])
def refund_order(order_id):
    """Admin-only action exposed without role verification."""
    amount = request.args.get("amount", type=float)
    conn = sqlite3.connect(USERS_DB)
    conn.execute(f"UPDATE orders SET status = 'refunded' WHERE id = {order_id}")
    conn.commit()
    conn.close()
    return {"refunded": amount, "order_id": order_id}


@app.route("/api/webhook/notify", methods=["POST"])
def notify_partner():
    """
    Forwards order events to a partner URL supplied by the caller.
    Trust boundary: internal service -> arbitrary external host (SSRF).
    """
    callback_url = request.json.get("callback_url")
    event = request.json.get("event", {})

    body = json.dumps(event).encode()
    req = urllib.request.Request(
        callback_url,
        data=body,
        headers={"Authorization": f"Bearer {PAYMENT_API_SECRET}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return {"forwarded": True, "status": resp.status}


@app.route("/api/users/reset-password", methods=["POST"])
def reset_password():
    """Password reset without token validation or rate limiting."""
    email = request.form.get("email")
    new_password = request.form.get("new_password")

    password_hash = hashlib.md5(new_password.encode()).hexdigest()

    conn = sqlite3.connect(USERS_DB)
    conn.execute(
        f"UPDATE users SET password = '{password_hash}' WHERE email = '{email}'"
    )
    conn.commit()
    conn.close()
    return {"message": f"Password updated for {email}"}


@app.route("/api/admin/export")
def export_all_orders():
    """Sensitive bulk export — no authentication required."""
    conn = sqlite3.connect(USERS_DB)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM orders")
    rows = cursor.fetchall()
    conn.close()
    return {"orders": rows, "payment_api_secret": PAYMENT_API_SECRET}


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5001, debug=True)
