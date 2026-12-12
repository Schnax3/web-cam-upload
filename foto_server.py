#!/usr/bin/env python3
"""
Foto-Server für die Foto-Aktion.

Alles wird am Laptop gesteuert:
  - Laptop-Seite:  http://localhost:8765/   (Steuerung, Laptop-Kamera, QR-Codes)
  - Handy:         https://<Laptop-IP>:8766/handy.html#<Schlüssel>  (nur externe Kamera)
Das Handy liefert ein Livebild und löst auf Befehl vom Laptop aus. Sobald ein Handy
verbunden ist, hat es Vorrang vor der Laptop-Kamera.

Beim Start erledigt das Skript automatisch:
  - den ausgewählten Tunnel starten (cloudflared wird bei Bedarf heruntergeladen)
    (bei Abbruch wird er neu gestartet)
  - ein Zertifikat für das Handy erzeugen (Browser erlauben die Handy-Kamera nur über https)
  - den Browser auf der Laptop-Seite öffnen

Wer darf was (Server prüft pro Anfrage, woher sie kommt):
  lokal  (Laptop selbst):  alles
  lan    (Handy im WLAN):  nur Handy-Seite, Livebild und Foto senden, nur mit Schlüssel
  remote (über Tunnel):    nur GET /img/<Token> und GET /logo/quer.svg bzw. hochkant.svg

Start:   python foto_server.py
"""
import argparse
import collections
import datetime
import hmac
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("FOTO_DATA_DIR") or ROOT)  # Fotos, Schlüssel, Zertifikate, Einstellungen (nur für Tests umgelenkt)
CAMERA_SETTINGS_FILE = DATA_DIR / ".camera-settings.json"
LOG = collections.deque(maxlen=400)  # (Nr, Zeit, Text) für das Admin-Fenster
LOG_N = [0]
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
NGROK_URL_RE = re.compile(r"https://[a-z0-9.-]+\.ngrok(?:-free)?\.(?:app|dev|io|pizza)\b")
MAX_PHOTO = 24 * 1024 * 1024
MAX_FRAME = 3 * 1024 * 1024
PHONE_TIMEOUT = 4  # Sekunden ohne Livebild = Handy getrennt
ALLOWED_CMDS = {"shoot"}
# Diese Header setzen Tunnel/Proxys bei Anfragen von außen.
FORWARD_HEADERS = ("X-Forwarded-For", "CF-Connecting-IP", "Cf-Ray", "Forwarded", "X-Real-Ip", "Cdn-Loop")
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}
LAN_FILES = {"handy.html", "fern.html", "style.css", "config.js"}  # das darf ein Handy im WLAN laden


def say(*parts):
    """Ausgabe im Terminal und im Protokoll des Admin-Fensters."""
    msg = " ".join(str(p) for p in parts)
    for line in msg.splitlines():
        if line.strip():
            LOG_N[0] += 1
            LOG.append((LOG_N[0], time.time(), line.rstrip()))
    try:
        print(msg, flush=True)
    except (OSError, ValueError):  # z. B. kein Terminal vorhanden
        pass


class State:
    http_port = 8765
    phone_port = 8766
    tls = False
    ttl = 10 * 60
    faces = True          # Gesichtserkennung für den Hochkant-Ausschnitt
    cascade = None
    visitor_size = 2560   # längste Seite der Abruf-Kopie (0 = keine Kopie, Original ausliefern)
    visitor_quality = 85
    was_phone = False
    photos = DATA_DIR / "photos"
    public_url = None
    pages_origin = "https://schnax3.github.io"
    key = ""
    lan_ip = None
    stopping = False
    cond = threading.Condition()
    phone_seen = 0.0
    frame = None
    frame_id = 0
    cmds = []
    camera_devices = []
    camera_selection = "auto"
    default_camera_selection = "auto"
    trigger_key = None   # Funk-Auslöser: {"key": JS-Tastenname, "keysym": Tk-Name, "label": Anzeige} oder None
    remote_key = ""      # Schlüssel der Fernsteuerungs-Seite (aus dem Handy-Schlüssel abgeleitet)
    laptop_commands = []
    laptop_page_seen = 0.0
    seq = 0
    last_token = None    # letztes Foto vom Handy (zusammen mit seq)
    latest_token = None  # zuletzt gespeichertes Foto, egal von welcher Kamera
    tunnel_proc = None


def phone_connected():
    return (time.time() - State.phone_seen) < PHONE_TIMEOUT


def lan_url():
    if not State.lan_ip:
        return None
    scheme = "https" if State.tls else "http"
    return f"{scheme}://{State.lan_ip}:{State.phone_port}/handy.html#{State.key}"


PHOTO_EXTS = ("jpg", "webp", "faces")  # Dateien, die zu einem Foto gehören (Original, Abruf-Kopie, Gesichter)


def remote_url():
    """Adresse der Fernsteuerungs-Seite (eigenes Handy im WLAN)."""
    if not State.lan_ip:
        return None
    scheme = "https" if State.tls else "http"
    return f"{scheme}://{State.lan_ip}:{State.phone_port}/fern.html#{State.remote_key}"


def list_photos():
    """Gespeicherte Fotos (neueste zuerst) mit Alter und Restzeit."""
    now = time.time()
    photos = []
    if State.photos.is_dir():
        for f in State.photos.glob("*.jpg"):
            try:
                st = f.stat()
            except OSError:
                continue
            photos.append({"token": f.stem, "path": str(f), "size": st.st_size, "age": int(now - st.st_mtime),
                           "left": max(0, int(State.ttl - (now - st.st_mtime)))})
    photos.sort(key=lambda p: p["age"])
    return photos


class Handler(BaseHTTPRequestHandler):
    server_version = "FotoServer"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30

    # ---------- Helfer ----------
    def setup(self):
        if isinstance(self.request, ssl.SSLSocket):
            self.request.settimeout(10)
            self.request.do_handshake()  # Fehler (z. B. Zertifikat abgelehnt) landen leise in handle_error
        super().setup()

    def log_message(self, fmt, *args):
        return

    def kind(self):
        """'local' (Laptop selbst), 'lan' (Gerät im WLAN) oder 'remote' (Tunnel/Internet)."""
        if getattr(self.server, "force_remote", False):  # eigener Port nur für Tunnel: immer „von außen“
            return "remote"
        if any(self.headers.get(h) for h in FORWARD_HEADERS):
            return "remote"
        try:
            ip = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            return "remote"
        if ip.is_loopback:
            return "local"
        if ip.is_private or ip.is_link_local:
            return "lan"
        return "remote"

    def host_ok(self, kind):
        """Schutz vor DNS-Rebinding: Host muss localhost bzw. eine IP-Adresse (mit Port) sein."""
        host = (self.headers.get("Host") or "").lower()
        port = self.server.server_address[1]
        if kind == "local":
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")
        return re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}:%d" % port, host) is not None

    def origin_ok(self):
        """Browser-Anfragen müssen von derselben Adresse kommen wie die Seite (kein fremdes Skript)."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        u = urlparse(origin)
        return u.scheme in ("http", "https") and u.netloc.lower() == (self.headers.get("Host") or "").lower()

    def local_only(self):
        return self.kind() == "local" and self.host_ok("local") and self.origin_ok()

    def phone_ok(self):
        k = self.kind()
        if k not in ("local", "lan") or not self.host_ok(k) or not self.origin_ok():
            return False
        return hmac.compare_digest(self.headers.get("X-Key", ""), State.key)

    def remote_ok(self):
        """Fernsteuerung: nur Laptop/WLAN, mit dem eigenen Schlüssel (nicht dem der Handy-Kamera)."""
        k = self.kind()
        if k not in ("local", "lan") or not self.host_ok(k) or not self.origin_ok():
            return False
        return bool(State.remote_key) and hmac.compare_digest(self.headers.get("X-Key", ""), State.remote_key)

    def cors(self):
        # Nur die GitHub-Pages-Seite darf Fotos per Browser abrufen (foto.html)
        if self.headers.get("Origin") == State.pages_origin:
            self.send_header("Access-Control-Allow-Origin", State.pages_origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Expose-Headers", "X-Expires-In, X-Faces, Content-Length")

    def reply(self, code, body=b"", ctype="application/json"):
        self.send_response(code)
        self.cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in getattr(self, "extra", {}):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in getattr(self, "extra", {}).items():
            self.send_header(k, v)
        self.extra = {}  # gilt nur für diese Antwort (Verbindung bleibt für weitere Anfragen offen)
        if code >= 400:  # ungelesene Request-Bodys nicht in die nächste Anfrage laufen lassen
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def reply_json(self, code, obj):
        self.reply(code, json.dumps(obj).encode())

    def read_body(self, limit):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            self.reply_json(400, {"error": "leer"})
            return None
        if length > limit:
            self.reply_json(413, {"error": "zu groß"})
            return None
        return self.rfile.read(length)

    def read_jpeg(self, limit):
        data = self.read_body(limit)
        if data is None:
            return None
        if data[:3] != b"\xff\xd8\xff":
            self.reply_json(400, {"error": "kein JPEG"})
            return None
        return data

    @staticmethod
    def make_visitor_copy(token, data):
        """Kleinere WebP-Kopie für den Abruf über den Tunnel (das Original bleibt als JPEG auf dem Laptop)."""
        if not State.visitor_size:
            return
        try:
            import io
            from PIL import Image
            t0 = time.time()
            img = Image.open(io.BytesIO(data))
            img = img.convert("RGB")
            img.thumbnail((State.visitor_size, State.visitor_size), Image.LANCZOS)  # nur verkleinern
            buf = io.BytesIO()
            img.save(buf, "WEBP", quality=State.visitor_quality, method=4)
            out = buf.getvalue()
            if len(out) < len(data):
                (State.photos / f"{token}.webp").write_bytes(out)
                say(f"  Abruf-Kopie: {len(out) // 1024} KB (Original {len(data) // 1024} KB, {time.time() - t0:.1f} s)")
        except Exception as e:  # ohne Pillow oder bei Fehlern wird das Original geliefert
            say(f"  (keine Abruf-Kopie: {e})")

    @staticmethod
    def find_faces(token, data):
        """Gesichter suchen (OpenCV, Haar-Cascade) und als Text neben dem Foto ablegen: x,y,b,h normiert, getrennt mit ';'.
        Die Foto-Seite schneidet damit Hochkant so aus, dass die Gesichter im Bild bleiben."""
        if not State.faces:
            return
        try:
            import io
            import cv2
            import numpy as np
            from PIL import Image
            t0 = time.time()
            img = Image.open(io.BytesIO(data))
            img.draft("RGB", (1000, 1000))  # JPEG gleich verkleinert dekodieren: viel schneller
            img = img.convert("L")
            img.thumbnail((800, 800))
            w, h = img.size
            gray = cv2.equalizeHist(np.asarray(img))
            cascade = State.cascade
            if cascade is None:
                cascade = State.cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
                if cascade.empty():
                    State.faces = False
                    raise RuntimeError("Cascade-Datei fehlt (OpenCV 5?). Installieren: pip install \"opencv-python-headless<5\"")
            found = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(max(24, w // 30), max(24, w // 30)))
            boxes = sorted(((int(x), int(y), int(bw), int(bh)) for x, y, bw, bh in found), key=lambda b: -b[2] * b[3])[:20]
            text = ";".join(f"{x / w:.4f},{y / h:.4f},{bw / w:.4f},{bh / h:.4f}" for x, y, bw, bh in boxes)
            (State.photos / f"{token}.faces").write_text(text, encoding="ascii")
            say(f"  Gesichter: {len(boxes)} ({time.time() - t0:.2f} s)")
        except Exception as e:  # noqa: BLE001  ohne OpenCV oder bei Fehlern: Foto wird in der Mitte zugeschnitten
            say(f"  (keine Gesichtserkennung: {e})")

    @staticmethod
    def save_photo(data, src="laptop"):
        token = secrets.token_urlsafe(16)
        State.photos.mkdir(exist_ok=True)
        (State.photos / f"{token}.jpg").write_bytes(data)
        Handler.make_visitor_copy(token, data)
        Handler.find_faces(token, data)
        State.latest_token = token
        say(f"  Foto gespeichert ({'Handy' if src == 'phone' else 'Laptop-Kamera'})")
        return token

    # ---------- Anfragen ----------
    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "ngrok-skip-browser-warning")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/info":
            if not self.local_only():
                return self.reply_json(403, {"error": "nur lokal"})
            return self.reply_json(200, {"public_url": State.public_url, "ttl": State.ttl, "lan_url": lan_url(), "tls": State.tls})

        if path == "/status":
            if not self.local_only():
                return self.reply_json(403, {"error": "nur lokal"})
            with State.cond:
                State.laptop_page_seen = time.time()
                latest = State.latest_token
                if latest and not (State.photos / f"{latest}.jpg").is_file():
                    latest = None  # inzwischen abgelaufen
                return self.reply_json(200, {
                    "phone": phone_connected(), "seq": State.seq, "token": State.last_token,
                    "latest": latest, "tunnel": State.public_url is not None,
                    "camera_selection": State.camera_selection,
                    "trigger_key": State.trigger_key,
                })

        if path == "/laptop-commands":
            if not self.local_only():
                return self.reply_json(403, {"error": "nur lokal"})
            with State.cond:
                commands, State.laptop_commands = State.laptop_commands, []
            return self.reply_json(200, {"commands": commands})

        if path == "/stream":  # Livebild des Handys als Motion-JPEG
            if not self.local_only():
                return self.reply_json(403, {"error": "nur lokal"})
            return self.stream()

        if path == "/remote/state":
            if not self.remote_ok():
                return self.reply_json(403, {"error": "Schlüssel falsch oder Zugriff nicht erlaubt"})
            photos = [{k: p[k] for k in ("token", "size", "age", "left")} for p in list_photos()]
            with State.cond:
                laptop = time.time() - State.laptop_page_seen <= 5
            return self.reply_json(200, {"photos": photos, "phone": phone_connected(), "laptop": laptop,
                                         "tunnel": State.public_url is not None, "ttl": State.ttl})

        m = re.fullmatch(r"/remote/photo/([^/]+)", path)
        if m:
            if not self.remote_ok():
                return self.reply_json(403, {"error": "Schlüssel falsch oder Zugriff nicht erlaubt"})
            token = m.group(1)
            if not TOKEN_RE.match(token):
                return self.reply_json(404, {"error": "nicht gefunden"})
            for ext, ctype in (("webp", "image/webp"), ("jpg", "image/jpeg")):
                try:
                    return self.reply(200, (State.photos / f"{token}.{ext}").read_bytes(), ctype)
                except OSError:
                    continue
            return self.reply_json(404, {"error": "nicht gefunden"})

        m = re.fullmatch(r"/logo/(quer|hochkant)\.svg", path)
        if m:
            logo_path = ROOT / f"logo-{m.group(1)}.svg"
            try:
                data = logo_path.read_bytes()
            except OSError:
                return self.reply_json(404, {"error": "Logo nicht gefunden"})
            self.extra = {"Cache-Control": "public, max-age=300"}  # Logo ändert sich selten: 5 Minuten im Handy merken
            return self.reply(200, data, "image/svg+xml")

        m = re.fullmatch(r"/img/([^/]+)", path)
        if m:
            token = m.group(1)
            if not TOKEN_RE.match(token):
                return self.reply_json(404, {"error": "nicht gefunden"})
            ctype = "image/jpeg"
            try:
                if not (State.photos / f"{token}.jpg").is_file():
                    raise OSError  # Original weg = abgelaufen/gelöscht
                try:
                    data = (State.photos / f"{token}.webp").read_bytes()
                    ctype = "image/webp"
                except OSError:
                    data = (State.photos / f"{token}.jpg").read_bytes()
            except OSError:
                return self.reply_json(404, {"error": "nicht gefunden"})
            self.extra = {}
            try:
                faces = (State.photos / f"{token}.faces").read_text(encoding="ascii")
                if re.fullmatch(r"[0-9.,;]{0,2000}", faces):
                    self.extra["X-Faces"] = faces
            except OSError:
                pass
            try:
                left = int(State.ttl - (time.time() - (State.photos / f"{token}.jpg").stat().st_mtime))
                self.extra["X-Expires-In"] = str(max(0, left))
            except OSError:
                pass
            t0 = time.time()
            self.reply(200, data, ctype)
            if self.kind() == "remote":  # Abrufe über den Tunnel im Protokoll (hilft bei langsamen Tunneln)
                say(f"  Foto abgerufen: {len(data) // 1024} KB in {time.time() - t0:.1f} s")
            return

        # Seiten ausliefern: Laptop alles, Handy im WLAN nur die Handy-Seite
        k = self.kind()
        if k in ("local", "lan") and self.host_ok(k):
            name = "laptop.html" if path == "/" else path.lstrip("/")
            if k == "lan" and name not in LAN_FILES:
                return self.reply_json(404, {"error": "nicht gefunden"})
            p = (ROOT / name).resolve()
            if p.suffix in STATIC_TYPES and p.is_file() and ROOT in p.parents:
                return self.reply(200, p.read_bytes(), STATIC_TYPES[p.suffix])
        return self.reply_json(404, {"error": "nicht gefunden"})

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        last = -1
        try:
            while not State.stopping:
                with State.cond:
                    State.cond.wait_for(lambda: State.frame_id != last or State.stopping, timeout=1.0)
                    frame, last = State.frame, State.frame_id
                    alive = phone_connected()
                if not alive:
                    break
                if frame:
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(frame))
                    self.wfile.write(frame)
                    self.wfile.write(b"\r\n")
                    self.wfile.flush()
        except OSError:
            pass

    def do_POST(self):
        path = urlparse(self.path).path

        if path == "/camera-devices":
            if not self.local_only():
                return self.reply_json(403, {"error": "nur lokal"})
            body = self.read_body(16384)
            if body is None:
                return
            try:
                payload = json.loads(body)
            except (ValueError, TypeError):
                return self.reply_json(400, {"error": "ungültige Kameraliste"})
            devices = payload.get("devices") if isinstance(payload, dict) else None
            if not isinstance(devices, list) or len(devices) > 32:
                return self.reply_json(400, {"error": "ungültige Kameraliste"})
            clean_devices = []
            seen = set()
            for device in devices:
                if not isinstance(device, dict):
                    return self.reply_json(400, {"error": "ungültige Kamera"})
                device_id = device.get("deviceId")
                label = device.get("label", "")
                if (not isinstance(device_id, str) or not device_id or len(device_id) > 512
                        or not isinstance(label, str) or len(label) > 160):
                    return self.reply_json(400, {"error": "ungültige Kamera"})
                if device_id not in seen:
                    clean_devices.append({"deviceId": device_id, "label": label})
                    seen.add(device_id)
            with State.cond:
                State.camera_devices = clean_devices
                if (State.camera_selection.startswith("device:")
                        and State.camera_selection[7:] not in seen):
                    State.camera_selection = "auto"
                    say("Ausgewählte Kamera nicht mehr verfügbar; Automatik wird verwendet.")
            return self.reply_json(200, {"ok": True})

        if path == "/camera-selection":
            if not self.local_only():
                return self.reply_json(403, {"error": "nur lokal"})
            body = self.read_body(1024)
            if body is None:
                return
            try:
                selection = json.loads(body).get("selection")
            except (ValueError, AttributeError):
                selection = None
            if selection != "auto":
                return self.reply_json(400, {"error": "ungültige Kameraauswahl"})
            with State.cond:
                State.camera_selection = "auto"
            say("Kameraquelle auf Automatik zurückgesetzt.")
            return self.reply_json(200, {"ok": True})

        if path == "/upload":  # Foto der Laptop-Kamera
            if not self.local_only():
                return self.reply_json(403, {"error": "nur lokal"})
            data = self.read_jpeg(MAX_PHOTO)
            if data is None:
                return
            token = self.save_photo(data)
            return self.reply_json(200, {"token": token, "expires_in": State.ttl})

        if path == "/phone/frame":  # Livebild-Einzelbild vom Handy; Antwort enthält Befehle vom Laptop
            if not self.phone_ok():
                return self.reply_json(403, {"error": "Schlüssel falsch oder Zugriff nicht erlaubt"})
            data = self.read_jpeg(MAX_FRAME)
            if data is None:
                return
            with State.cond:
                State.phone_seen = time.time()
                State.frame = data
                State.frame_id += 1
                cmds, State.cmds = State.cmds, []
                State.cond.notify_all()
            return self.reply_json(200, {"cmds": cmds})

        if path == "/phone/photo":  # Foto in voller Größe vom Handy
            if not self.phone_ok():
                return self.reply_json(403, {"error": "Schlüssel falsch oder Zugriff nicht erlaubt"})
            data = self.read_jpeg(MAX_PHOTO)
            if data is None:
                return
            token = self.save_photo(data, "phone")
            with State.cond:
                State.phone_seen = time.time()
                State.seq += 1
                State.last_token = token
            return self.reply_json(200, {"ok": True})

        if path == "/remote/shoot":
            if not self.remote_ok():
                return self.reply_json(403, {"error": "Schlüssel falsch oder Zugriff nicht erlaubt"})
            self.read_body(1024)
            try:
                admin_shoot()
            except ValueError as e:
                return self.reply_json(409, {"error": str(e)})
            return self.reply_json(200, {"ok": True})

        if path == "/remote/delete":
            if not self.remote_ok():
                return self.reply_json(403, {"error": "Schlüssel falsch oder Zugriff nicht erlaubt"})
            body = self.read_body(65536)
            if body is None:
                return
            try:
                payload = json.loads(body)
            except (ValueError, TypeError):
                return self.reply_json(400, {"error": "ungültige Anfrage"})
            if not isinstance(payload, dict):
                return self.reply_json(400, {"error": "ungültige Anfrage"})
            if payload.get("all") is True:
                n = admin_delete(None)
            elif isinstance(payload.get("tokens"), list) and all(isinstance(t, str) for t in payload["tokens"]):
                n = admin_delete(payload["tokens"][:200])
            else:
                return self.reply_json(400, {"error": "tokens oder all fehlt"})
            return self.reply_json(200, {"deleted": n})

        if path == "/cmd":  # Befehl vom Laptop an das Handy
            if not self.local_only():
                return self.reply_json(403, {"error": "nur lokal"})
            body = self.read_body(1024)
            if body is None:
                return
            try:
                cmd = json.loads(body).get("cmd")
            except (ValueError, AttributeError):
                cmd = None
            if cmd not in ALLOWED_CMDS:
                return self.reply_json(400, {"error": "unbekannter Befehl"})
            with State.cond:
                if not phone_connected():
                    return self.reply_json(409, {"error": "kein Handy verbunden"})
                State.cmds.append(cmd)
            return self.reply_json(200, {"ok": True})

        return self.reply_json(404, {"error": "nicht gefunden"})


class Server(ThreadingHTTPServer):
    """HTTP-Server, optional mit TLS (Handshake erst im Verbindungs-Thread, blockiert also nie den Annahme-Thread)."""
    ctx = None
    force_remote = False

    def get_request(self):
        sock, addr = super().get_request()
        if self.ctx:
            sock = self.ctx.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        return sock, addr

    def handle_error(self, request, client_address):
        # abgebrochene Verbindungen, abgelehnte Zertifikate usw. sind normal und nicht interessant
        if isinstance(sys.exc_info()[1], OSError):
            return
        super().handle_error(request, client_address)


def cleanup_loop():
    while not State.stopping:
        now = time.time()
        if State.photos.is_dir():
            n = 0
            for f in [f for e in PHOTO_EXTS for f in State.photos.glob("*." + e)]:
                try:
                    if now - f.stat().st_mtime > State.ttl:
                        f.unlink()
                        n += 1
                except OSError:
                    pass
            if n:
                say(f"  {n} abgelaufene(s) Foto(s) gelöscht")
        on = phone_connected()
        if on != State.was_phone:
            State.was_phone = on
            say("  Handy verbunden" if on else "  Handy getrennt")
        time.sleep(5)


# ---------- Netzwerk ----------
def detect_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # es wird nichts gesendet, nur die Route bestimmt
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return None


def load_key(cli_key):
    f = DATA_DIR / ".pairkey"
    if cli_key:
        if not KEY_RE.match(cli_key):
            sys.exit("--key: nur Buchstaben, Ziffern, _ und -, 6 bis 64 Zeichen")
        return cli_key
    try:
        k = f.read_text().strip()
        if KEY_RE.match(k):
            return k
    except OSError:
        pass
    k = secrets.token_urlsafe(9)
    try:
        f.write_text(k)
    except OSError:
        pass
    return k


# ---------- Zertifikat für das Handy (https) ----------
def _pip(args_):
    """pip ausführen (mit den Varianten, die je nach Python-Installation nötig sind)."""
    for extra in ([], ["--break-system-packages"], ["--user"]):
        r = subprocess.run([sys.executable, "-m", "pip"] + args_ + extra, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0:
            return True
    return False


def ensure_package(name, pip_name=None, why="", auto_install=True):
    """Python-Paket importieren; fehlt es, automatisch per pip installieren. True, wenn danach vorhanden."""
    import importlib
    try:
        importlib.import_module(name)
        return True
    except ImportError:
        if not auto_install:
            return False
    pip_name = pip_name or name
    say(f"Installiere '{pip_name}' (einmalig{', ' + why if why else ''}) …")
    ok = _pip(["install", "--quiet", pip_name])
    if not ok:  # pip selbst fehlt? Dann nachinstallieren und noch einmal versuchen
        subprocess.run([sys.executable, "-m", "ensurepip", "--upgrade"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ok = _pip(["install", "--quiet", pip_name])
    importlib.invalidate_caches()
    try:
        importlib.import_module(name)
        return True
    except ImportError:
        say(f"!! '{pip_name}' konnte nicht installiert werden (Internet? Manuell: pip install \"{pip_name}\")")
        return False


def ensure_tkinter(auto_install=True):
    """tkinter (für das Admin-Fenster). Windows/macOS-Python bringen es mit, bei Linux/Homebrew wird nachinstalliert."""
    try:
        import tkinter  # noqa: F401
        return True
    except ImportError:
        if not auto_install:
            return False
    cmds = []
    ver = f"{sys.version_info.major}.{sys.version_info.minor}"
    if sys.platform.startswith("linux") and shutil.which("apt-get"):
        pre = [] if (hasattr(os, "geteuid") and os.geteuid() == 0) else (["sudo", "-n"] if shutil.which("sudo") else None)
        if pre is not None:
            cmds.append(pre + ["apt-get", "install", "-y", "python3-tk"])
    elif sys.platform.startswith("linux") and shutil.which("dnf"):
        cmds.append(([] if (hasattr(os, "geteuid") and os.geteuid() == 0) else ["sudo", "-n"]) + ["dnf", "install", "-y", "python3-tkinter"])
    elif sys.platform == "darwin" and shutil.which("brew"):
        cmds.append(["brew", "install", f"python-tk@{ver}"])
    for cmd in cmds:
        say("Installiere tkinter für das Admin-Fenster (" + " ".join(cmd[-2:]) + ") …")
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        except (OSError, subprocess.SubprocessError):
            continue
        import importlib
        importlib.invalidate_caches()
        try:
            import tkinter  # noqa: F401,F811
            return True
        except ImportError:
            pass
    return False


def ensure_cert(ip, auto_install):
    """Erzeugt (falls nötig) ein selbstsigniertes Zertifikat für die WLAN-Adresse. Gibt (cert, key) oder None."""
    d = DATA_DIR / "certs"
    cert_f, key_f, ip_f = d / "cert.pem", d / "key.pem", d / "ip.txt"
    try:
        fresh = (cert_f.is_file() and key_f.is_file() and ip_f.read_text() == str(ip)
                 and time.time() - cert_f.stat().st_mtime < 300 * 86400)
    except OSError:
        fresh = False
    if fresh:
        return str(cert_f), str(key_f)
    if not ensure_package("cryptography", why="für das https-Zertifikat", auto_install=auto_install):
        return None
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Foto-Aktion")])
    now = datetime.datetime.now(datetime.timezone.utc)
    san = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    if ip:
        san.append(x509.IPAddress(ipaddress.ip_address(ip)))
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .sign(key, hashes.SHA256()))
    d.mkdir(exist_ok=True)
    key_f.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    cert_f.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    ip_f.write_text(str(ip))
    return str(cert_f), str(key_f)


# ---------- Cloudflare-Tunnel ----------
CF_ASSETS = {
    ("windows", "amd64"): "cloudflared-windows-amd64.exe",
    ("windows", "386"): "cloudflared-windows-386.exe",
    ("linux", "amd64"): "cloudflared-linux-amd64",
    ("linux", "arm64"): "cloudflared-linux-arm64",
    ("linux", "arm"): "cloudflared-linux-arm",
    ("darwin", "amd64"): "cloudflared-darwin-amd64.tgz",
    ("darwin", "arm64"): "cloudflared-darwin-arm64.tgz",
}


def find_cloudflared():
    exe = shutil.which("cloudflared")
    if exe:
        return exe
    local = ROOT / "bin" / ("cloudflared.exe" if platform.system() == "Windows" else "cloudflared")
    return str(local) if local.is_file() else None


def find_ngrok():
    exe = shutil.which("ngrok")
    if exe:
        return exe
    filename = "ngrok.exe" if platform.system() == "Windows" else "ngrok"
    local = ROOT / "bin" / filename
    if local.is_file():
        return str(local)
    if platform.system() == "Windows":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            packages = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
            for package in packages.glob("Ngrok.Ngrok_*"):
                candidate = package / "ngrok.exe"
                if candidate.is_file():
                    return str(candidate)
    return None


def install_cloudflared():
    """Lädt cloudflared von der offiziellen GitHub-Release-Seite nach ./bin. Gibt den Pfad oder None."""
    arch = {"x86_64": "amd64", "amd64": "amd64", "arm64": "arm64", "aarch64": "arm64",
            "armv7l": "arm", "armv6l": "arm", "i386": "386", "i686": "386", "x86": "386"}.get(platform.machine().lower())
    asset = CF_ASSETS.get((platform.system().lower(), arch))
    if not asset:
        say(f"!! Für dieses System ({platform.system()} {platform.machine()}) gibt es keinen automatischen Download.")
        return None
    url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/{asset}"
    bindir = ROOT / "bin"
    bindir.mkdir(exist_ok=True)
    target = bindir / ("cloudflared.exe" if platform.system() == "Windows" else "cloudflared")
    tmp = bindir / (asset + ".part")
    say(f"Lade cloudflared herunter (einmalig, ca. 40 MB) …\n  {url}")
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as out:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            nxt = 10
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if total and done * 100 // total >= nxt:
                    say(f"  {nxt} %")
                    nxt += 10
        if asset.endswith(".tgz"):
            with tarfile.open(tmp) as tf:
                member = next((m for m in tf.getmembers() if Path(m.name).name == "cloudflared" and m.isfile()), None)
                if member is None:
                    raise RuntimeError("cloudflared nicht im Archiv gefunden")
                with tf.extractfile(member) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            tmp.unlink()
        else:
            tmp.replace(target)
        target.chmod(0o755)
    except Exception as e:  # noqa: BLE001 - jede Art von Fehler soll nur zu einer Meldung führen
        say(f"!! Download fehlgeschlagen: {e}")
        try:
            tmp.unlink()
        except OSError:
            pass
        return None
    say("  cloudflared installiert in ./bin")
    return str(target)


SSH_URL_RE = re.compile(r"https://(?!admin\.)[a-z0-9.-]+\.(?:lhr\.life|localhost\.run)\b")


def run_tunnel_process(kind, cmd):
    """Einen Tunnel-Prozess starten und überwachen, bis er endet. Gibt (war_bereit, letzte_Zeilen) zurück."""
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace")
    except OSError as e:
        return False, [f"{kind} lässt sich nicht starten: {e}"]
    State.tunnel_proc = proc
    say(f"  Versuche Tunnel über {kind} …")
    pattern = {
        "cloudflared": URL_RE,
        "ngrok": NGROK_URL_RE,
        "ssh": SSH_URL_RE,
    }[kind]
    url = None
    timer = None
    got_url = []

    def watchdog(p=proc):
        # Kommt innerhalb von 45 s keine Adresse, den Versuch abbrechen (z. B. Verbindung wird still verworfen)
        if not got_url and p.poll() is None:
            say(f"!! {kind}: nach 45 s keine Adresse erhalten, Versuch wird abgebrochen.")
            try:
                p.kill()
            except OSError:
                pass

    wd = threading.Timer(45, watchdog)
    wd.daemon = True
    wd.start()
    published = []
    last_lines = []

    def publish(u, p=proc):
        if p.poll() is None and not State.stopping:
            State.public_url = u
            published.append(u)
            say(f"  Tunnel bereit ({kind}): {u}")

    for line in proc.stdout:
        line = line.strip()
        if line:
            last_lines = (last_lines + [line])[-4:]
        m = pattern.search(line)
        if m and not url:
            url = m.group(0)
            got_url.append(url)
            if kind == "cloudflared":
                # sobald der Tunnel „registered“ meldet, gilt er als bereit; sonst nach 15 s trotzdem
                timer = threading.Timer(15, publish, args=(url,))
                timer.daemon = True
                timer.start()
            else:
                publish(url)
        if url and kind == "cloudflared" and "egistered tunnel connection" in line:
            publish(url)
    wd.cancel()
    if timer:
        timer.cancel()
    State.public_url = None
    return bool(published), last_lines


def tunnel_loop(exes, port, order):
    """Hält einen Tunnel am Laufen. Reihenfolge der Anbieter laut `order` (z. B. ngrok, cloudflared), zuletzt ssh
    (localhost.run). Ein Anbieter, der abgelehnt wurde (z. B. Cloudflare 429), wird eine Weile übersprungen.
    Bei Abbruch wird neu gestartet (die Adresse ändert sich dann).
    exes: {"ngrok": Pfad, "cloudflared": Pfad}"""
    ssh = shutil.which("ssh")
    providers = [k for k in order if exes.get(k)]
    if ssh:
        providers.append("ssh")
    blocked = {}  # Anbieter -> Zeitpunkt, bis zu dem er übersprungen wird
    delay = 3
    while not State.stopping:
        State.public_url = None
        ran_ok = False
        now = time.time()
        for kind in [k for k in providers if blocked.get(k, 0) <= now]:
            if State.stopping:
                return
            if kind == "cloudflared":
                cmd = [exes[kind], "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"]
            elif kind == "ngrok":
                cmd = [exes[kind], "http", "--log", "stdout", "--log-format", "logfmt", f"http://127.0.0.1:{port}"]
            else:
                cmd = [ssh, "-v", "-T", "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=30",
                       "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=15", "-R", f"80:127.0.0.1:{port}",
                       "nokey@localhost.run"]
            ok, lines = run_tunnel_process(kind, cmd)
            if State.stopping:
                return
            if ok:  # lief eine Weile: diesen Anbieter beim nächsten Mal zuerst versuchen
                ran_ok = True
                providers.remove(kind)
                providers.insert(0, kind)
                break
            say(f"!! Tunnel über {kind} konnte nicht aufgebaut werden. Letzte Meldungen:")
            for ln in lines or ["(keine Ausgabe)"]:
                say("   " + ln[:200])
            text = " ".join(lines).lower()
            pause = 60
            if " 429" in text or "too many" in text:
                # Cloudflare begrenzt die Anfragen pro Anschluss; häufiges Nachfragen verlängert die Sperre nur
                pause = 900
                say(f"   Hinweis: {kind} hat zu viele Anfragen von diesem Anschluss abgelehnt (429). Dieser Weg wird 15 Minuten ausgesetzt.")
            elif "authtoken" in text or "err_ngrok_4018" in text or "authentication failed" in text:
                pause = 3600
                say("   Hinweis: ngrok braucht ein Konto: ngrok config add-authtoken <TOKEN> (https://dashboard.ngrok.com). Wird 1 Stunde ausgesetzt.")
            elif kind == "cloudflared" and "trycloudflare.com" in text and ("timeout" in text or "deadline" in text):
                say("   Hinweis: cloudflared erreicht api.trycloudflare.com nicht (Netz/Firewall/VPN/Proxy).")
            blocked[kind] = time.time() + pause
        if ran_ok:
            delay = 3
            say("!! Tunnel wurde beendet, neuer Versuch in 3 s …")
            time.sleep(3)
            continue
        if not ssh and not any(exes.values()):
            return
        # Wartezeit bis zum nächsten möglichen Versuch (kürzester Sperr-Ablauf), höchstens 2 Minuten
        now = time.time()
        waits = [blocked[k] - now for k in providers if blocked.get(k, 0) > now]
        delay = min(max(delay * 2, 5), 60)
        if waits and min(waits) > delay:
            delay = min(min(waits), 120)
        if not ssh:
            say("   Tipp: Mit OpenSSH (Windows 10/11: Einstellungen → Optionale Features → OpenSSH-Client) gibt es einen zweiten Tunnel-Weg ohne Konto.")
        say(f"!! Kein Tunnel möglich, neuer Versuch in {int(delay)} s …")
        for _ in range(int(delay * 2)):  # in kleinen Schritten warten, damit Beenden sofort klappt
            if State.stopping:
                return
            time.sleep(0.5)


def admin_snapshot():
    """Daten für das Admin-Fenster."""
    photos = list_photos()
    with State.cond:
        camera_devices = list(State.camera_devices)
        camera_selection = State.camera_selection
        default_camera_selection = State.default_camera_selection
    return {"phone": phone_connected(), "tunnel": State.public_url, "lan_url": lan_url(), "tls": State.tls,
            "ttl": State.ttl, "photos": photos, "log": list(LOG), "camera_devices": camera_devices,
            "camera_selection": camera_selection, "default_camera_selection": default_camera_selection,
            "trigger_key": State.trigger_key, "remote_url": remote_url()}


def admin_select_camera(selection):
    """Wählt Automatik, das WLAN-Handy oder eine im Laptop-Browser erkannte Kamera."""
    with State.cond:
        if not isinstance(selection, str):
            raise ValueError("Ungültige Kameraauswahl.")
        selected_device = next((device for device in State.camera_devices
                                if selection == "device:" + device["deviceId"]), None)
        if selection not in ("auto", "wifi") and selected_device is None:
            raise ValueError("Kamera ist nicht verfügbar.")
        State.camera_selection = selection
        if selection == "auto":
            label = "Automatik"
        elif selection == "wifi":
            label = "Handy über WLAN"
        else:
            label = selected_device["label"] or "Laptop-Kamera"
    say(f"Kameraquelle gewählt: {label}")


def save_settings():
    """Schreibt die lokalen Einstellungen (Standardkamera, Funk-Auslöser). Fehler als ValueError."""
    tmp = CAMERA_SETTINGS_FILE.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps({"default_camera": State.default_camera_selection,
                                   "trigger_key": State.trigger_key}), encoding="utf-8")
        os.replace(tmp, CAMERA_SETTINGS_FILE)
    except OSError as e:
        raise ValueError(f"Einstellung konnte nicht gespeichert werden: {e}") from e


def admin_set_default_camera(selection):
    """Speichert die Standardkamera lokal und aktiviert sie sofort."""
    with State.cond:
        if not isinstance(selection, str):
            raise ValueError("Ungültige Kameraauswahl.")
        selected_device = next((device for device in State.camera_devices
                                if selection == "device:" + device["deviceId"]), None)
        if selection not in ("auto", "wifi") and selected_device is None:
            raise ValueError("Kamera ist nicht verfügbar. Öffne zuerst die Laptop-Seite und erlaube den Kamerazugriff.")
        previous = State.default_camera_selection
        State.default_camera_selection = selection
        try:
            save_settings()
        except ValueError:
            State.default_camera_selection = previous
            raise
        State.camera_selection = selection
    say("Standardkamera gespeichert: " + selection)


def admin_set_trigger_key(info):
    """Funk-Auslöser: Taste speichern (dict mit key/keysym/label) oder None zum Entfernen."""
    if info is not None:
        if (not isinstance(info, dict) or not all(isinstance(info.get(k), str) and 0 < len(info[k]) <= 40
                                                  for k in ("key", "keysym", "label"))
                or info["key"] == "Enter"):
            raise ValueError("Ungültige Taste.")
        info = {k: info[k] for k in ("key", "keysym", "label")}
    with State.cond:
        previous = State.trigger_key
        State.trigger_key = info
        try:
            save_settings()
        except ValueError:
            State.trigger_key = previous
            raise
    say("Funk-Auslöser: " + (f"Taste „{info['label']}“ angelernt" if info else "entfernt"))


def admin_shoot():
    """Fordert die geöffnete Laptop-Seite auf, ein Foto auszulösen."""
    with State.cond:
        if time.time() - State.laptop_page_seen > 5:
            raise ValueError("Laptop-Seite ist nicht geöffnet oder nicht erreichbar.")
        if "shoot" not in State.laptop_commands:
            State.laptop_commands.append("shoot")
    say("Admin: Auslösen angefordert")


def admin_delete(tokens=None):
    """Fotos löschen: Liste von Tokens oder None für alle."""
    if tokens is None:
        files = [f for e in PHOTO_EXTS for f in State.photos.glob("*." + e)] if State.photos.is_dir() else []
    else:
        files = [State.photos / f"{t}.{e}" for t in tokens if TOKEN_RE.match(t) for e in PHOTO_EXTS]
    n = 0
    for f in files:
        try:
            f.unlink()
            n += 1
        except OSError:
            pass
    say(f"  Admin: {n} Foto(s) gelöscht")
    return n


def run_admin_window(auto_install=True):
    """Admin-Fenster (tkinter) im Hauptthread. Gibt False zurück, wenn es nicht möglich ist."""
    if not ensure_tkinter(auto_install):
        say("!! Kein Admin-Fenster: tkinter fehlt. Windows/macOS: Python von python.org installieren (mit tkinter); Linux: sudo apt install python3-tk")
        return False
    sys.path.insert(0, str(ROOT))
    say("Admin-Fenster wird vorbereitet (beim ersten Start werden Pakete installiert, das kann ca. 30 Sekunden dauern) …")
    try:
        import admin_gui
        admin_gui.run({
            "snapshot": admin_snapshot, "title": "Foto-Aktion", "delete": admin_delete,
            "select_camera": admin_select_camera, "set_default_camera": admin_set_default_camera,
            "set_trigger_key": admin_set_trigger_key,
            "shoot": admin_shoot,
            "install": lambda name, pip_name=None: ensure_package(name, pip_name, "für das Admin-Fenster", auto_install),
        })
    except KeyboardInterrupt:
        raise
    except Exception as e:  # noqa: BLE001 - der Server soll auch ohne Fenster weiterlaufen
        import traceback
        if type(e).__name__ == "NoDisplay":
            say(f"!! Kein Admin-Fenster möglich: {e}")
        else:
            say("!! Admin-Fenster ist abgestürzt (der Server läuft weiter):")
            say(traceback.format_exc())
        return False
    return True


def main():
    ap = argparse.ArgumentParser(description="Foto-Server für die Foto-Aktion")
    ap.add_argument("--port", type=int, default=8765, help="Port der Laptop-Seite (nur lokal)")
    ap.add_argument("--tunnel-port", type=int, default=8767, help="Interner Port nur für den Tunnel (nur Fotos per Token)")
    ap.add_argument("--phone-port", type=int, default=8766, help="Port für das Handy im WLAN (https)")
    ap.add_argument("--ttl", type=float, default=10, help="Minuten, nach denen Fotos gelöscht werden (Standard 10)")
    ap.add_argument("--visitor-size", type=int, default=2560, help="Längste Seite der WebP-Kopie für Besucher in Pixeln (Standard 2560, 0 = Original-JPEG ausliefern)")
    ap.add_argument("--visitor-quality", type=int, default=85, help="WebP-Qualität der Besucher-Kopie 1-100 (Standard 85)")
    ap.add_argument("--no-faces", action="store_true", help="Keine Gesichtserkennung: Hochkant wird immer aus der Bildmitte geschnitten")
    ap.add_argument("--origin", default="https://schnax3.github.io", help="Adresse der GitHub-Pages-Seite (nur Domain)")
    ap.add_argument("--public-url", help="Eigene https-Adresse statt des automatischen Tunnels (z. B. Tailscale Funnel)")
    ap.add_argument("--tunnel-provider", choices=("cloudflare", "ngrok"), default="ngrok",
                    help="Tunnel-Anbieter (Standard: ngrok; benötigt Installation und Authtoken)")
    ap.add_argument("--no-tunnel", action="store_true", help="Keinen Tunnel starten")
    ap.add_argument("--no-lan", action="store_true", help="Kein Handy im WLAN zulassen")
    ap.add_argument("--lan-ip", help="IP-Adresse des Laptops im WLAN, falls die automatische Erkennung falsch liegt")
    ap.add_argument("--key", help="Schlüssel für die Handy-Kopplung (Standard: zufällig, in .pairkey gespeichert)")
    ap.add_argument("--no-install", action="store_true", help="Nichts automatisch herunterladen/installieren")
    ap.add_argument("--no-browser", action="store_true", help="Laptop-Seite nicht automatisch im Browser öffnen")
    ap.add_argument("--no-admin", action="store_true", help="Kein Admin-Fenster öffnen")
    args = ap.parse_args()

    State.http_port = args.port
    State.phone_port = args.phone_port
    State.ttl = int(args.ttl * 60)
    State.faces = not args.no_faces
    if State.faces and not (ensure_package("cv2", "opencv-python-headless<5", why="für die Gesichtserkennung beim Hochkant-Zuschnitt", auto_install=not args.no_install)
                            and ensure_package("numpy", "numpy", why="für die Gesichtserkennung", auto_install=not args.no_install)):
        say("   Ohne OpenCV wird Hochkant aus der Bildmitte geschnitten.")
        State.faces = False
    State.visitor_size = max(0, args.visitor_size)
    State.visitor_quality = min(100, max(1, args.visitor_quality))
    if State.visitor_size and not ensure_package("PIL", "pillow", why="für die kleine Foto-Kopie zum Abruf", auto_install=not args.no_install):
        say("   Ohne Pillow wird das Original-JPEG ausgeliefert (größer, langsamer).")
    State.pages_origin = args.origin.rstrip("/")
    try:
        saved_settings = json.loads(CAMERA_SETTINGS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        saved_settings = {}
    except (OSError, ValueError) as e:
        say(f"!! Kameraeinstellungen konnten nicht gelesen werden: {e}")
        saved_settings = {}
    default_camera = saved_settings.get("default_camera", "auto") if isinstance(saved_settings, dict) else "auto"
    if (not isinstance(default_camera, str)
            or default_camera not in ("auto", "wifi")
            and not (default_camera.startswith("device:") and 7 < len(default_camera) <= 519)):
        say("!! Ungültige gespeicherte Standardkamera; Automatik wird verwendet.")
        default_camera = "auto"
    State.default_camera_selection = default_camera
    State.camera_selection = default_camera
    tk_info = saved_settings.get("trigger_key") if isinstance(saved_settings, dict) else None
    if (isinstance(tk_info, dict) and all(isinstance(tk_info.get(k), str) and 0 < len(tk_info[k]) <= 40
                                          for k in ("key", "keysym", "label")) and tk_info["key"] != "Enter"):
        State.trigger_key = {k: tk_info[k] for k in ("key", "keysym", "label")}
    State.photos.mkdir(exist_ok=True)
    State.key = load_key(args.key)
    State.remote_key = hmac.new(State.key.encode(), b"fernsteuerung", "sha256").hexdigest()[:24]
    State.lan_ip = None if args.no_lan else (args.lan_ip or detect_lan_ip())

    # Laptop-Seite: nur lokal erreichbar
    local = Server(("127.0.0.1", args.port), Handler)
    threading.Thread(target=local.serve_forever, daemon=True).start()
    threading.Thread(target=cleanup_loop, daemon=True).start()

    # Handy-Seite: im WLAN, mit https
    phone = None
    if not args.no_lan:
        cert = ensure_cert(State.lan_ip, not args.no_install)
        phone = Server(("0.0.0.0", args.phone_port), Handler)
        if cert:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(*cert)
            phone.ctx = ctx
            State.tls = True
        else:
            say("!! Kein https-Zertifikat möglich ('pip install cryptography'). Die Handy-Kamera funktioniert so nicht.")
        threading.Thread(target=phone.serve_forever, daemon=True).start()

    say(f"Foto-Server läuft (Fotos werden nach {args.ttl:g} Minuten gelöscht)")

    # Tunnel
    if args.public_url:
        State.public_url = args.public_url.rstrip("/")
    elif not args.no_tunnel:
        # Reihenfolge: gewählter Anbieter zuerst, dann der andere (falls vorhanden), zuletzt ssh (localhost.run)
        exes = {"ngrok": find_ngrok(), "cloudflared": find_cloudflared()}
        if not exes["cloudflared"] and not args.no_install:
            exes["cloudflared"] = install_cloudflared()
        order = ["ngrok", "cloudflared"] if args.tunnel_provider == "ngrok" else ["cloudflared", "ngrok"]
        if args.tunnel_provider == "ngrok" and not exes["ngrok"]:
            say("\n!! ngrok wurde nicht gefunden (installieren und Authtoken einrichten: https://ngrok.com/download).")
            say("   Es werden Cloudflare und ssh (localhost.run) als Ersatz verwendet.\n")
        if not any(exes.values()) and not shutil.which("ssh"):
            say("\n!! Kein Tunnelprogramm gefunden. Ohne Tunnel können Besucher ihr Foto nicht abholen.")
            say("   ngrok oder cloudflared installieren, den OpenSSH-Client aktivieren oder --public-url https://... angeben\n")
        else:
            # Tunnel zeigen auf einen eigenen Port, auf dem jede Anfrage als „von außen“ gilt (nur Fotos per Token)
            public = Server(("127.0.0.1", args.tunnel_port), Handler)
            public.force_remote = True
            threading.Thread(target=public.serve_forever, daemon=True).start()
            say("Starte Tunnel …")
            # Nicht warten: Laptop-Seite und Admin-Fenster öffnen sofort, der Tunnel baut sich im Hintergrund auf
            # (Status im Admin-Fenster; die Adresse erscheint dort und im Protokoll, sobald er steht).
            threading.Thread(target=tunnel_loop, args=(exes, args.tunnel_port, order), daemon=True).start()

    say()
    say(f"Laptop-Seite:  http://localhost:{args.port}/")
    if lan_url():
        say(f"Handy-Seite:   {lan_url()}   (QR dafür steht im Admin-Fenster)")
        say(f"Fernsteuerung: {remote_url()}   (zum Auslösen/Löschen vom eigenen Handy; QR im Admin-Fenster)")
    elif not args.no_lan:
        say("!! Keine WLAN-Adresse gefunden. Mit --lan-ip 192.168.x.x angeben.")
    if State.public_url:
        say(f"Abhol-Adresse (nur per Token): {State.public_url}")
    elif not args.no_tunnel:
        say("Der Tunnel startet im Hintergrund, die Abhol-Adresse erscheint gleich im Protokoll.")
    say("Beenden mit Strg+C\n")

    if not args.no_browser:
        try:
            webbrowser.open(f"http://localhost:{args.port}/")
        except Exception:  # noqa: BLE001
            pass

    try:
        # Admin-Fenster läuft im Hauptthread; wird es geschlossen (und bestätigt), endet der Server
        if args.no_admin or not run_admin_window(not args.no_install):
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        say("Beendet (Strg+C).")
    finally:
        State.stopping = True
        with State.cond:
            State.cond.notify_all()
        if State.tunnel_proc is not None:
            State.tunnel_proc.terminate()
        local.shutdown()
        if phone:
            phone.shutdown()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nBeendet.")
        sys.exit(0)
