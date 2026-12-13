"""
Bildanalyse für den Foto-Server (OpenCV, wird bei Bedarf automatisch installiert):
  - Schärfe (Varianz des Laplace-Filters), damit unscharfe Fotos auffallen und aus einer Serie das schärfste gewählt wird
  - Gesichter (Haar-Cascade), für den Hochkant-Ausschnitt auf der Foto-Seite
  - Augen-Check: Gesicht ohne erkannte Augen = vermutlich Augen geschlossen

Alle Funktionen liefern None bzw. leere Werte, wenn OpenCV fehlt: der Server funktioniert dann ohne Analyse.
"""
import io
import struct

BLUR_THRESHOLD = 40.0   # Schärfe-Wert unter diesem Wert gilt als unscharf (gemessen auf einem auf 800 px verkleinerten Bild)
MIN_EYE_FACE = 80       # Gesichter schmaler als so viele Pixel (im verkleinerten Bild) werden nicht auf Augen geprüft
MAX_BURST_FRAMES = 6

_cv = {"loaded": False, "cv2": None, "np": None, "face": None, "eye": None}


def _load():
    if _cv["loaded"]:
        return _cv["cv2"] is not None
    _cv["loaded"] = True
    try:
        import cv2
        import numpy as np
        base = cv2.data.haarcascades
        face = cv2.CascadeClassifier(base + "haarcascade_frontalface_default.xml")
        eye = cv2.CascadeClassifier(base + "haarcascade_eye.xml")
        if face.empty():
            return False  # OpenCV 5 liefert die Dateien nicht mehr mit
        _cv.update(cv2=cv2, np=np, face=face, eye=eye if not eye.empty() else None)
        return True
    except Exception:  # noqa: BLE001  nicht installiert oder defekt
        return False


def available():
    return _load()


def analyze(data, want_faces=True, check_eyes=True):
    """Dict mit sharp, boxes (x, y, b, h normiert 0..1), checked, closed - oder None ohne OpenCV/bei Fehlern."""
    if not _load():
        return None
    cv2, np = _cv["cv2"], _cv["np"]
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        img.draft("RGB", (1000, 1000))  # JPEG gleich verkleinert dekodieren: viel schneller
        img = img.convert("L")
        img.thumbnail((800, 800))
        gray = np.asarray(img)
        h, w = gray.shape
        out = {"sharp": float(cv2.Laplacian(gray, cv2.CV_64F).var()), "boxes": [], "checked": 0, "closed": 0}
        if not want_faces:
            return out
        eq = cv2.equalizeHist(gray)
        mn = max(24, w // 30)
        found = _cv["face"].detectMultiScale(eq, scaleFactor=1.1, minNeighbors=6, minSize=(mn, mn))
        faces = sorted(((int(x), int(y), int(bw), int(bh)) for x, y, bw, bh in found), key=lambda b: -b[2] * b[3])[:20]
        out["boxes"] = [(x / w, y / h, bw / w, bh / h) for x, y, bw, bh in faces]
        if check_eyes and _cv["eye"] is not None:
            for x, y, bw, bh in faces:
                if bw < MIN_EYE_FACE:
                    continue
                roi = eq[y:y + int(bh * 0.62), x:x + bw]  # Augen liegen in der oberen Gesichtshälfte
                eyes = _cv["eye"].detectMultiScale(roi, scaleFactor=1.1, minNeighbors=4, minSize=(max(8, bw // 12), max(8, bw // 12)))
                out["checked"] += 1
                if len(eyes) == 0:
                    out["closed"] += 1
        return out
    except Exception:  # noqa: BLE001
        return None


def score(a):
    """Höher = besser: erst möglichst wenige Gesichter mit geschlossenen Augen, dann schärfer."""
    if a is None:
        return (0, 0.0)
    return (-a["closed"], a["sharp"])


def pick_best(analyses):
    """Index des besten Bildes einer Serie (bei fehlender Analyse das mittlere, das meist ruhigste)."""
    if not analyses or all(a is None for a in analyses):
        return len(analyses) // 2
    return max(range(len(analyses)), key=lambda i: score(analyses[i]))


def hints(meta):
    """Kurze Hinweise für Admin-Fenster und Fernsteuerung."""
    out = []
    if meta:
        if meta.get("sharp") is not None and meta["sharp"] < BLUR_THRESHOLD:
            out.append("unscharf")
        if meta.get("closed"):
            out.append("Augen zu?")
    return out


def pack_burst(frames):
    """Mehrere JPEGs zu einem Körper: je [4 Byte Länge, Big Endian][Daten] (so sendet es auch das Skript im Browser)."""
    return b"".join(struct.pack(">I", len(f)) + f for f in frames)


def parse_burst(body):
    """Zerlegt einen Serienbild-Körper in JPEG-Bilder. Wirft ValueError bei ungültigen Daten."""
    frames, pos = [], 0
    while pos < len(body):
        if pos + 4 > len(body):
            raise ValueError("abgeschnittener Körper")
        (n,) = struct.unpack(">I", body[pos:pos + 4])
        pos += 4
        if n < 3 or pos + n > len(body):
            raise ValueError("ungültige Bildlänge")
        frame = body[pos:pos + n]
        pos += n
        if frame[:3] != b"\xff\xd8\xff":
            raise ValueError("kein JPEG")
        frames.append(frame)
        if len(frames) > MAX_BURST_FRAMES:
            raise ValueError("zu viele Bilder")
    if not frames:
        raise ValueError("leer")
    return frames
