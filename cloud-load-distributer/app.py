"""Intelligent Cloud Load Distributer - admin dashboard + proxy endpoint.

Run:            python app.py
Reset password: python app.py --reset-admin            (sets admin / admin123)
                python app.py --reset-admin NewPass123  (sets admin / NewPass123)
"""
import csv
import io
import os
import re
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import wraps

from flask import (Flask, Response, jsonify, redirect, render_template,
                   request, session, url_for)

import balancer
import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_secret_key():
    """Secret key from LB_SECRET_KEY, else a random key saved in .secret_key."""
    env = os.environ.get("LB_SECRET_KEY")
    if env:
        return env
    path = os.path.join(BASE_DIR, ".secret_key")
    try:
        with open(path) as f:
            key = f.read().strip()
            if key:
                return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        with open(path, "w") as f:
            f.write(key)
    except OSError:
        pass  # read-only folder: key lasts until restart, which is fine
    return key


app = Flask(__name__)
app.secret_key = _load_secret_key()
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
                  PERMANENT_SESSION_LIFETIME=timedelta(hours=12))


# ---------- login protection ----------
MAX_FAILS = 5          # wrong attempts allowed ...
LOCK_SECONDS = 60      # ... before this client is paused for a minute
_fails = {}            # ip -> (failed_count, locked_until_timestamp)


def _locked_for(ip):
    count, until = _fails.get(ip, (0, 0))
    if until > time.time():
        return int(until - time.time()) + 1
    if until:
        _fails.pop(ip, None)
    return 0


def _register_fail(ip):
    count, _ = _fails.get(ip, (0, 0))
    count += 1
    _fails[ip] = (0, time.time() + LOCK_SECONDS) if count >= MAX_FAILS else (count, 0)


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not session.get("admin"):
            if request.path.startswith("/api/"):
                return jsonify(error="unauthorized"), 401
            return redirect(url_for("login"))
        return f(*a, **kw)
    return wrapper


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET" and session.get("admin"):
        return redirect(url_for("dashboard"))
    error, status, username = None, 200, ""
    if request.method == "POST":
        ip = request.remote_addr or "unknown"
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        wait = _locked_for(ip)
        if wait:
            error, status = f"Too many wrong attempts. Try again in {wait} seconds.", 429
        else:
            row = db.query("SELECT * FROM admins WHERE username=?", (username,), one=True)
            if row and db.verify_pw(row["password_hash"], password):
                _fails.pop(ip, None)
                if db.needs_rehash(row["password_hash"]):
                    db.execute("UPDATE admins SET password_hash=? WHERE id=?",
                               (db.hash_pw(password), row["id"]))
                session.clear()
                session["admin"] = row["username"]
                session.permanent = request.form.get("remember") == "on"
                return redirect(url_for("dashboard"))
            _register_fail(ip)
            error, status = "Wrong username or password. Check both and try again.", 401
    return render_template("login.html", error=error, username=username, mode="login"), status


USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,20}$")


def _validate_username(u):
    if not USERNAME_RE.match(u):
        return "Username must be 3-20 characters: letters, numbers, dot, dash or underscore."
    return None


@app.route("/register", methods=["POST"])
def register():
    """Create your own login (own username + password)."""
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    confirm = request.form.get("confirm", "")
    error = _validate_username(username)
    if not error and len(password) < 8:
        error = "Password must be at least 8 characters."
    if not error and password != confirm:
        error = "The two passwords do not match."
    if not error and db.query("SELECT 1 FROM admins WHERE lower(username)=lower(?)", (username,), one=True):
        error = "That username is already taken. Choose another."
    if error:
        return render_template("login.html", error=error, username=username, mode="register"), 400
    db.execute("INSERT INTO admins(username,password_hash) VALUES(?,?)", (username, db.hash_pw(password)))
    session.clear()
    session["admin"] = username
    return redirect(url_for("dashboard"))


@app.route("/api/username", methods=["POST"])
@login_required
def change_username():
    d = request.get_json(force=True, silent=True) or {}
    new, pw = str(d.get("username", "")).strip(), str(d.get("password", ""))
    row = db.query("SELECT * FROM admins WHERE username=?", (session["admin"],), one=True)
    if not row or not db.verify_pw(row["password_hash"], pw):
        return jsonify(error="Current password is wrong."), 400
    err = _validate_username(new)
    if err:
        return jsonify(error=err), 400
    if db.query("SELECT 1 FROM admins WHERE lower(username)=lower(?) AND id<>?", (new, row["id"]), one=True):
        return jsonify(error="That username is already taken."), 409
    db.execute("UPDATE admins SET username=? WHERE id=?", (new, row["id"]))
    session["admin"] = new
    return jsonify(ok=True, username=new)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def dashboard():
    return render_template("dashboard.html", algorithm=balancer.ALGORITHM,
                           admin=session.get("admin"))


# ---------- Admin APIs ----------
@app.route("/api/servers", methods=["GET"])
@login_required
def list_servers():
    return jsonify([dict(r) for r in db.query("SELECT * FROM servers ORDER BY id")])


@app.route("/api/servers", methods=["POST"])
@login_required
def add_server():
    d = request.get_json(force=True, silent=True) or {}
    name = str(d.get("name", "")).strip()
    url = str(d.get("url", "")).strip().rstrip("/")
    if not name or not url.startswith(("http://", "https://")):
        return jsonify(error="Enter a server name and a URL that starts with http:// or https://"), 400
    try:
        sid = db.execute("INSERT INTO servers(name,url) VALUES(?,?)", (name, url))
    except Exception:
        return jsonify(error="That server URL is already added."), 409
    balancer.check_server(db.query("SELECT * FROM servers WHERE id=?", (sid,), one=True))
    return jsonify(ok=True, id=sid)


@app.route("/api/servers/<int:sid>", methods=["DELETE"])
@login_required
def remove_server(sid):
    db.execute("DELETE FROM servers WHERE id=?", (sid,))
    return jsonify(ok=True)


@app.route("/api/algorithm", methods=["POST"])
@login_required
def set_algo():
    d = request.get_json(force=True, silent=True) or {}
    balancer.set_algorithm(d.get("algorithm"))
    return jsonify(algorithm=balancer.ALGORITHM)


@app.route("/api/stats")
@login_required
def stats():
    servers = [dict(r) for r in db.query("SELECT * FROM servers ORDER BY id")]
    total = db.query("SELECT COUNT(*) c FROM request_logs", one=True)["c"]
    avg = db.query("SELECT AVG(latency_ms) a FROM request_logs", one=True)["a"] or 0
    errors = db.query("SELECT COUNT(*) c FROM request_logs WHERE status_code>=500", one=True)["c"]
    last_min = db.query("SELECT COUNT(*) c FROM request_logs WHERE ts>=?",
                        (db.seconds_ago(60),), one=True)["c"]
    recent = [dict(r) for r in db.query(
        "SELECT ts,client_ip,server_url,status_code,latency_ms FROM request_logs ORDER BY id DESC LIMIT 10")]
    return jsonify(servers=servers, total_requests=total, avg_latency=round(avg, 2),
                   errors=errors, requests_last_minute=last_min,
                   algorithm=balancer.ALGORITHM, recent=recent)


@app.route("/api/timeline")
@login_required
def timeline():
    """Requests and 5xx errors in 10-second buckets for the last 5 minutes."""
    buckets, step = 30, 10
    t = datetime.now().replace(microsecond=0)
    t = t - timedelta(seconds=t.second % step)
    start = t - timedelta(seconds=step * (buckets - 1))
    rows = db.query(
        """SELECT substr(ts,1,18) b, COUNT(*) c,
                  SUM(CASE WHEN status_code>=500 THEN 1 ELSE 0 END) e
           FROM request_logs WHERE ts>=? GROUP BY b""",
        (start.strftime("%Y-%m-%d %H:%M:%S"),))
    by = {r["b"]: r for r in rows}
    labels, counts, errs = [], [], []
    for i in range(buckets):
        ts = start + timedelta(seconds=step * i)
        key = ts.strftime("%Y-%m-%d %H:%M:%S")[:18]
        row = by.get(key)
        labels.append(ts.strftime("%H:%M:%S"))
        counts.append(row["c"] if row else 0)
        errs.append((row["e"] or 0) if row else 0)
    return jsonify(labels=labels, requests=counts, errors=errs)


def _report_rows():
    rows = db.query(
        """SELECT server_url, COUNT(*) requests, ROUND(AVG(latency_ms),2) avg_latency,
                  ROUND(MAX(latency_ms),2) max_latency,
                  SUM(CASE WHEN status_code>=500 THEN 1 ELSE 0 END) errors
           FROM request_logs GROUP BY server_url ORDER BY requests DESC""")
    out = []
    for r in rows:
        d = dict(r)
        d["error_rate"] = round(100.0 * d["errors"] / d["requests"], 2) if d["requests"] else 0
        out.append(d)
    return out


@app.route("/api/report")
@login_required
def report():
    """Performance report per server."""
    return jsonify(_report_rows())


@app.route("/api/report.csv")
@login_required
def report_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["server_url", "requests", "avg_latency_ms", "max_latency_ms", "errors_5xx", "error_rate_percent"])
    for r in _report_rows():
        w.writerow([r["server_url"], r["requests"], r["avg_latency"], r["max_latency"], r["errors"], r["error_rate"]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=load-distributer-report.csv"})


@app.route("/api/health_logs")
@login_required
def health_logs():
    try:
        limit = max(1, min(int(request.args.get("limit", 50)), 200))
    except ValueError:
        limit = 50
    rows = db.query("SELECT ts,server_url,status,response_ms FROM health_logs ORDER BY id DESC LIMIT ?", (limit,))
    return jsonify([dict(r) for r in rows])


@app.route("/api/test_traffic", methods=["POST"])
@login_required
def test_traffic():
    """Send some requests through the balancer so you can see it work."""
    d = request.get_json(force=True, silent=True) or {}
    try:
        n = max(1, min(int(d.get("count", 50)), 200))
    except (TypeError, ValueError):
        n = 50
    if not balancer.healthy_servers():
        return jsonify(error="No healthy servers yet. Add a backend and wait until it shows healthy."), 409

    def one(_):
        _, code, _ = balancer.forward("", "GET", [], b"", "test-traffic")
        return code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(one, range(n)))
    ok = sum(1 for c in codes if c < 500)
    return jsonify(sent=n, ok=ok, failed=n - ok)


@app.route("/api/password", methods=["POST"])
@login_required
def change_password():
    d = request.get_json(force=True, silent=True) or {}
    current, new = str(d.get("current", "")), str(d.get("new", ""))
    row = db.query("SELECT * FROM admins WHERE username=?", (session["admin"],), one=True)
    if not row or not db.verify_pw(row["password_hash"], current):
        return jsonify(error="Current password is wrong."), 400
    if len(new) < 8:
        return jsonify(error="New password must be at least 8 characters."), 400
    db.execute("UPDATE admins SET password_hash=? WHERE id=?", (db.hash_pw(new), row["id"]))
    return jsonify(ok=True)


# ---------- Client entry point (load distributed) ----------
@app.route("/lb/", defaults={"path": ""}, methods=["GET", "POST", "PUT", "DELETE"])
@app.route("/lb/<path:path>", methods=["GET", "POST", "PUT", "DELETE"])
def lb_proxy(path):
    server, code, body = balancer.forward(path, request.method, request.headers.items(),
                                          request.get_data(), request.remote_addr)
    resp = Response(body, status=code, mimetype="application/json")
    if server:
        resp.headers["X-Served-By"] = server["name"]
    return resp


if __name__ == "__main__":
    db.init_db()
    if "--reset-admin" in sys.argv:
        i = sys.argv.index("--reset-admin")
        pw = sys.argv[i + 1] if len(sys.argv) > i + 1 else db.DEFAULT_PASSWORD
        db.reset_admin(pw)
        print(f"Admin reset. Login with username '{db.DEFAULT_USER}' and password '{pw}'.")
        print(f"Database used: {db.DB_PATH}")
        sys.exit(0)
    print(f"Database: {db.DB_PATH}")
    balancer.start_monitor(interval=5)
    app.run(host="0.0.0.0", port=8000, threaded=True, use_reloader=False)
