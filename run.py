#!/usr/bin/env python3
"""
Einheitlicher Start der Foto-Aktion: python run.py [Optionen]

Startet in einem Programm
  - den Foto-Server (Laptop-Seite, Handy-Livebild, Foto-Abholung per Tunnel) und
  - das Admin-Fenster (Handy-QR, Status, Fotos löschen, Protokoll).

Fehlende Pakete (cryptography, segno, pillow, ...) und cloudflared werden bei Bedarf installiert.
Der Standard-Tunnel ngrok muss separat installiert und mit einem Authtoken eingerichtet werden.
Stürzt der Server ab, startet ihn run.py nach 3 Sekunden automatisch neu (FOTO_NO_WATCHDOG=1 schaltet das ab).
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

def run_server():
    import foto_server

    try:
        foto_server.main()
    except KeyboardInterrupt:
        print("\nBeendet.")


def supervise():
    """Startet den Server als Unterprozess und startet ihn bei einem Absturz automatisch neu (Tunnel, Kamera und Fotoliste
    kommen danach wieder; die Seiten verbinden sich selbst neu). Normales Beenden (Fenster schließen, Strg+C) beendet alles."""
    import signal
    import subprocess
    import time

    env = dict(os.environ, FOTO_CHILD="1")
    crashes = []
    current = {"p": None}

    def stop(*_):
        p = current["p"]
        if p and p.poll() is None:
            p.terminate()
        sys.exit(0)

    try:
        signal.signal(signal.SIGTERM, stop)
    except (ValueError, OSError, AttributeError):
        pass
    while True:
        current["p"] = p = subprocess.Popen([sys.executable, os.path.abspath(__file__)] + sys.argv[1:], env=env)
        try:
            code = p.wait()
        except KeyboardInterrupt:
            try:
                p.wait(10)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                p.terminate()
            print("\nBeendet.")
            return 0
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
        run_server()
    else:
        sys.exit(supervise())
