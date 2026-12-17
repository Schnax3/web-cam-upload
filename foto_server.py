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
import hashlib
import hmac
import ipaddress
import json
import random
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
import zipfile
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import foto_analyse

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
    ".json": "application/json; charset=utf-8",
}
LAN_FILES = {"handy.html", "fern.html", "style.css", "theme.css", "config.js", "theme.js"}  # das darf ein Handy im WLAN laden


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
    """Prozessweiter Zustand für Anfrage-Threads, Tunnel-Worker und Admin-Fenster."""

    http_port = 8765
    phone_port = 8766
    tls = False
    ttl = 10 * 60
    faces = True          # Bildanalyse (Gesichter, Schärfe, Augen) mit OpenCV
    eye_retake = True     # bei geschlossenen Augen einmal automatisch neu aufnehmen
    visitor_size = 2560   # längste Seite der Abruf-Kopie (0 = keine Kopie, Original ausliefern)
    visitor_quality = 85
    was_phone = False
    photos = DATA_DIR / "photos"
    public_url = None
    pages_origin = "https://schnax3.github.io"
    key = ""
    lan_ip: str | None = None
    stopping = False
    cond = threading.Condition()
    phone_seen = 0.0
    frame: bytes | None = None
    frame_id = 0
    cmds = []
    camera_devices = []
    camera_selection = "auto"
    default_camera_selection = "auto"
    trigger_key = None   # Funk-Auslöser: {"key": JS-Tastenname, "keysym": Tk-Name, "label": Anzeige} oder None
    remote_key = ""      # Schlüssel der Fernsteuerungs-Seite (aus dem Handy-Schlüssel abgeleitet)
    base_ttl = 10 * 60   # Aufbewahrungszeit aus --ttl (ein Profil kann sie überschreiben)
    pin = None           # Lösch-PIN: {"salt": ..., "hash": ...} oder None
    pin_fails = 0
    pin_locked_until = 0.0
    hours = None         # Öffnungszeiten (Minuten seit Mitternacht: Beginn, Ende) oder None = immer geöffnet
    was_open = True
    profile = ""         # Name des aktiven Profils (Ordner in profiles/) oder ""
    profile_data = {}
    consent_dir = DATA_DIR / "consent"
    stats = {"taken": 0, "picked": set(), "up": 0, "down": 0, "voted": set(), "consent": 0}
    display_layout = "auto"
    winter_mode = False
    instance_id = secrets.token_urlsafe(8)
    update = None        # {"ahead": Anzahl neuer Änderungen auf GitHub, "message": letzte Beschreibung} oder None
    laptop_commands = []
    laptop_page_seen = 0.0
    seq = 0
    last_token: str | None = None  # letztes Foto vom Handy (zusammen mit seq)
    latest_token: str | None = None  # zuletzt gespeichertes Foto, egal von welcher Kamera
    tunnel_proc: subprocess.Popen[str] | None = None


def phone_connected():
    """Handy nur dann als verbunden ansehen, wenn aktuelle Vorschaubilder eintreffen."""
    return (time.time() - State.phone_seen) < PHONE_TIMEOUT


def lan_url():
    """Kopplungsadresse samt geheimem Schlüssel für den Admin-QR-Code bilden."""
    if not State.lan_ip:
        return None
    scheme = "https" if State.tls else "http"
    return f"{scheme}://{State.lan_ip}:{State.phone_port}/handy.html#{State.key}"


PHOTO_EXTS = ("jpg", "webp", "faces", "meta")  # Dateien, die zu einem Foto gehören (Original, Abruf-Kopie, Gesichter)


# ---------- Profile (eine Veranstaltung = ein Ordner profiles/<Name>/ mit profile.json und optional eigenen Logos) ----------
PROFILES_DIR = DATA_DIR / "profiles"
PROFILE_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")


def _clean_profile(raw):
    """Prüft profile.json und gibt nur bekannte Felder in erlaubter Form zurück. ValueError bei Unsinn."""
    if not isinstance(raw, dict):
        raise ValueError("profile.json muss ein Objekt sein")
    out = {}
    for key in ("frame_text", "frame_tag", "consent_text"):
        if key in raw:
            if not isinstance(raw[key], str) or len(raw[key]) > 600:
                raise ValueError(f"{key}: Text bis 600 Zeichen erwartet")
            out[key] = raw[key]
    for key in ("frame_date", "feedback"):
        if key in raw:
            if not isinstance(raw[key], bool):
                raise ValueError(f"{key}: true oder false erwartet")
            out[key] = raw[key]
    if "ttl_minutes" in raw:
        if not isinstance(raw["ttl_minutes"], (int, float)) or isinstance(raw["ttl_minutes"], bool) or not 0.05 <= raw["ttl_minutes"] <= 24 * 60:
            raise ValueError("ttl_minutes: Zahl zwischen 0.05 und 1440 erwartet")
        out["ttl_minutes"] = raw["ttl_minutes"]
    if "links" in raw:
        links = raw["links"]
        if not isinstance(links, list) or len(links) > 5:
            raise ValueError("links: Liste mit höchstens 5 Einträgen erwartet")
        clean = []
        for item in links:
            if (not isinstance(item, dict) or not isinstance(item.get("label"), str) or not isinstance(item.get("url"), str)
                    or not 0 < len(item["label"]) <= 40 or not re.fullmatch(r"https?://[^\s<>\"']{1,300}", item["url"])):
                raise ValueError("links: je {label, url} mit http(s)-Adresse erwartet")
            clean.append({"label": item["label"], "url": item["url"]})
        out["links"] = clean
    return out


def list_profiles():
    if not PROFILES_DIR.is_dir():
        return []
    return sorted(p.name for p in PROFILES_DIR.iterdir()
                  if p.is_dir() and PROFILE_NAME_RE.fullmatch(p.name) and (p / "profile.json").is_file())


def apply_profile(name):
    """Profil aktivieren ("" = keines). ValueError, wenn es fehlt oder ungültig ist."""
    if not name:
        State.profile, State.profile_data = "", {}
        State.ttl = State.base_ttl
        return
    if not PROFILE_NAME_RE.fullmatch(name):
        raise ValueError("Ungültiger Profilname.")
    try:
        raw = json.loads((PROFILES_DIR / name / "profile.json").read_text(encoding="utf-8"))
    except OSError:
        raise ValueError(f"Profil „{name}“ nicht gefunden (profiles/{name}/profile.json).") from None
    except ValueError as e:
        raise ValueError(f"profile.json von „{name}“ ist kein gültiges JSON: {e}") from None
    data = _clean_profile(raw)
    State.profile, State.profile_data = name, data
    State.ttl = int(data["ttl_minutes"] * 60) if "ttl_minutes" in data else State.base_ttl


def public_profile():
    """Was die Foto-Seite vom Profil sehen darf (überschreibt dort die Werte aus config.js)."""
    d = dict(State.profile_data)
    d.pop("ttl_minutes", None)
    d["name"] = State.profile
    return d


def logo_file(kind):
    """Logo des aktiven Profils, sonst das allgemeine im App-Ordner."""
    if State.profile:
        p = PROFILES_DIR / State.profile / f"logo-{kind}.svg"
        if p.is_file():
            return p
    return ROOT / f"logo-{kind}.svg"


# ---------- Lösch-PIN ----------
def _pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt.encode("ascii"), 100_000).hex()


def set_pin(pin):
    if not pin:
        State.pin = None
        return
    if not isinstance(pin, str) or not 3 <= len(pin) <= 32:
        raise ValueError("Die PIN braucht 3 bis 32 Zeichen.")
    salt = secrets.token_hex(8)
    State.pin = {"salt": salt, "hash": _pin_hash(pin, salt)}


def check_pin(pin):
    """True, wenn keine PIN gesetzt ist oder sie stimmt. Nach 5 Fehlversuchen 60 Sekunden gesperrt (ValueError)."""
    if State.pin is None:
        return True
    now = time.time()
    if now < State.pin_locked_until:
        raise ValueError(f"Zu viele falsche PINs. Bitte {int(State.pin_locked_until - now) + 1} s warten.")
    if isinstance(pin, str) and hmac.compare_digest(_pin_hash(pin, State.pin["salt"]), State.pin["hash"]):
        State.pin_fails = 0
        return True
    State.pin_fails += 1
    if State.pin_fails >= 5:
        State.pin_fails = 0
        State.pin_locked_until = now + 60
        say("!! 5 falsche PIN-Eingaben: Löschen 60 Sekunden gesperrt")
    return False


# ---------- Öffnungszeiten ----------
def parse_hours(text):
    """\"10:00-17:00\" -> (600, 1020); leer -> None. ValueError bei ungültiger Eingabe."""
    text = (text or "").strip()
    if not text:
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", text)
    if not m:
        raise ValueError("Öffnungszeiten als „10:00-17:00“ angeben (leer = immer geöffnet).")
    h1, m1, h2, m2 = map(int, m.groups())
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59:
        raise ValueError("Ungültige Uhrzeit.")
    a, b = h1 * 60 + m1, h2 * 60 + m2
    if a == b:
        raise ValueError("Beginn und Ende dürfen nicht gleich sein.")
    return (a, b)


def hours_text():
    if not State.hours:
        return ""
    a, b = State.hours
    return f"{a // 60:02d}:{a % 60:02d}-{b // 60:02d}:{b % 60:02d}"


def open_now(now=None):
    if not State.hours:
        return True
    t = now or datetime.datetime.now()
    minute = t.hour * 60 + t.minute
    a, b = State.hours
    return a <= minute < b if a < b else (minute >= a or minute < b)  # über Mitternacht möglich


def opens_text():
    return f"{State.hours[0] // 60:02d}:{State.hours[0] % 60:02d}" if State.hours else ""


def keep_awake():
    """Verhindert Standby/Bildschirmschoner, solange der Server läuft."""
    try:
        if sys.platform == "win32":
            import ctypes

            def loop():
                flags = 0x80000000 | 0x00000001 | 0x00000002  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
                while not State.stopping:
                    ctypes.windll.kernel32.SetThreadExecutionState(flags)  # gilt für diesen Thread, solange er lebt
                    time.sleep(30)
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            threading.Thread(target=loop, daemon=True).start()
        elif sys.platform == "darwin" and shutil.which("caffeinate"):
            subprocess.Popen(["caffeinate", "-dims", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif shutil.which("systemd-inhibit"):
            subprocess.Popen(["systemd-inhibit", "--what=idle:sleep", "--who=Foto-Server", "--why=Foto-Aktion läuft", "--mode=block",
                              "sh", "-c", f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 5; done"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            return False
        return True
    except Exception as e:  # noqa: BLE001
        say(f"  (Standby konnte nicht verhindert werden: {e})")
        return False


_rate = collections.deque(maxlen=120)


def rate_ok():
    """Grobe Bremse für öffentliche POST-Anfragen: höchstens 120 pro Minute insgesamt."""
    now = time.time()
    if len(_rate) == _rate.maxlen and now - _rate[0] < 60:
        return False
    _rate.append(now)
    return True


def stats_public():
    st = State.stats
    return {"taken": st["taken"], "picked": len(st["picked"]), "up": st["up"], "down": st["down"], "consent": st["consent"]}


def set_consent(token, on):
    """Einverständnis: Foto-Kopie dauerhaft im Ordner consent/ ablegen (an) oder entfernen (aus). Gibt den Zustand zurück."""
    target = State.consent_dir / f"{token}.jpg"
    if on:
        if not target.is_file():
            if sum(1 for _ in State.consent_dir.glob("*.jpg")) >= 5000 if State.consent_dir.is_dir() else False:
                raise ValueError("zu viele Fotos")
            State.consent_dir.mkdir(exist_ok=True)
            target.write_bytes((State.photos / f"{token}.jpg").read_bytes())
            State.stats["consent"] += 1
            say("  Einverständnis: Foto bleibt gespeichert (Ordner consent/)")
        return True
    try:
        target.unlink()
        State.stats["consent"] = max(0, State.stats["consent"] - 1)
        say("  Einverständnis zurückgezogen: Kopie gelöscht")
    except OSError:
        pass
    return False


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
            try:
                meta = json.loads(f.with_suffix(".meta").read_text(encoding="ascii"))
            except (OSError, ValueError):
                meta = None
            photos.append({"token": f.stem, "path": str(f), "size": st.st_size, "age": int(now - st.st_mtime),
                           "left": max(0, int(State.ttl - (now - st.st_mtime))), "hints": foto_analyse.hints(meta)})
    photos.sort(key=lambda p: p["age"])
    return photos


class Handler(BaseHTTPRequestHandler):
    server_version = "FotoServer"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30

    # ---------- Helfer ----------
    def setup(self):
        """TLS-Handshake mit kurzem Timeout im jeweiligen Anfrage-Thread ausführen."""
        if isinstance(self.request, ssl.SSLSocket):
            self.request.settimeout(10)
            self.request.do_handshake()  # Fehler (z. B. Zertifikat abgelehnt) landen leise in handle_error
        super().setup()

    def log_message(self, format, *args):
        """Die standardmäßige Protokollausgabe jedes HTTP-Aufrufs unterdrücken."""
        return

    # Anfragen klassifizieren, bevor lokale, WLAN- oder Tunnelrechte geprüft werden.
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
        port = getattr(self.server, "server_port", 0)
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
        """Steuerungs-Endpunkte nur für den lokalen Browser auf dem Laptop freigeben."""
        return self.kind() == "local" and self.host_ok("local") and self.origin_ok()

    def phone_ok(self):
        """Für Handy-Uploads lokale/WLAN-Herkunft und Kopplungsschlüssel verlangen."""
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
        """Begrenzte Antwort schreiben und Zusatzheader nur für diese Antwort verwenden."""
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
        """Anfragetext nur bei positiver, zulässiger deklarierter Größe lesen."""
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
        """Größenlimit des Endpunkts anwenden und Nicht-JPEG-Daten zurückweisen."""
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
            img.thumbnail((State.visitor_size, State.visitor_size), Image.Resampling.LANCZOS)  # nur verkleinern
            buf = io.BytesIO()
            img.save(buf, "WEBP", quality=State.visitor_quality, method=4)
            out = buf.getvalue()
            if len(out) < len(data):
                (State.photos / f"{token}.webp").write_bytes(out)
                say(f"  Abruf-Kopie: {len(out) // 1024} KB (Original {len(data) // 1024} KB, {time.time() - t0:.1f} s)")
        except Exception as e:  # ohne Pillow oder bei Fehlern wird das Original geliefert
            say(f"  (keine Abruf-Kopie: {e})")

    @staticmethod
    def write_sidecars(token, analysis, burst=1):
        """Gesichter (für den Hochkant-Ausschnitt) und Schärfe-Werte neben dem Foto ablegen."""
        if not analysis:
            return
        try:
            boxes = ";".join(f"{x:.4f},{y:.4f},{w:.4f},{h:.4f}" for x, y, w, h in analysis["boxes"])
            (State.photos / f"{token}.faces").write_text(boxes, encoding="ascii")
            meta = {"sharp": round(analysis["sharp"], 1), "faces": len(analysis["boxes"]),
                    "closed": analysis["closed"], "burst": burst}
            (State.photos / f"{token}.meta").write_text(json.dumps(meta), encoding="ascii")
            extra = foto_analyse.hints(meta)
            say(f"  Gesichter: {len(analysis['boxes'])}, Schärfe {analysis['sharp']:.0f}"
                + (f", Serie aus {burst}" if burst > 1 else "") + (f"  ({', '.join(extra)})" if extra else ""))
        except OSError as e:
            say(f"  (Analysewerte nicht gespeichert: {e})")

    @staticmethod
    def handle_photo(frames, src, can_retake):
        """Ein oder mehrere Bilder (Serie) entgegennehmen: das beste wählen und speichern.
        Gibt {"token": ...} oder {"retake": True} zurück (bei geschlossenen Augen einmal neu aufnehmen lassen)."""
        analyses = [foto_analyse.analyze(f, want_faces=State.faces, check_eyes=State.faces and State.eye_retake)
                    for f in frames] if State.faces or len(frames) > 1 else [None] * len(frames)
        best = foto_analyse.pick_best(analyses)
        a = analyses[best]
        if can_retake and State.eye_retake and a and a["closed"] > 0:
            say(f"  Augen vermutlich geschlossen ({a['closed']} von {a['checked']} Gesichtern): neue Aufnahme")
            return {"retake": True}
        token = Handler.save_photo(frames[best], src, a, len(frames))
        return {"token": token}

    def read_frames(self, limit):
        """Einzelnes JPEG oder Serie (Header X-Burst: 1). Antwortet selbst bei Fehlern und gibt dann None zurück."""
        if self.headers.get("X-Burst") != "1":
            data = self.read_jpeg(limit)
            return None if data is None else [data]
        body = self.read_body(limit * foto_analyse.MAX_BURST_FRAMES)
        if body is None:
            return None
        try:
            return foto_analyse.parse_burst(body)
        except ValueError as e:
            self.reply_json(400, {"error": "ungültige Serie: " + str(e)})
            return None

    @staticmethod
    def save_photo(data, src="laptop", analysis=None, burst=1):
        """Original in voller Auflösung speichern und ein nicht erratbares Abhol-Token zurückgeben."""
        token = secrets.token_urlsafe(16)
        State.photos.mkdir(exist_ok=True)
        (State.photos / f"{token}.jpg").write_bytes(data)
        Handler.make_visitor_copy(token, data)
        if analysis is None and State.faces:
            analysis = foto_analyse.analyze(data, check_eyes=State.eye_retake)
        Handler.write_sidecars(token, analysis, burst)
        State.stats["taken"] += 1
        State.latest_token = token
        say(f"  Foto gespeichert ({'Handy' if src == 'phone' else 'Laptop-Kamera'})")
        return token

    # ---------- Anfragen ----------
    def do_OPTIONS(self):
        """Browser-Preflight für die Fotoansicht auf GitHub Pages beantworten."""
        self.send_response(204)
        self.cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "ngrok-skip-browser-warning, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        """Lokale Steuerung/Status, private Dateien und per Token geschützte Fotos bereitstellen."""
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
                token = State.last_token
                if token and not (State.photos / f"{token}.jpg").is_file():
                    token = None
                return self.reply_json(200, {
                    "phone": phone_connected(), "seq": State.seq, "token": token,
                    "latest": latest, "tunnel": State.public_url is not None,
                    "camera_selection": State.camera_selection,
                    "trigger_key": State.trigger_key,
                    "closed": not open_now(), "opens": opens_text(),
                    "stats": stats_public(),
                    "display_layout": State.display_layout,
                    "winter_mode": State.winter_mode,
                    "instance_id": State.instance_id,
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
            photos = [{k: p[k] for k in ("token", "size", "age", "left", "hints")} for p in list_photos()]
            with State.cond:
                laptop = time.time() - State.laptop_page_seen <= 5
            return self.reply_json(200, {"photos": photos, "phone": phone_connected(), "laptop": laptop,
                                         "tunnel": State.public_url is not None, "ttl": State.ttl,
                                         "pin_required": State.pin is not None, "closed": not open_now(),
                                         "opens": opens_text(), "stats": stats_public(), "profile": State.profile})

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

        if path == "/profile":  # öffentlich (auch über den Tunnel): nur die Anzeige-Einstellungen der Foto-Seite
            return self.reply_json(200, public_profile())

        m = re.fullmatch(r"/logo/(quer|hochkant)\.svg", path)
        if m:
            # Über den Tunnel nur diese beiden Logos bereitstellen, keine beliebigen Dateien.
            logo_path = logo_file(m.group(1))
            try:
                data = logo_path.read_bytes()
            except OSError:
                return self.reply_json(404, {"error": "Logo nicht gefunden"})
            self.extra = {"Cache-Control": "public, max-age=300"}  # Logo ändert sich selten: 5 Minuten im Handy merken
            return self.reply(200, data, "image/svg+xml")

        m = re.fullmatch(r"/img/([^/]+)", path)
        if m:
            # Nur das zufällige Token berechtigt zum Abruf; die Original-JPEG-Datei bestimmt den Ablauf.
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
                State.stats["picked"].add(token)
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
        """Jeweils das neueste Handybild als MJPEG senden und alte Warteschlangen-Frames verwerfen."""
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
        """Kameraberichte, Laptop-/Handy-Uploads und Auslösebefehle prüfen und verarbeiten."""
        path = urlparse(self.path).path

        if path == "/client-error":
            if not self.local_only():
                return self.reply_json(403, {"error": "nur lokal"})
            body = self.read_body(2048)
            if body is None:
                return
            try:
                payload = json.loads(body)
            except (ValueError, TypeError):
                return self.reply_json(400, {"error": "ungültige Fehlermeldung"})
            message = payload.get("message") if isinstance(payload, dict) else None
            if not isinstance(message, str):
                return self.reply_json(400, {"error": "ungültige Fehlermeldung"})
            message = "".join(char for char in message if char >= " " and char != "\x7f").strip()[:500]
            if not message:
                return self.reply_json(400, {"error": "leere Fehlermeldung"})
            say(f"!! Laptop-Seite: {message}")
            return self.reply_json(200, {"ok": True})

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
            if not open_now():
                return self.reply_json(423, {"error": "geschlossen, öffnet um " + opens_text()})
            frames = self.read_frames(MAX_PHOTO)
            if frames is None:
                return
            result = self.handle_photo(frames, "laptop", self.headers.get("X-Can-Retake") == "1")
            return self.reply_json(200, dict(result, expires_in=State.ttl))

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
            if not open_now():
                return self.reply_json(423, {"error": "geschlossen, öffnet um " + opens_text()})
            frames = self.read_frames(MAX_PHOTO)
            if frames is None:
                return
            result = self.handle_photo(frames, "phone", self.headers.get("X-Can-Retake") == "1")
            if "token" in result:
                with State.cond:
                    State.phone_seen = time.time()
                    State.seq += 1
                    State.last_token = result["token"]
            return self.reply_json(200, dict(result, ok=True))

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
            try:
                if not check_pin(payload.get("pin")):
                    return self.reply_json(401, {"error": "PIN falsch"})
            except ValueError as e:
                return self.reply_json(429, {"error": str(e)})
            if payload.get("all") is True:
                n = admin_delete(None)
            elif isinstance(payload.get("tokens"), list) and all(isinstance(t, str) for t in payload["tokens"]):
                n = admin_delete(payload["tokens"][:200])
            else:
                return self.reply_json(400, {"error": "tokens oder all fehlt"})
            return self.reply_json(200, {"deleted": n})

        if path in ("/feedback", "/consent"):  # von der Foto-Seite (auch über den Tunnel), nur mit gültigem Foto-Token
            body = self.read_body(512)
            if body is None:
                return
            try:
                payload = json.loads(body)
                token, value = payload["t"], payload["v"]
            except (ValueError, TypeError, KeyError):
                return self.reply_json(400, {"error": "ungültige Anfrage"})
            if not isinstance(token, str) or not TOKEN_RE.match(token) or not (State.photos / f"{token}.jpg").is_file():
                return self.reply_json(404, {"error": "Foto nicht (mehr) vorhanden"})
            if not rate_ok():
                return self.reply_json(429, {"error": "zu viele Anfragen"})
            if path == "/feedback":
                if State.profile_data.get("feedback") is False or value not in (1, -1) or isinstance(value, bool):
                    return self.reply_json(400, {"error": "nicht möglich"})
                if token not in State.stats["voted"]:
                    State.stats["voted"].add(token)
                    State.stats["up" if value == 1 else "down"] += 1
                return self.reply_json(200, {"ok": True})
            if not State.profile_data.get("consent_text") or not isinstance(value, bool):
                return self.reply_json(400, {"error": "nicht möglich"})
            return self.reply_json(200, {"ok": True, "consent": set_consent(token, value)})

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
    ctx: ssl.SSLContext | None = None
    force_remote = False

    def get_request(self):
        """Verbindungen um TLS erweitern, ohne den Annahme-Thread am Handshake zu blockieren."""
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
    """Abgelaufene Originale und Abrufkopien löschen und Verbindungswechsel des Handys protokollieren."""
    while not State.stopping:
        now = time.time()
        if State.photos.is_dir():
            expired = set()
            for f in [f for e in PHOTO_EXTS for f in State.photos.glob("*." + e)]:
                try:
                    if now - f.stat().st_mtime > State.ttl:
                        f.unlink()
                        if f.suffix == ".jpg":
                            expired.add(f.stem)
                except OSError:
                    pass
            if expired:
                say(f"  {len(expired)} abgelaufene(s) Foto(s) gelöscht")
        is_open = open_now()
        if State.was_open and not is_open:
            say("Geschlossen: alle Fotos werden gelöscht")
            admin_delete(None)
        State.was_open = is_open
        on = phone_connected()
        if on != State.was_phone:
            State.was_phone = on
            say("  Handy verbunden" if on else "  Handy getrennt")
        time.sleep(5)


# ---------- Netzwerk ----------
def detect_lan_ip():
    """Adresse der Standardroute ermitteln, ohne Netzwerkdaten zu übertragen."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))  # es wird nichts gesendet, nur die Route bestimmt
            return sock.getsockname()[0]
    except OSError:
        pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return None


def load_key(cli_key):
    """Geprüften Schlüssel aus der Kommandozeile nutzen oder lokalen Schlüssel laden/erzeugen."""
    f = DATA_DIR / ".pairkey"
    if cli_key:
        if not KEY_RE.match(cli_key):
            sys.exit("--key: nur Buchstaben, Ziffern, _ und -, 6 bis 64 Zeichen")
        return cli_key
    try:
        k = f.read_text().strip()
        if KEY_RE.match(k):
            return k
        if k:
            say("!! Ungültiger Kopplungsschlüssel wird neu erstellt.")
    except FileNotFoundError:
        pass
    except OSError as e:
        say(f"!! Kopplungsschlüssel konnte nicht gelesen werden: {e}")
    k = secrets.token_urlsafe(9)
    try:
        f.write_text(k)
    except OSError as e:
        say(f"!! Kopplungsschlüssel konnte nicht gespeichert werden; er ändert sich beim nächsten Start: {e}")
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
        pre = [] if getattr(os, "geteuid", lambda: -1)() == 0 else (["sudo", "-n"] if shutil.which("sudo") else None)
        if pre is not None:
            cmds.append(pre + ["apt-get", "install", "-y", "python3-tk"])
    elif sys.platform.startswith("linux") and shutil.which("dnf"):
        cmds.append(([] if getattr(os, "geteuid", lambda: -1)() == 0 else ["sudo", "-n"]) + ["dnf", "install", "-y", "python3-tkinter"])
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
    """cloudflared im PATH oder im lokalen bin-Ordner der Anwendung finden."""
    exe = shutil.which("cloudflared")
    if exe:
        return exe
    local = ROOT / "bin" / ("cloudflared.exe" if platform.system() == "Windows" else "cloudflared")
    return str(local) if local.is_file() else None


def find_ngrok():
    """ngrok im PATH, App-bin-Ordner oder WinGet-Paketordner des Benutzers finden."""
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
    asset = CF_ASSETS.get((platform.system().lower(), arch)) if arch is not None else None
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
                src = tf.extractfile(member)
                if src is None:
                    raise RuntimeError("cloudflared konnte nicht aus dem Archiv extrahiert werden (extractfile gibt None zurück)")
                with src, open(target, "wb") as dst:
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

    assert proc.stdout is not None  # stdout is PIPE above; narrow its optional type for static analysis.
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


# ---------- Selbsttest und Update-Hinweis ----------
UPDATE_REPO = "Schnax3/web-cam-upload"


def run_selftest():
    """Prüft Speicher, Kamera, Handy, Tunnel usw. Liefert [{"name", "ok": True/False/None (Hinweis), "detail"}]."""
    items = []

    def add(name, ok, detail):
        items.append({"name": name, "ok": ok, "detail": detail})

    try:
        free = shutil.disk_usage(DATA_DIR if DATA_DIR.exists() else ROOT).free
        mb = free // (1024 * 1024)
        add("Speicherplatz", True if mb >= 1000 else (None if mb >= 300 else False), f"{mb} MB frei")
    except OSError as e:
        add("Speicherplatz", None, f"nicht prüfbar: {e}")
    try:
        State.photos.mkdir(parents=True, exist_ok=True)
        probe = State.photos / ".schreibtest"
        probe.write_text("x")
        probe.unlink()
        add("Foto-Ordner", True, "beschreibbar")
    except OSError as e:
        add("Foto-Ordner", False, f"nicht beschreibbar: {e}")
    laptop = time.time() - State.laptop_page_seen <= 5
    add("Laptop-Seite", True if laptop else None, "geöffnet" if laptop else "nicht geöffnet (Seite http://localhost im Browser öffnen)")
    with State.cond:
        cams = len(State.camera_devices)
    phone = phone_connected()
    add("Kamera", True if (cams or phone) else False,
        (f"{cams} Laptop-/USB-Kamera(s)" if cams else "") + (", " if cams and phone else "") + ("Handy verbunden" if phone else "")
        or "keine Kamera erkannt (Laptop-Seite öffnen und Kamera erlauben oder Handy koppeln)")
    add("Handy", True if phone else None, "verbunden" if phone else "nicht verbunden (optional, wenn die Laptop-Kamera genutzt wird)")
    add("Tunnel", True if State.public_url else None, State.public_url or "noch keiner (Besucher können Fotos nur im WLAN abholen)")
    add("Handy-WLAN (https)", True if State.tls else None, "aktiv" if State.tls else "ohne Verschlüsselung oder aus")
    add("Gesichtserkennung", True if State.faces else None, "aktiv" if State.faces else "aus oder OpenCV fehlt")
    add("Öffnungszeiten", True if open_now() else None, "geöffnet" if open_now() else "geschlossen, öffnet um " + opens_text())
    return items


def selftest_report(items):
    """Ergebnis als Protokollzeilen ausgeben; liefert die Anzahl der Fehler."""
    bad = [i for i in items if i["ok"] is False]
    warn = [i for i in items if i["ok"] is None]
    for i in bad:
        say(f"!! Selbsttest: {i['name']}: {i['detail']}")
    for i in warn:
        say(f"  Selbsttest Hinweis: {i['name']}: {i['detail']}")
    if not bad and not warn:
        say("  Selbsttest: alles in Ordnung")
    return len(bad)


def selftest_startup():
    """Kurz nach dem Start prüfen, wenn Laptop-Seite und Tunnel Zeit hatten."""
    time.sleep(25)
    selftest_report(run_selftest())


def local_commit():
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    sha = r.stdout.strip()
    return sha if r.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", sha) else None


def check_update():
    """Fragt GitHub, ob es neuere Änderungen gibt als die lokale Version. None bei Fehlern oder wenn keine Git-Version."""
    sha = local_commit()
    if not sha:
        return None
    req = urllib.request.Request(f"https://api.github.com/repos/{UPDATE_REPO}/compare/{sha}...main",
                                 headers={"User-Agent": "web-cam-upload", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.load(r)
        ahead = int(data.get("ahead_by", 0))
        commits = data.get("commits") or []
        msg = (commits[-1]["commit"]["message"].splitlines() or [""])[0] if commits else ""
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {"ahead": ahead, "message": msg} if ahead > 0 else {"ahead": 0, "message": ""}


def update_loop():
    time.sleep(10)
    while True:
        res = check_update()
        if res is not None:
            if res["ahead"] and not (State.update and State.update["ahead"] == res["ahead"]):
                say(f"  Update verfügbar: {res['ahead']} neue Änderung(en) auf GitHub ({res['message']}). Zum Aktualisieren: git pull, dann neu starten.")
            State.update = res if res["ahead"] else None
        time.sleep(6 * 3600)


def admin_snapshot():
    """Aktuelle Admin-Ansicht mit Fotoalter, Kamera- und Layoutauswahl zusammenstellen."""
    photos = list_photos()
    with State.cond:
        camera_devices = list(State.camera_devices)
        camera_selection = State.camera_selection
        default_camera_selection = State.default_camera_selection
        display_layout = State.display_layout
    return {"phone": phone_connected(), "tunnel": State.public_url, "lan_url": lan_url(), "tls": State.tls,
            "ttl": State.ttl, "photos": photos, "log": list(LOG), "camera_devices": camera_devices,
            "camera_selection": camera_selection, "default_camera_selection": default_camera_selection,
            "trigger_key": State.trigger_key, "remote_url": remote_url(), "pin_set": State.pin is not None,
            "hours": hours_text(), "closed": not open_now(), "profile": State.profile, "profiles": list_profiles(),
            "stats": stats_public(), "update": State.update,
            "display_layout": display_layout, "winter_mode": State.winter_mode}


def admin_select_camera(selection):
    """Vorübergehend Automatik, WLAN-Handy oder eine im Browser erkannte Kamera auswählen."""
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
            label = (selected_device or {}).get("label") or "Laptop-Kamera"
    say(f"Kameraquelle gewählt: {label}")


def save_settings():
    """Schreibt die lokalen Einstellungen (Standardkamera, Funk-Auslöser). Fehler als ValueError."""
    tmp = CAMERA_SETTINGS_FILE.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps({"default_camera": State.default_camera_selection,
                                   "trigger_key": State.trigger_key, "pin": State.pin,
                                   "hours": hours_text(), "profile": State.profile,
                                   "winter_mode": State.winter_mode}), encoding="utf-8")
        os.replace(tmp, CAMERA_SETTINGS_FILE)
    except OSError as e:
        raise ValueError(f"Einstellung konnte nicht gespeichert werden: {e}") from e


def admin_set_display_layout(layout):
    """Laptop-Anzeige automatisch oder fest rechts bzw. unten platzieren."""
    if layout not in ("auto", "side", "bottom"):
        raise ValueError("Ungültige Layoutauswahl.")
    with State.cond:
        State.display_layout = layout
    labels = {"auto": "Automatik", "side": "manuell rechts", "bottom": "manuell unten"}
    say("Laptop-Anzeige: " + labels[layout])


def admin_set_winter_mode(enabled):
    """Schneeflocken auf der Laptop-Anzeige ein- oder ausschalten und Auswahl speichern."""
    if not isinstance(enabled, bool):
        raise ValueError("Wintermodus muss aktiviert oder deaktiviert sein.")
    previous = State.winter_mode
    State.winter_mode = enabled
    try:
        save_settings()
    except ValueError:
        State.winter_mode = previous
        raise
    say("Wintermodus: " + ("Schneeflocken an" if enabled else "aus"))


def admin_set_default_camera(selection):
    """Startkamera lokal speichern und sofort für die aktuelle Sitzung aktivieren."""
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


def admin_set_pin(pin):
    previous = State.pin
    set_pin(pin)
    try:
        save_settings()
    except ValueError:
        State.pin = previous
        raise
    say("Lösch-PIN " + ("gesetzt" if State.pin else "entfernt"))


def admin_check_pin(pin):
    return check_pin(pin)


def admin_set_hours(text):
    previous = State.hours
    State.hours = parse_hours(text)
    try:
        save_settings()
    except ValueError:
        State.hours = previous
        raise
    State.was_open = open_now()
    say("Öffnungszeiten: " + (hours_text() or "immer geöffnet"))


def admin_set_profile(name):
    previous = (State.profile, State.profile_data, State.ttl)
    apply_profile(name)
    try:
        save_settings()
    except ValueError:
        State.profile, State.profile_data, State.ttl = previous
        raise
    say("Veranstaltung: " + (name or "keine") + f" (Aufbewahrung {State.ttl // 60} Min.)")


def admin_consent_files():
    if not State.consent_dir.is_dir():
        return []
    return sorted(State.consent_dir.glob("*.jpg"), key=lambda f: f.stat().st_mtime)


def admin_consent_pick():
    """Zufälliges Foto mit Einverständnis (Foto des Tages) oder None."""
    files = admin_consent_files()
    return str(random.choice(files)) if files else None


def admin_open_consent_folder():
    State.consent_dir.mkdir(exist_ok=True)
    path = str(State.consent_dir)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def admin_export_log(path):
    """Protokoll, Einstellungen (ohne PIN) und Versionen als ZIP, zum Weitergeben bei Problemen."""
    info = [f"Python {sys.version}", f"System {platform.platform()}", f"Zeit {datetime.datetime.now().isoformat(timespec='seconds')}",
            f"Profil {State.profile or '-'}", f"Aufbewahrung {State.ttl} s", f"Öffnungszeiten {hours_text() or 'immer'}",
            f"Tunnel {State.public_url or 'keiner'}", f"TLS {State.tls}", f"Analyse {State.faces}",
            f"Statistik {stats_public()}"]
    for mod in ("PIL", "cv2", "numpy", "segno", "cryptography"):
        try:
            m = __import__(mod)
            info.append(f"{mod} {getattr(m, '__version__', '?')}")
        except Exception:  # noqa: BLE001
            info.append(f"{mod} nicht installiert")
    try:
        settings = json.loads(CAMERA_SETTINGS_FILE.read_text(encoding="utf-8"))
        settings.pop("pin", None)
    except (OSError, ValueError):
        settings = {}
    lines = [f"{time.strftime('%H:%M:%S', time.localtime(t))}  {m}" for _, t, m in list(LOG)]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("protokoll.txt", "\n".join(lines))
        z.writestr("system.txt", "\n".join(info))
        z.writestr("einstellungen.json", json.dumps(settings, indent=2, ensure_ascii=False))
    say(f"Protokoll exportiert: {path}")


def admin_shoot():
    """Einen Auslöseauftrag für die geöffnete Laptop-Seite einreihen."""
    if not open_now():
        raise ValueError("Geschlossen, öffnet um " + opens_text() + ".")
    with State.cond:
        if time.time() - State.laptop_page_seen > 5:
            raise ValueError("Laptop-Seite ist nicht geöffnet oder nicht erreichbar.")
        if "shoot" not in State.laptop_commands:
            State.laptop_commands.append("shoot")
    say("Admin: Auslösen angefordert")


def admin_delete(tokens=None):
    """Ausgewählte Fotos löschen oder bei tokens=None alle gespeicherten Fotos entfernen."""
    if tokens is None:
        files = [f for e in PHOTO_EXTS for f in State.photos.glob("*." + e)] if State.photos.is_dir() else []
    else:
        files = [State.photos / f"{t}.{e}" for t in tokens if TOKEN_RE.match(t) for e in PHOTO_EXTS]
    deleted = set()
    failed = []
    for f in files:
        try:
            f.unlink()
            if f.suffix == ".jpg":
                deleted.add(f.stem)
        except FileNotFoundError:
            continue
        except OSError as e:
            failed.append((f.name, e))
    for name, error in failed:
        say(f"!! Admin: Foto-Datei {name} konnte nicht gelöscht werden: {error}")
    n = len(deleted)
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
            "set_trigger_key": admin_set_trigger_key, "set_pin": admin_set_pin, "check_pin": admin_check_pin,
            "set_hours": admin_set_hours, "set_profile": admin_set_profile, "consent_files": admin_consent_files,
            "consent_pick": admin_consent_pick, "open_consent_folder": admin_open_consent_folder,
            "export_log": admin_export_log, "selftest": run_selftest,
            "set_display_layout": admin_set_display_layout, "shoot": admin_shoot,
            "set_winter_mode": admin_set_winter_mode,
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
    """Optionen einlesen, lokale Dienste starten und Tunnel sowie Admin-Oberfläche betreiben."""
    ap = argparse.ArgumentParser(description="Foto-Server für die Foto-Aktion")
    ap.add_argument("--port", type=int, default=8765, help="Port der Laptop-Seite (nur lokal)")
    ap.add_argument("--tunnel-port", type=int, default=8767, help="Interner Port nur für den Tunnel (nur Fotos per Token)")
    ap.add_argument("--phone-port", type=int, default=8766, help="Port für das Handy im WLAN (https)")
    ap.add_argument("--ttl", type=float, default=10, help="Minuten, nach denen Fotos gelöscht werden (Standard 10)")
    ap.add_argument("--visitor-size", type=int, default=2560, help="Längste Seite der WebP-Kopie für Besucher in Pixeln (Standard 2560, 0 = Original-JPEG ausliefern)")
    ap.add_argument("--visitor-quality", type=int, default=85, help="WebP-Qualität der Besucher-Kopie 1-100 (Standard 85)")
    ap.add_argument("--no-faces", action="store_true", help="Keine Gesichtserkennung: Hochkant wird immer aus der Bildmitte geschnitten")
    ap.add_argument("--hours", default=None, help="Öffnungszeiten, z. B. 10:00-17:00 (außerhalb ist die Kamera gesperrt, beim Schließen werden alle Fotos gelöscht). Leer = gespeicherte Einstellung")
    ap.add_argument("--profile", default=None, help="Veranstaltungsprofil aus profiles/<Name>/ verwenden (sonst das zuletzt gewählte)")
    ap.add_argument("--no-update-check", action="store_true", help="Nicht bei GitHub nach neueren Versionen fragen")
    ap.add_argument("--no-keep-awake", action="store_true", help="Standby/Bildschirmschoner des Laptops nicht verhindern")
    ap.add_argument("--no-eye-retake", action="store_true", help="Bei geschlossenen Augen nicht automatisch neu aufnehmen")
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
    State.ttl = State.base_ttl = int(args.ttl * 60)
    State.faces = not args.no_faces
    if State.faces and not (ensure_package("cv2", "opencv-python-headless<5", why="für die Gesichtserkennung beim Hochkant-Zuschnitt", auto_install=not args.no_install)
                            and ensure_package("numpy", "numpy", why="für die Gesichtserkennung", auto_install=not args.no_install)):
        say("   Ohne OpenCV wird Hochkant aus der Bildmitte geschnitten.")
        State.faces = False
    State.faces = State.faces and foto_analyse.available()
    if not State.faces and not args.no_faces:
        say("   Ohne OpenCV 4: keine Gesichter-, Schärfe- und Augen-Analyse.")
    State.eye_retake = not args.no_eye_retake
    State.visitor_size = max(0, args.visitor_size)
    State.visitor_quality = min(100, max(1, args.visitor_quality))
    if State.visitor_size and not ensure_package("PIL", "pillow", why="für die kleine Foto-Kopie zum Abruf", auto_install=not args.no_install):
        say("   Ohne Pillow wird das Original-JPEG ausgeliefert (größer, langsamer).")
    State.pages_origin = args.origin.rstrip("/")
    # Die zuletzt gewählte Kamera lokal speichern, nicht in der gemeinsamen Projektkonfiguration.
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
    sv = saved_settings if isinstance(saved_settings, dict) else {}
    winter_mode = sv.get("winter_mode", False)
    if not isinstance(winter_mode, bool):
        say("!! Ungültige gespeicherte Wintermodus-Einstellung; ausgeschaltet.")
        winter_mode = False
    State.winter_mode = winter_mode
    pin = sv.get("pin")
    if isinstance(pin, dict) and isinstance(pin.get("salt"), str) and isinstance(pin.get("hash"), str):
        State.pin = {"salt": pin["salt"], "hash": pin["hash"]}
    try:
        State.hours = parse_hours(args.hours if args.hours is not None else sv.get("hours", ""))
    except ValueError as e:
        say(f"!! Öffnungszeiten ungültig ({e}): Kamera ist immer geöffnet.")
    State.was_open = open_now()
    wanted = args.profile if args.profile is not None else sv.get("profile", "")
    try:
        apply_profile(wanted if isinstance(wanted, str) else "")
    except ValueError as e:
        say(f"!! Profil „{wanted}“ nicht geladen: {e}")
        State.profile, State.profile_data = "", {}
    tk_info = saved_settings.get("trigger_key") if isinstance(saved_settings, dict) else None
    if (isinstance(tk_info, dict) and all(isinstance(tk_info.get(k), str) and 0 < len(tk_info[k]) <= 40
                                          for k in ("key", "keysym", "label")) and tk_info["key"] != "Enter"):
        State.trigger_key = {k: tk_info[k] for k in ("key", "keysym", "label")}
    State.photos.mkdir(parents=True, exist_ok=True)
    State.key = load_key(args.key)
    State.remote_key = hmac.new(State.key.encode(), b"fernsteuerung", "sha256").hexdigest()[:24]
    State.lan_ip = None if args.no_lan else (args.lan_ip or detect_lan_ip())

    # Die Steuerungsseite bindet nur an Loopback; der Tunnel erhält einen eigenen beschränkten Listener.
    # Laptop-Seite: nur lokal erreichbar
    local = Server(("127.0.0.1", args.port), Handler)
    threading.Thread(target=local.serve_forever, daemon=True).start()
    threading.Thread(target=cleanup_loop, daemon=True).start()
    threading.Thread(target=selftest_startup, daemon=True).start()
    if not args.no_update_check:
        threading.Thread(target=update_loop, daemon=True).start()

    # Handy-Kamerazugriff benötigt HTTPS, da Browser Kameras nur in sicherem Kontext freigeben.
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

    say(f"Foto-Server läuft (Fotos werden nach {State.ttl / 60:g} Minuten gelöscht)")
    if State.profile:
        say(f"Veranstaltung: {State.profile}")
    if State.hours:
        say(f"Öffnungszeiten: {hours_text()} ({'jetzt geöffnet' if open_now() else 'jetzt geschlossen'})")
    if not args.no_keep_awake and keep_awake():
        say("Standby und Bildschirmschoner werden verhindert, solange der Server läuft.")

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

    if not args.no_browser and not os.environ.get("FOTO_NO_BROWSER"):
        try:
            # Das vorhandene Browserfenster bevorzugen; ein neuer Tab bleibt browserabhängig.
            webbrowser.open(f"http://localhost:{args.port}/", new=0, autoraise=True)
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
