#!/usr/bin/env python3
"""
Einheitlicher Start der Foto-Aktion: python run.py [Optionen]

Startet in einem Programm
  - den Foto-Server (Laptop-Seite, Handy-Livebild, Foto-Abholung per Tunnel) und
  - das Admin-Fenster (Handy-QR, Status, Fotos löschen, Protokoll).

Fehlende Pakete (cryptography, segno, pillow, ...) und cloudflared werden bei Bedarf installiert.
Der Standard-Tunnel ngrok muss separat installiert und mit einem Authtoken eingerichtet werden.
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
os.chdir(ROOT)
sys.path.insert(0, ROOT)

if __name__ == "__main__":
    import foto_server

    try:
        foto_server.main()
    except KeyboardInterrupt:
        print("\nBeendet.")
