"""Load balancing algorithms + health monitor + request forwarding."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

import db

ALGORITHM = "round_robin"  # round_robin | least_connections
ALGORITHMS = ("round_robin", "least_connections")
_rr_index = 0
_rr_lock = threading.Lock()

# Headers that must not be copied between the client and the backend.
_SKIP_HEADERS = {"host", "content-length", "connection", "transfer-encoding", "cookie"}


def set_algorithm(name):
    global ALGORITHM
    if name in ALGORITHMS:
        ALGORITHM = name


def healthy_servers():
    return db.query("SELECT * FROM servers WHERE status='healthy' ORDER BY id")


def pick_server():
    """Choose a healthy backend using the selected algorithm."""
    global _rr_index
    servers = healthy_servers()
    if not servers:
        return None
    if ALGORITHM == "least_connections":
        return min(servers, key=lambda s: s["active_conn"])
    with _rr_lock:
        s = servers[_rr_index % len(servers)]
        _rr_index += 1
    return s


def forward(path, method, headers, data, client_ip):
    """Forward request to a chosen server and log the result."""
    server = pick_server()
    if server is None:
        return None, 503, "No healthy servers available"
    url = server["url"].rstrip("/") + "/" + path.lstrip("/")
    db.execute("UPDATE servers SET active_conn=active_conn+1 WHERE id=?", (server["id"],))
    start = time.time()
    try:
        r = requests.request(
            method, url,
            headers={k: v for k, v in headers if k.lower() not in _SKIP_HEADERS},
            data=data, timeout=5,
        )
        code, body = r.status_code, r.text
    except requests.RequestException as e:
        code, body = 502, f"Backend error: {e}"
    latency = (time.time() - start) * 1000
    db.execute(
        "UPDATE servers SET active_conn=MAX(active_conn-1,0), total_requests=total_requests+1 WHERE id=?",
        (server["id"],),
    )
    db.execute(
        "INSERT INTO request_logs(ts,client_ip,server_url,status_code,latency_ms) VALUES(?,?,?,?,?)",
        (db.now(), client_ip, server["url"], code, round(latency, 2)),
    )
    return server, code, body


def check_server(server):
    """Ping /health of a backend; record status + response time."""
    start = time.time()
    try:
        r = requests.get(server["url"].rstrip("/") + "/health", timeout=3)
        status = "healthy" if r.status_code == 200 else "unhealthy"
    except requests.RequestException:
        status = "unhealthy"
    ms = round((time.time() - start) * 1000, 2)
    db.execute(
        "UPDATE servers SET status=?, response_ms=?, last_checked=? WHERE id=?",
        (status, ms, db.now(), server["id"]),
    )
    db.execute(
        "INSERT INTO health_logs(ts,server_url,status,response_ms) VALUES(?,?,?,?)",
        (db.now(), server["url"], status, ms),
    )


def monitor_loop(interval=5):
    cycles = 0
    while True:
        try:
            servers = db.query("SELECT * FROM servers")
            if servers:
                # Check all backends at the same time so one dead server
                # (3 s timeout) doesn't delay the others.
                with ThreadPoolExecutor(max_workers=min(8, len(servers))) as pool:
                    list(pool.map(check_server, servers))
            cycles += 1
            if cycles % 60 == 0:
                db.prune_logs()
        except Exception as e:  # keep the monitor alive no matter what
            print(f"[monitor] error: {e}")
        time.sleep(interval)


def start_monitor(interval=5):
    t = threading.Thread(target=monitor_loop, args=(interval,), daemon=True)
    t.start()
