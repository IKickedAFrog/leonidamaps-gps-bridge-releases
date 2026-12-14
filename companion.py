"""A loopback position feed with revocable, in-memory browser sessions."""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
from importlib.util import find_spec
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sys
import threading
import time

from fuel_hud import FuelMonitor

HOST = "127.0.0.1"
PORT = 18770
BRIDGE_VERSION = "0.1.0-rc.4"
RESUME_GRACE_SECONDS = 24 * 3600
WEBSITE = "https://leonidamaps.net"
SENSOR_FIELDS = {"position": "xyz", "manualWaypoint": "waypoint",
                 "missionWaypoint": "missionWaypoint", "vehicleSpeed": "vehicleSpeedMps"}


def host_fuel_reader():
    """Check local prerequisites without opening the window or starting OCR."""
    return bool(sys.platform.startswith("linux") and os.environ.get("DISPLAY") and
                shutil.which("tesseract") and find_spec("PIL") and find_spec("Xlib"))


def source_capabilities(data, frame):
    # The standalone reader names its sensors even when a waypoint is clear or
    # the player is on foot. A null field in an arbitrary older export is ambiguous.
    observation = data.get("waypointObservation")
    stock_reader = type(observation) is int and 0 <= observation <= 0xff
    caps = {"v": 1}
    for feature, field in SENSOR_FIELDS.items():
        if frame[field] is not None or (stock_reader and field in data and data[field] is None):
            caps[feature] = True
    if all(type(data.get(k)) is int and 0 <= data[k] <= 0xffffffff for k in ("vehicleSession", "presenterXid")):
        caps["fuelWarnings"] = True
    declared = data.get("capabilities")
    if isinstance(declared, dict) and type(declared.get("v")) is int and declared["v"] == 1:
        for feature in (*SENSOR_FIELDS, "fuelWarnings"):
            if type(declared.get(feature)) is bool:
                caps[feature] = declared[feature]
    return caps


def signature(key, purpose, context):
    message = f"Leonida Maps GPS v3|{purpose}|{context}".encode("ascii")
    return hmac.digest(key.encode("ascii"), message, "sha256").hex()


def verify(keys, purpose, evidence):
    match = re.fullmatch(r"([0-9a-f]{32})[.]([0-9a-f]{64})", evidence)
    if match:
        nonce, tag = match.groups()
        for key in keys:
            if hmac.compare_digest(signature(key, purpose, nonce), tag):
                return key, nonce
    return None, None


def vector(value, length):
    return (isinstance(value, list) and len(value) == length and
            all(type(v) in (float, int) and math.isfinite(v) and abs(v) <= 100000 for v in value))


def sample(path, *, presenter=False):
    if path is None:
        return None
    try:
        with path.open("rb") as stream:
            stamp = os.fstat(stream.fileno()).st_mtime
            raw = stream.read(1025)
        return normalize_snapshot(raw, stamp, presenter=presenter)
    except OSError:
        return None


def normalize_snapshot(raw, stamp, *, presenter=False):
    try:
        if len(raw) > 1024:
            return None
        data = json.loads(raw)
        if (not isinstance(data, dict) or data.get("v") != 1 or type(data.get("seq")) is not int
                or not 0 <= data["seq"] <= 0xffffffff):
            return None
        xyz, heading, waypoint = (data.get(k) for k in ("xyz", "heading", "waypoint"))
        status = data.get("status")
        if status not in ("tracking", "paused", "waiting") or (status != "waiting" and not vector(xyz, 3)):
            return None
        if heading is not None and (type(heading) not in (float, int) or not 0 <= heading <= 360):
            return None
        if waypoint is not None and not vector(waypoint, 2):
            return None
        mission = data.get("missionWaypoint")
        if status == "waiting" or not vector(mission, 2):
            mission = None
        speed = data.get("vehicleSpeedMps")
        if status != "tracking" or type(speed) not in (int, float) or not 0 <= speed <= 1000:
            speed = None
        wanted = data.get("wantedLevel")
        vehicle = data.get("vehicleSession")
        if status!="tracking" or type(wanted) is not int or not 0 <= wanted <= 6:
            wanted = None
        if type(vehicle) is not int or not 0 < vehicle <= 0xffffffff or speed is None:
            vehicle = None
        xid = data.get("presenterXid")
        local = {"presenterXid": xid} if presenter and type(xid) is int and 0 < xid <= 0xffffffff else {}
        frame = dict(v=1, seq=data["seq"], at=round(stamp*1000), status=status,
                     xyz=xyz if status != "waiting" else None, heading=heading, waypoint=waypoint,
                     missionWaypoint=mission,
                     vehicleSpeedMps=speed, wantedLevel=wanted, vehicleSession=vehicle, **local)
        frame["capabilities"] = source_capabilities(data, frame)
        return frame
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return None


class Feed:
    def __init__(self, path, record=None, enabled=False):
        self.path = path
        self.record = record
        self.lock = threading.RLock()
        self.enabled = enabled
        self.launch = None
        self.pairs = {}
        self.sessions = {}
        self.streams = set()
        self.last_recorded = None
        self.fuel_clients = set()
        self.fuel_sequence = {}
        self.fuel = FuelMonitor()
        self.host_fuel = host_fuel_reader()

    def enable(self, enabled):
        with self.lock:
            self.enabled = enabled
            if not enabled:
                self.launch = None
                self.pairs.clear()
                self.sessions.clear()
                self.streams.clear()
                self.fuel_clients.clear()
                self.fuel_sequence.clear()
                self.fuel.stop()

    def launch_url(self, origin):
        with self.lock:
            if not self.enabled:
                raise RuntimeError("GPS sharing is disabled")
            key = secrets.token_urlsafe(32)
            self.launch = key, time.monotonic() + 120
            return origin + "/#gps-pair=" + key

    def session(self, proof):
        with self.lock:
            if not self.enabled:
                return 423, {}
            now = time.monotonic()
            for key, (token, last) in list(self.pairs.items()):
                # Pending grants expire quickly. A previously attached tab can resume after sleep.
                idle_limit = 300 if token in self.sessions else RESUME_GRACE_SECONDS
                if token not in self.streams and now - last > idle_limit:
                    self.revoke(key)
            keys = list(self.pairs)
            if self.launch and now < self.launch[1]:
                keys.append(self.launch[0])
            key, nonce = verify(keys, "claim", proof)
            if not key:
                return 403, {}
            if key in self.pairs:
                if self.pairs[key][0] in self.streams:
                    return 409, {}
                self.revoke(key)
            else:
                if len(self.pairs) >= 12:
                    idle = [(last, resume) for resume, (attached, last) in self.pairs.items()
                            if attached not in self.sessions]
                    if not idle:
                        return 429, {}
                    self.revoke(min(idle)[1])
                self.launch = None
            challenge = secrets.token_hex(16)
            context = nonce + "." + challenge
            token = signature(key, "access", context)
            resume = signature(key, "resume", context)
            self.sessions[token] = now
            self.pairs[resume] = token, now
            return 200, {"challenge": challenge, "proof": signature(key, "accepted", context),
                         "build": BRIDGE_VERSION, "mapCompatibility": BRIDGE_VERSION,
                         "resumeGraceSeconds": RESUME_GRACE_SECONDS}

    def disconnect(self, evidence):
        with self.lock:
            key, _ = verify(self.pairs, "disconnect", evidence)
            if key:
                self.revoke(key)

    def revoke(self, proof):
        with self.lock:
            pair = self.pairs.pop(proof, None)
            if pair:
                self.forget(pair[0])

    def forget(self, token):
        with self.lock:
            self.sessions.pop(token, None)
            self.streams.discard(token)
            self.fuel_clients.discard(token)
            self.fuel_sequence.pop(token, None)
            if not self.fuel_clients:
                self.fuel.stop()

    def fuel_enabled(self, evidence, enabled):
        with self.lock:
            token, seq = verify(self.streams, "fuel/on" if enabled else "fuel/off", evidence)
            if not self.enabled or not token or int(seq, 16) <= self.fuel_sequence.get(token, 0):
                return False
            self.fuel_sequence[token] = int(seq, 16)
            if enabled:
                self.fuel_clients.add(token)
            else:
                self.fuel_clients.discard(token)
                if not self.fuel_clients:
                    self.fuel.stop()
            return True

    def frame(self, token=None):
        frame = sample(self.path, presenter=True)
        fuel_available = self.host_fuel or self.fuel.reader is not None
        if frame is None or not -1 <= time.time() - frame["at"]/1000 < 2:
            caps = {"v": 1}
            if not fuel_available:
                caps["fuelWarnings"] = False
            return {"v": 1, "status": "stale" if frame else "no_source", "capabilities": caps}
        xid = frame.pop("presenterXid", None)
        if self.record:
            with self.lock:
                key = frame["at"], frame["seq"]
                if self.enabled and self.streams and self.last_recorded != key:
                    self.record.write(json.dumps(frame)+"\n")
                    self.record.flush()
                    self.last_recorded = key
        # The opt-in local recording can be replayed with its original vehicle state.
        wanted = frame.pop("wantedLevel")
        vehicle = frame.pop("vehicleSession")
        if not fuel_available:
            frame["capabilities"]["fuelWarnings"] = False
        if token in self.fuel_clients and frame["status"] == "tracking":
            frame["inPursuit"] = wanted > 0 if wanted is not None else None
            car = (self.path, vehicle) if vehicle else None
            if frame["capabilities"].get("fuelWarnings") is False:
                self.fuel.stop()
                frame.update(fuelSensor="unavailable", fuelWarning=None)
            else:
                frame.update(self.fuel.observe(car, xid))
                if frame["vehicleSpeedMps"] is not None and not car:
                    frame["fuelSensor"]="unavailable"
        return frame

    @contextmanager
    def stream(self, evidence):
        with self.lock:
            token, nonce = verify(self.sessions, "feed", evidence)
            allowed = (token in self.sessions and token not in self.streams and
                       time.monotonic()-self.sessions[token] < 15)
            if allowed:
                self.streams.add(token)
        try:
            yield (token, signature(token, "stream", nonce)) if allowed else (None, None)
        finally:
            if allowed:
                with self.lock:
                    for key, (attached, _) in self.pairs.items():
                        if attached == token:
                            self.pairs[key] = token, time.monotonic()
                            break
                    self.forget(token)


class BridgeServer(ThreadingHTTPServer):
    """Bound workers and give incoming HTTP headers a fixed time to finish."""
    def __init__(self, *args):
        self.slots = threading.BoundedSemaphore(32)
        self.pending = {}
        self.pending_lock = threading.Lock()
        super().__init__(*args)

    def server_bind(self):
        if os.name == "nt":
            self.allow_reuse_address = False
            self.allow_reuse_port = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(4)
            with self.pending_lock:
                self.pending[request] = time.monotonic() + 4
            super().process_request(request, address)
        except BaseException:
            self.headers_received(request)
            self.slots.release()
            raise

    def headers_received(self, request):
        with self.pending_lock:
            self.pending.pop(request, None)

    def service_actions(self):
        with self.pending_lock:
            now = time.monotonic()
            for request, deadline in list(self.pending.items()):
                if now >= deadline:
                    try:
                        request.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    del self.pending[request]

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.headers_received(request)
            self.slots.release()


class FeedHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def parse_request(self):
        ok = super().parse_request()
        self.server.headers_received(self.connection)
        return ok

    def feed_allowed(self):
        host = f"{HOST}:{self.server.server_port}"
        expected = self.server.feed_origin
        origin = self.headers.get("Origin")
        # Same-origin GET fetches can omit Origin. The custom header and Fetch
        # Metadata ensure that an embedded resource cannot substitute for a map tab.
        same_get = (self.command == "GET" and not origin and expected == "http://"+host
                    and self.headers.get("Sec-Fetch-Site") == "same-origin")
        return (self.headers.get("Host") == host and (origin == expected or same_get)
                and (self.command == "OPTIONS" or self.headers.get("X-Leonida-Bridge") == "1"))

    def feed_headers(self, status, mime):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Vary","Origin")
        if self.headers.get("Origin") == self.server.feed_origin:
            self.send_header("Access-Control-Allow-Origin",self.server.feed_origin)

    def feed_reply(self, status, data=None):
        body = json.dumps(data or {}).encode()
        self.feed_headers(status,"application/json")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        if not self.feed_allowed() or self.path not in ("/v3/session","/v3/feed","/v3/disconnect","/v3/fuel/on","/v3/fuel/off"):
            return self.feed_reply(403)
        self.feed_headers(204,"text/plain")
        self.send_header("Access-Control-Allow-Headers","Authorization, X-Leonida-Bridge")
        self.send_header("Access-Control-Allow-Methods","GET, POST, OPTIONS")
        self.end_headers()

    def do_POST(self):
        if not self.feed_allowed():
            return self.feed_reply(403)
        if self.path == "/v3/session":
            return self.feed_reply(*self.server.feed.session(self.token()))
        if self.path in ("/v3/fuel/on","/v3/fuel/off"):
            allowed = self.server.feed.fuel_enabled(self.token(), self.path.endswith("/on"))
            return self.feed_reply(200 if allowed else 403)
        if self.path == "/v3/disconnect":
            self.server.feed.disconnect(self.token())
            return self.feed_reply(200)
        self.feed_reply(404)

    def token(self):
        value = self.headers.get("Authorization","")
        return value[7:] if value.startswith("Bearer ") else ""

    def do_GET(self):
        if not self.feed_allowed() or self.path != "/v3/feed":
            return self.feed_reply(403)
        feed = self.server.feed
        with feed.stream(self.token()) as (token, proof):
            if not token:
                return self.feed_reply(403)
            self.feed_headers(200,"application/x-ndjson")
            self.send_header("X-Leonida-Stream", proof)
            self.send_header("Access-Control-Expose-Headers", "X-Leonida-Stream")
            self.end_headers()
            last, heartbeat = None, 0
            try:
                while True:
                    with feed.lock:
                        if token not in feed.sessions:
                            return
                        frame = feed.frame(token)
                    now = time.monotonic()
                    if frame != last or now >= heartbeat:
                        self.wfile.write(json.dumps(frame,separators=(",",":")).encode()+b"\n")
                        self.wfile.flush()
                        last, heartbeat = frame, now+1
                    time.sleep(.05)
            except (ConnectionError,TimeoutError):
                pass


def open_feed_server(feed):
    server = BridgeServer((HOST,PORT),FeedHandler)
    server.feed_origin = WEBSITE
    server.feed = feed
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    args = parser.parse_args()
    with open_feed_server(Feed(args.snapshot,enabled=True)) as server:
        print("Open in your browser:", server.feed.launch_url(WEBSITE), flush=True)
        server.serve_forever()
