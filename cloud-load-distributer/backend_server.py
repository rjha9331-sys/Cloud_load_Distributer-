"""Sample backend web server. Run several on different ports (or EC2 instances).

Usage: python backend_server.py 5001
"""
import sys
import socket
import time
import random
from flask import Flask, jsonify

app = Flask(__name__)
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5001


@app.route("/health")
def health():
    return jsonify(status="ok", port=PORT), 200


@app.route("/")
def home():
    time.sleep(random.uniform(0.01, 0.1))  # simulate work
    return jsonify(message="Hello from backend", host=socket.gethostname(), port=PORT)


@app.route("/<path:p>")
def anything(p):
    return jsonify(path=p, host=socket.gethostname(), port=PORT)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
