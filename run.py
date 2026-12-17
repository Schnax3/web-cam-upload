#!/usr/bin/env python3
"""
Einheitlicher Start der Foto-Aktion: python run.py [--reload] [Optionen]

Startet in einem Programm
  - den Foto-Server (Laptop-Seite, Handy-Livebild, Foto-Abholung per Tunnel) und
  - das Admin-Fenster (Handy-QR, Status, Fotos löschen, Protokoll).

Fehlende Pakete (cryptography, segno, pillow, ...) und cloudflared werden bei Bedarf installiert.
Der Standard-Tunnel ngrok muss separat installiert und mit einem Authtoken eingerichtet werden.
Stürzt der Server ab, startet ihn run.py nach 3 Sekunden automatisch neu (FOTO_NO_WATCHDOG=1 schaltet das ab).
Mit --reload startet der Server nach Änderungen an Quell- und Webdateien kontrolliert neu.
Alle Optionen von foto_server.py gelten hier ebenso, z. B.:
    python run.py --ttl 30          Fotos erst nach 30 Minuten löschen
    python run.py --no-admin        ohne Admin-Fenster
    python run.py --help            alle Optionen
"""
import os
import sys

if sys.version_info < (3, 8):
    sys.exit("Bitte Python 3.8 oder neuer verwenden (https://www.python.org/downloads/).")

ROOT = os.path.dirname(os.path.abspath(__file__))
# Lokale Dateien und ignorierte Einstellungen relativ zu diesem Skript statt zum Terminal finden.
os.chdir(ROOT)
# So lässt sich foto_server.py auch aus einem anderen Arbeitsverzeichnis importieren.
sys.path.insert(0, ROOT)

WATCHED_EXTENSIONS = {".py", ".html", ".css", ".js", ".svg"}
IGNORED_DIRECTORIES = {
    ".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache",
    "tests", "photos", "consent", "profiles",
}


def source_signature(root=ROOT):
    """Dateinamen, Änderungszeiten und Größen der Dateien für den Hot-Reload beobachten."""
    signature = []
    for current, directories, filenames in os.walk(root):
        directories[:] = [name for name in directories if name not in IGNORED_DIRECTORIES and not name.startswith(".")]
        for filename in filenames:
            if os.path.splitext(filename)[1].lower() not in WATCHED_EXTENSIONS or filename.startswith("."):
                continue
            path = os.path.join(current, filename)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            signature.append((os.path.relpath(path, root), stat.st_mtime_ns, stat.st_size))
    return tuple(sorted(signature))


def interrupt_on_break(_signum, _frame):
    """Windows-Strg+Break in einen normalen Python-Abbruch mit Cleanup umwandeln."""
    raise KeyboardInterrupt


def run_server():
    import foto_server

    try:
        foto_server.main()
    except KeyboardInterrupt:
        print("\nBeendet.")


def supervise(reload_on_change=False):
    """Startet den Server als Unterprozess und startet ihn bei einem Absturz automatisch neu (Tunnel, Kamera und Fotoliste
    kommen danach wieder; die Seiten verbinden sich selbst neu). Normales Beenden (Fenster schließen, Strg+C) beendet alles."""
    import signal
    import subprocess
    import time

    server_args = [arg for arg in sys.argv[1:] if arg != "--reload"]
    env = dict(os.environ, FOTO_CHILD="1")
    crashes = []
    current = {"p": None}
    first_start = True

    def stop_child(process):
        """Server mit Gelegenheit zum Aufräumen beenden, bevor ein harter Abbruch nötig wird."""
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                process.send_signal(signal.SIGINT)
        except (OSError, ValueError):
            process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(5)

    def wait_for_child(process, baseline):
        """Wartet auf Prozessende oder auf eine Quelländerung, die eine kurze Entprellung übersteht."""
        changed_at = None
        candidate = baseline
        while process.poll() is None:
            current_signature = source_signature()
            if current_signature != candidate:
                candidate = current_signature
                changed_at = time.monotonic()
            elif changed_at is not None and time.monotonic() - changed_at >= 1:
                return True
            time.sleep(.4)
        return False

    def stop(*_):
        p = current["p"]
        if p:
            stop_child(p)
        sys.exit(0)

    try:
        signal.signal(signal.SIGTERM, stop)
        if hasattr(signal, "SIGBREAK"):
            signal.signal(signal.SIGBREAK, stop)
    except (ValueError, OSError, AttributeError):
        pass
    while True:
        child_env = dict(env)
        if not first_start:
            child_env["FOTO_NO_BROWSER"] = "1"
        baseline = source_signature() if reload_on_change else None
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
        current["p"] = p = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__)] + server_args,
            env=child_env, creationflags=creationflags)
        first_start = False
        try:
            reload_requested = wait_for_child(p, baseline) if reload_on_change else False
            if reload_requested:
                print("\nÄnderung erkannt – Foto-Server wird neu geladen …", flush=True)
                stop_child(p)
            code = p.wait()
        except KeyboardInterrupt:
            stop_child(p)
            print("\nBeendet.")
            return 0
        if reload_requested:
            crashes = []
            continue
        if code == 0:
            return 0
        now = time.time()
        crashes = [t for t in crashes if now - t < 600] + [now]
        if len(crashes) > 5:
            print(f"\n!! Der Server ist {len(crashes)}-mal in 10 Minuten abgestürzt (Code {code}). Ich gebe auf. Bitte Meldungen oben prüfen.")
            return code or 1
        print(f"\n!! Der Server wurde unerwartet beendet (Code {code}). Neustart in 3 Sekunden … (Abbrechen mit Strg+C)")
        try:
            time.sleep(3)
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    if os.environ.get("FOTO_CHILD") or os.environ.get("FOTO_NO_WATCHDOG"):
        import signal
        if hasattr(signal, "SIGBREAK"):
            signal.signal(signal.SIGBREAK, interrupt_on_break)
        run_server()
    else:
        sys.exit(supervise(reload_on_change="--reload" in sys.argv[1:]))
