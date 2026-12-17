#!/usr/bin/env python3
"""
Automatische Tests für den Foto-Server (nur Standardbibliothek + Pillow).

Starten:   python tests/test_server.py        (oder: python -m unittest discover tests)

Der Server wird als eigener Prozess mit frischem Datenordner gestartet (FOTO_DATA_DIR), ohne Tunnel, Admin-Fenster
und Browser. Geprüft werden Upload, Abruf (WebP-Kopie), Rechte bei Anfragen "von außen", Ablauf nach der
Aufbewahrungszeit, Löschen, Fernsteuerung und der Funk-Auslöser.
"""
import hmac
import http.client
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY = "testkey123456"
REMOTE_KEY = hmac.new(KEY.encode(), b"fernsteuerung", "sha256").hexdigest()[:24]
TTL_MIN = 0.05  # 3 Sekunden


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_jpeg(w=1600, h=900):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (60, 120, 200))
    ImageDraw.Draw(im).ellipse((w // 3, h // 4, 2 * w // 3, 3 * h // 4), fill=(230, 190, 150))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


class ServerBase(unittest.TestCase):
    EXTRA_ARGS = []
    PREPARE = None  # Funktion(datenordner), läuft vor dem Serverstart

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.port = free_port()
        cls.logfile = open(os.path.join(cls.tmp.name, "server.log"), "w+b")
        env = dict(os.environ, FOTO_DATA_DIR=cls.tmp.name, PYTHONUNBUFFERED="1", FOTO_NO_WATCHDOG="1")
        if cls.PREPARE:
            cls.PREPARE(cls.tmp.name)
        cls.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "run.py"), "--no-lan", "--no-browser", "--no-admin", "--no-install",
             "--public-url", "https://test.invalid", "--port", str(cls.port), "--ttl", str(TTL_MIN), "--key", KEY] + cls.EXTRA_ARGS,
            cwd=str(ROOT), env=env, stdout=cls.logfile, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                if cls.get("/info")[0] == 200:
                    return
            except OSError:
                pass
            if cls.proc.poll() is not None:
                break
            time.sleep(0.1)
        cls.tearDownClass()
        raise RuntimeError("Server startet nicht:\n" + cls.server_log())

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "proc", None) and cls.proc.poll() is None:
            cls.proc.terminate()
            try:
                cls.proc.wait(5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        if getattr(cls, "logfile", None):
            cls.logfile.close()
        cls.tmp.cleanup()

    @classmethod
    def server_log(cls):
        try:
            cls.logfile.flush()
            cls.logfile.seek(0)
            return cls.logfile.read().decode("utf-8", "replace")
        except (OSError, ValueError):
            return ""

    # ---------- Helfer ----------
    @classmethod
    def request(cls, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return r.status, dict((k.lower(), v) for k, v in r.getheaders()), r.read()
        finally:
            c.close()

    @classmethod
    def get(cls, path, headers=None):
        return cls.request("GET", path, headers=headers)

    def upload(self):
        st, _, body = self.request("POST", "/upload", make_jpeg(), {"Content-Type": "image/jpeg"})
        self.assertEqual(st, 200, body)
        return json.loads(body)["token"]

    def remote_headers(self, key=REMOTE_KEY, **extra):
        return dict({"X-Key": key}, **extra)


class ServerTest(ServerBase):
    # ---------- Tests ----------
    def test_upload_and_download(self):
        token = self.upload()
        st, h, data = self.get("/img/" + token)
        self.assertEqual(st, 200)
        self.assertIn(h["content-type"], ("image/webp", "image/jpeg"))
        self.assertGreater(len(data), 1000)
        self.assertIn("x-expires-in", h)
        self.assertLessEqual(int(h["x-expires-in"]), int(TTL_MIN * 60))
        if h["content-type"] == "image/webp":
            from PIL import Image
            self.assertEqual(Image.open(io.BytesIO(data)).format, "WEBP")

    def test_winter_mode_is_reported_in_laptop_status(self):
        st, _, body = self.get("/status")
        self.assertEqual(st, 200)
        self.assertFalse(json.loads(body)["winter_mode"])

    def test_theme_assets_are_served_to_local_pages(self):
        st, headers, body = self.get("/theme.css")
        self.assertEqual(st, 200)
        self.assertTrue(headers["content-type"].startswith("text/css"))
        self.assertIn("--accent:", body.decode("utf-8"))
        self.assertEqual(self.get("/theme.js")[0], 200)

    def test_upload_rejects_non_jpeg(self):
        st, _, _ = self.request("POST", "/upload", b"kein jpeg", {"Content-Type": "image/jpeg"})
        self.assertEqual(st, 400)

    def test_unknown_token_is_404(self):
        self.assertEqual(self.get("/img/" + "A" * 22)[0], 404)
        self.assertEqual(self.get("/img/../../etc/passwd")[0], 404)

    def test_remote_requests_are_restricted(self):
        token = self.upload()
        fwd = {"X-Forwarded-For": "203.0.113.5"}  # so sieht eine Anfrage über den Tunnel aus
        self.assertEqual(self.get("/img/" + token, fwd)[0], 200)            # Foto per Token: erlaubt
        for path in ("/status", "/info", "/stream", "/laptop-commands", "/remote/state", "/laptop.html",
                     "/theme.css", "/theme.js"):
            self.assertIn(self.get(path, dict(fwd, **{"X-Key": REMOTE_KEY}))[0], (403, 404), path)
        st, _, _ = self.request("POST", "/upload", make_jpeg(), dict(fwd, **{"Content-Type": "image/jpeg"}))
        self.assertEqual(st, 403)
        st, _, _ = self.request("POST", "/remote/delete", b'{"all": true}', dict(fwd, **self.remote_headers()))
        self.assertEqual(st, 403)
        self.assertEqual(self.get("/img/" + token)[0], 200)                  # nichts wurde gelöscht

    def test_photo_expires(self):
        token = self.upload()
        self.assertEqual(self.get("/img/" + token)[0], 200)
        deadline = time.time() + TTL_MIN * 60 + 15
        while time.time() < deadline:
            if self.get("/img/" + token)[0] == 404:
                break
            time.sleep(0.5)
        else:
            self.fail("Foto ist nach der Aufbewahrungszeit noch abrufbar")
        files = list(Path(self.tmp.name, "photos").glob(token + ".*"))
        self.assertEqual(files, [], "Dateien wurden nicht gelöscht")

    def test_remote_control_needs_key(self):
        self.assertEqual(self.get("/remote/state")[0], 403)
        self.assertEqual(self.get("/remote/state", {"X-Key": "falsch"})[0], 403)
        self.assertEqual(self.get("/remote/state", {"X-Key": KEY})[0], 403)  # Handy-Schlüssel genügt nicht
        st, _, body = self.get("/remote/state", self.remote_headers())
        self.assertEqual(st, 200)
        self.assertIn("photos", json.loads(body))

    def test_remote_delete(self):
        a, b = self.upload(), self.upload()
        st, _, body = self.request("POST", "/remote/delete", json.dumps({"tokens": [a]}).encode(),
                                   self.remote_headers(**{"Content-Type": "application/json"}))
        self.assertEqual(st, 200, body)
        self.assertEqual(self.get("/img/" + a)[0], 404)
        self.assertEqual(self.get("/img/" + b)[0], 200)
        st, _, _ = self.request("POST", "/remote/delete", b'{"all": true}',
                                self.remote_headers(**{"Content-Type": "application/json"}))
        self.assertEqual(st, 200)
        self.assertEqual(self.get("/img/" + b)[0], 404)
        st, _, _ = self.request("POST", "/remote/delete", b'{"nichts": 1}',
                                self.remote_headers(**{"Content-Type": "application/json"}))
        self.assertEqual(st, 400)

    def test_remote_photo_preview(self):
        token = self.upload()
        st, h, data = self.get("/remote/photo/" + token, self.remote_headers())
        self.assertEqual(st, 200)
        self.assertTrue(h["content-type"].startswith("image/"))
        self.assertEqual(self.get("/remote/photo/" + token)[0], 403)

    def test_remote_shoot_reaches_laptop_page(self):
        hdr = self.remote_headers(**{"Content-Type": "application/json"})
        # Laptop-Seite meldet sich über /status (so macht es laptop.html), dann wird der Befehl angenommen
        self.assertEqual(self.get("/status")[0], 200)
        st, _, body = self.request("POST", "/remote/shoot", b"{}", hdr)
        self.assertEqual(st, 200, body)
        st, _, body = self.get("/laptop-commands")
        self.assertEqual(json.loads(body)["commands"], ["shoot"])
        # ohne offene Laptop-Seite (> 5 s keine Meldung) gibt es eine klare Fehlermeldung
        time.sleep(5.5)
        st, _, body = self.request("POST", "/remote/shoot", b"{}", hdr)
        self.assertEqual(st, 409, body)

    def test_logo_caching(self):
        for kind in ("quer", "hochkant"):
            f = ROOT / f"logo-{kind}.svg"
            created = not f.exists()
            if created:
                f.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 9"/>', encoding="utf-8")
            try:
                st, h, _ = self.get(f"/logo/{kind}.svg", {"X-Forwarded-For": "203.0.113.5"})
                self.assertEqual(st, 200)
                self.assertEqual(h["content-type"], "image/svg+xml")
                self.assertIn("max-age", h.get("cache-control", ""))
            finally:
                if created:
                    f.unlink()
        # ohne Datei: 404 und kein Caching der Fehlermeldung
        f = ROOT / "logo-quer.svg"
        if not f.exists():
            st, h, _ = self.get("/logo/quer.svg")
            self.assertEqual(st, 404)
            self.assertNotIn("max-age", h.get("cache-control", ""))

    def test_faces_header(self):
        """Gesichtserkennung: Der Abruf liefert die Gesichtsrahmen in X-Faces (braucht OpenCV und scikit-image als Testbild)."""
        try:
            import cv2  # noqa: F401
            from skimage import data
            from PIL import Image
        except ImportError:
            self.skipTest("OpenCV oder scikit-image fehlt")
        if cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml").empty():
            self.skipTest("OpenCV ohne Cascade-Dateien (OpenCV 5?)")
        im = Image.new("RGB", (1600, 900), (70, 90, 120))
        im.paste(Image.fromarray(data.astronaut()).resize((700, 700)), (120, 100))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=92)
        st, _, body = self.request("POST", "/upload", buf.getvalue(), {"Content-Type": "image/jpeg"})
        self.assertEqual(st, 200, body)
        token = json.loads(body)["token"]
        st, h, _ = self.get("/img/" + token)
        self.assertEqual(st, 200)
        boxes = [tuple(map(float, b.split(","))) for b in h.get("x-faces", "").split(";") if b]
        self.assertEqual(len(boxes), 1, h.get("x-faces"))
        x, y, w, hh = boxes[0]
        self.assertTrue(0.15 < x + w / 2 < 0.35, boxes)   # Gesicht liegt im linken Drittel
        # ein Bild ohne Gesicht liefert keinen Treffer
        plain = self.upload()
        self.assertEqual(self.get("/img/" + plain)[1].get("x-faces", ""), "")

    def test_photos_not_cached(self):
        token = self.upload()
        self.assertEqual(self.get("/img/" + token)[1]["cache-control"], "no-store")


def sharp_and_blurry():
    from PIL import Image, ImageDraw, ImageFilter
    im = Image.new("RGB", (1600, 900), (200, 200, 200))
    d = ImageDraw.Draw(im)
    for i in range(0, 1600, 20):
        d.rectangle((i, 0, i + 9, 900), fill=(20, 20, 20))
    out = []
    for img in (im.filter(ImageFilter.GaussianBlur(12)), im):
        b = io.BytesIO()
        img.save(b, "JPEG", quality=92)
        out.append(b.getvalue())
    return out  # [unscharf, scharf]


def pack(frames):
    return b"".join(len(f).to_bytes(4, "big") + f for f in frames)


def prepare_profile(folder):
    prof = Path(folder) / "profiles" / "test"
    prof.mkdir(parents=True)
    (prof / "profile.json").write_text(json.dumps({
        "frame_text": "Testfest", "frame_tag": "#test", "consent_text": "Darf bleiben",
        "links": [{"label": "Web", "url": "https://example.org"}], "ttl_minutes": 5}))


class FeatureTest(ServerBase):
    EXTRA_ARGS = ["--profile", "test", "--no-eye-retake"]
    PREPARE = staticmethod(prepare_profile)

    def test_burst_picks_sharpest(self):
        blurry, sharp = sharp_and_blurry()
        st, _, body = self.request("POST", "/upload", pack([blurry, sharp, blurry]), {"Content-Type": "application/octet-stream", "X-Burst": "1"})
        self.assertEqual(st, 200, body)
        token = json.loads(body)["token"]
        meta = json.loads((Path(self.tmp.name) / "photos" / (token + ".meta")).read_text())
        self.assertTrue(meta.get("sharp"), meta)
        st, _, data = self.get("/img/" + token)
        self.assertEqual(st, 200)

    def test_profile_is_public_without_ttl(self):
        st, _, body = self.get("/profile", {"X-Forwarded-For": "203.0.113.5"})
        self.assertEqual(st, 200)
        p = json.loads(body)
        self.assertEqual(p["frame_text"], "Testfest")
        self.assertNotIn("ttl_minutes", p)

    def test_feedback_and_consent(self):
        token = self.upload_one()
        fwd = {"X-Forwarded-For": "203.0.113.5", "Content-Type": "application/json"}
        st, _, _ = self.request("POST", "/feedback", json.dumps({"t": token, "v": 1}).encode(), fwd)
        self.assertEqual(st, 200)
        st, _, _ = self.request("POST", "/feedback", json.dumps({"t": token, "v": 5}).encode(), fwd)
        self.assertEqual(st, 400)
        st, _, _ = self.request("POST", "/feedback", json.dumps({"t": "A" * 22, "v": 1}).encode(), fwd)
        self.assertEqual(st, 404)
        st, _, _ = self.request("POST", "/consent", json.dumps({"t": token, "v": True}).encode(), fwd)
        self.assertEqual(st, 200)
        self.assertTrue((Path(self.tmp.name) / "consent" / (token + ".jpg")).is_file())
        st, _, _ = self.request("POST", "/consent", json.dumps({"t": token, "v": False}).encode(), fwd)
        self.assertEqual(st, 200)
        self.assertFalse((Path(self.tmp.name) / "consent" / (token + ".jpg")).exists())

    def upload_one(self):
        st, _, body = self.request("POST", "/upload", make_jpeg(), {"Content-Type": "image/jpeg"})
        self.assertEqual(st, 200, body)
        return json.loads(body)["token"]

    def test_stats_in_remote_state(self):
        self.upload_one()
        st, _, body = self.get("/remote/state", {"X-Key": REMOTE_KEY})
        self.assertEqual(st, 200)
        state = json.loads(body)
        self.assertGreaterEqual(state["stats"]["taken"], 1)
        self.assertFalse(state["closed"])
        self.assertFalse(state["pin_required"])


class ClosedTest(ServerBase):
    @staticmethod
    def _closed_hours():
        import datetime
        t = datetime.datetime.now() + datetime.timedelta(hours=3)  # beginnt erst in 3 Stunden: jetzt geschlossen
        e = t + datetime.timedelta(hours=1)
        return t.strftime("%H:%M") + "-" + e.strftime("%H:%M")

    EXTRA_ARGS = []
    @classmethod
    def setUpClass(cls):
        cls.EXTRA_ARGS = ["--hours", cls._closed_hours()]
        super().setUpClass()

    def test_upload_blocked_when_closed(self):
        st, _, _ = self.request("POST", "/upload", make_jpeg(), {"Content-Type": "image/jpeg"})
        self.assertEqual(st, 423)
        st, _, body = self.get("/status")
        self.assertTrue(json.loads(body)["closed"])


def prepare_pin(folder):
    import hashlib
    salt = "abcdef0123456789"
    h = hashlib.pbkdf2_hmac("sha256", b"4711", salt.encode("ascii"), 100_000).hex()
    (Path(folder) / ".camera-settings.json").write_text(json.dumps({"pin": {"salt": salt, "hash": h}}))


def prepare_winter_mode(folder):
    (Path(folder) / ".camera-settings.json").write_text(json.dumps({"winter_mode": True}))


class WinterModeTest(ServerBase):
    PREPARE = staticmethod(prepare_winter_mode)

    def test_winter_mode_is_loaded_from_saved_settings(self):
        st, _, body = self.get("/status")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["winter_mode"])


class PinBase(ServerBase):
    PREPARE = staticmethod(prepare_pin)

    def delete(self, pin):
        body = {"all": True}
        if pin is not None:
            body["pin"] = pin
        return self.request("POST", "/remote/delete", json.dumps(body).encode(), {"X-Key": REMOTE_KEY, "Content-Type": "application/json"})[0]


class PinTest(PinBase):
    def test_pin_required_for_delete(self):
        st, _, body = self.request("POST", "/upload", make_jpeg(), {"Content-Type": "image/jpeg"})
        token = json.loads(body)["token"]
        self.assertTrue(json.loads(self.get("/remote/state", {"X-Key": REMOTE_KEY})[2])["pin_required"])
        self.assertEqual(self.delete(None), 401)
        self.assertEqual(self.delete("0000"), 401)
        self.assertEqual(self.get("/img/" + token)[0], 200)
        self.assertEqual(self.delete("4711"), 200)
        self.assertEqual(self.get("/img/" + token)[0], 404)


class PinLockoutTest(PinBase):
    def test_pin_lockout(self):
        for _ in range(5):
            self.delete("1111")
        self.assertEqual(self.delete("4711"), 429)



class UpdateAndSelftestTest(unittest.TestCase):
    """Update-Hinweis (GitHub-Antwort nachgestellt) und Selbsttest, ohne Server."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import foto_server
        cls.fs = foto_server

    def test_update_available(self):
        from unittest import mock
        body = json.dumps({"ahead_by": 2, "commits": [{"commit": {"message": "A"}}, {"commit": {"message": "Neu\nZeile 2"}}]}).encode()

        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): pass
        with mock.patch.object(self.fs, "local_commit", return_value="a" * 40), \
                mock.patch("urllib.request.urlopen", return_value=Resp(body)):
            self.assertEqual(self.fs.check_update(), {"ahead": 2, "message": "Neu"})

    def test_update_silent_without_git_or_network(self):
        from unittest import mock
        with mock.patch.object(self.fs, "local_commit", return_value=None):
            self.assertIsNone(self.fs.check_update())
        with mock.patch.object(self.fs, "local_commit", return_value="a" * 40), \
                mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertIsNone(self.fs.check_update())

    def test_selftest_structure(self):
        items = self.fs.run_selftest()
        names = {i["name"] for i in items}
        self.assertTrue({"Speicherplatz", "Kamera", "Tunnel"} <= names)
        self.assertTrue(all(i["ok"] in (True, False, None) and i["detail"] for i in items))


class SettingsTest(unittest.TestCase):
    """Funk-Auslöser: Speichern, Prüfen, Entfernen (direkt gegen die Funktionen, mit eigenem Datenordner)."""

    def test_trigger_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = (
                "import json, sys\n"
                "import foto_server as s\n"
                "s.admin_set_trigger_key({'key': 'PageDown', 'keysym': 'Next', 'label': 'PageDown'})\n"
                "saved = json.loads(s.CAMERA_SETTINGS_FILE.read_text(encoding='utf-8'))\n"
                "assert saved['trigger_key']['key'] == 'PageDown', saved\n"
                "for bad in ({'key': 'Enter', 'keysym': 'Return', 'label': 'Enter'}, {'key': 'x'}, 'x', {'key': '', 'keysym': 'a', 'label': 'a'}):\n"
                "    try:\n"
                "        s.admin_set_trigger_key(bad)\n"
                "    except ValueError:\n"
                "        continue\n"
                "    raise SystemExit('ungültige Taste wurde akzeptiert: %r' % (bad,))\n"
                "assert s.State.trigger_key['key'] == 'PageDown'\n"
                "s.admin_set_trigger_key(None)\n"
                "assert json.loads(s.CAMERA_SETTINGS_FILE.read_text(encoding='utf-8'))['trigger_key'] is None\n"
                "print('ok')\n"
            )
            r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True,
                               env=dict(os.environ, FOTO_DATA_DIR=tmp), timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("ok", r.stdout)

    def test_hot_reload_tracks_source_files_not_generated_data(self):
        code = (
            "import os, sys, tempfile\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, os.getcwd())\n"
            "from run import source_signature\n"
            "with tempfile.TemporaryDirectory() as root:\n"
            "    base = Path(root)\n"
            "    source = base / 'page.html'\n"
            "    source.write_text('first')\n"
            "    first = source_signature(root)\n"
            "    source.write_text('second')\n"
            "    assert source_signature(root) != first\n"
            "    after_change = source_signature(root)\n"
            "    ignored = base / 'photos'\n"
            "    ignored.mkdir()\n"
            "    (ignored / 'generated.py').write_text('data')\n"
            "    assert source_signature(root) == after_change\n"
            "print('ok')\n"
        )
        r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok", r.stdout)

    def test_winter_mode_persists_and_rejects_invalid_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = (
                "import json\n"
                "import foto_server as s\n"
                "s.admin_set_winter_mode(True)\n"
                "assert json.loads(s.CAMERA_SETTINGS_FILE.read_text(encoding='utf-8'))['winter_mode'] is True\n"
                "s.admin_set_winter_mode(False)\n"
                "assert json.loads(s.CAMERA_SETTINGS_FILE.read_text(encoding='utf-8'))['winter_mode'] is False\n"
                "for bad in (1, None, 'true'):\n"
                "    try:\n"
                "        s.admin_set_winter_mode(bad)\n"
                "    except ValueError:\n"
                "        continue\n"
                "    raise SystemExit('ungültiger Wintermodus wurde akzeptiert: %r' % (bad,))\n"
                "print('ok')\n"
            )
            r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True,
                               env=dict(os.environ, FOTO_DATA_DIR=tmp), timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("ok", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
