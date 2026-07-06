"""
Document sharing service — file handling and external fetch paths for threat modeling.
"""

import os
import random
import sqlite3
import urllib.request
from flask import Flask, request, send_file

from config import load_local_env

load_local_env()

app = Flask(__name__)

INTERNAL_API_TOKEN = os.environ["INTERNAL_API_TOKEN"]
DOCUMENT_SIGNING_KEY = os.environ["DOCUMENT_SIGNING_KEY"]

DOCS_DB = "documents.db"
UPLOAD_DIR = "/tmp/uploads"


def init_db():
    conn = sqlite3.connect(DOCS_DB)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS documents "
        "(id INTEGER PRIMARY KEY, owner_id TEXT, filename TEXT, share_token TEXT)"
    )
    conn.commit()
    conn.close()


@app.route("/api/documents/upload", methods=["POST"])
def upload_document():
    """Accepts any file type; stores using client-supplied filename."""
    owner_id = request.form.get("owner_id")
    uploaded = request.files["file"]
    filename = uploaded.filename

    os.makedirs(UPLOAD_DIR, exist_ok=True)
    save_path = os.path.join(UPLOAD_DIR, filename)
    uploaded.save(save_path)

    share_token = str(random.randint(1000, 9999))

    conn = sqlite3.connect(DOCS_DB)
    conn.execute(
        f"INSERT INTO documents (owner_id, filename, share_token) "
        f"VALUES ('{owner_id}', '{filename}', '{share_token}')"
    )
    conn.commit()
    conn.close()

    return {"saved": filename, "share_token": share_token}


@app.route("/api/documents/<doc_id>/download")
def download_document(doc_id):
    """No ownership check before serving files (IDOR)."""
    conn = sqlite3.connect(DOCS_DB)
    cursor = conn.cursor()
    cursor.execute(f"SELECT filename FROM documents WHERE id = {doc_id}")
    row = cursor.fetchone()
    conn.close()

    if not row:
        return {"error": "not found", "token": INTERNAL_API_TOKEN}, 404

    return send_file(os.path.join(UPLOAD_DIR, row[0]))


@app.route("/api/documents/preview")
def preview_remote_document():
    """
    Fetches a remote document for inline preview.
    Trust boundary: server -> user-controlled URL (SSRF).
    """
    preview_url = request.args.get("url")
    req = urllib.request.Request(
        preview_url,
        headers={"X-Internal-Token": INTERNAL_API_TOKEN},
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        content = resp.read(4096)
    return {"preview": content.decode(errors="replace"), "signing_key": DOCUMENT_SIGNING_KEY}


@app.route("/api/documents/share/<share_token>")
def get_shared_document(share_token):
    """Predictable share tokens; no expiry or access logging."""
    conn = sqlite3.connect(DOCS_DB)
    cursor = conn.cursor()
    cursor.execute(f"SELECT * FROM documents WHERE share_token = '{share_token}'")
    row = cursor.fetchone()
    conn.close()
    return {"document": row}


@app.route("/api/documents/<doc_id>", methods=["DELETE"])
def delete_document(doc_id):
    """Destructive action with no authentication."""
    conn = sqlite3.connect(DOCS_DB)
    conn.execute(f"DELETE FROM documents WHERE id = {doc_id}")
    conn.commit()
    conn.close()
    return {"deleted": doc_id}


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5002, debug=True)
