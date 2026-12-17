"""
Admin-Fenster der Foto-Aktion (eigenes Python-Fenster mit tkinter, kein Browser).

Zeigt den Handy-Kopplungs-QR, den Status, alle gespeicherten Fotos (mit Vorschau, Löschen)
und das Protokoll. Wird von foto_server.py im Hauptthread gestartet; Schließen des Fensters
beendet (nach Rückfrage) den Server.
"""
from __future__ import annotations

import datetime
import json
import re
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from pathlib import Path

theme_css = Path(__file__).with_name("theme.css").read_text(encoding="utf-8")
css_variables = dict(re.findall(r"^\s*(--[\w-]+)\s*:\s*([^;]+);", theme_css, re.MULTILINE))
theme_keys = {
    "background": "--background",
    "panel": "--panel",
    "text": "--text",
    "muted": "--muted",
    "accent": "--accent",
    "success": "--ok",
    "error": "--err",
    "secondary": "--secondary",
    "surface_dark": "--surface-dark",
    "danger": "--danger",
    "warning": "--warning",
    "warning_panel": "--warning-panel",
    "warning_text": "--warning-text",
    "log_text": "--log-text",
    "placeholder": "--placeholder",
    "accent_text": "--accent-text",
}
THEME = {key: css_variables[variable] for key, variable in theme_keys.items()}

BG = THEME["background"]
PANEL = THEME["panel"]
TEXT = THEME["text"]
MUTED = THEME["muted"]
ACCENT = THEME["accent"]
OK = THEME["success"]
ERR = THEME["error"]
SECONDARY = THEME["secondary"]
SURFACE_DARK = THEME["surface_dark"]
DANGER = THEME["danger"]
WARNING = THEME["warning"]
WARNING_PANEL = THEME["warning_panel"]
WARNING_TEXT = THEME["warning_text"]
LOG_TEXT = THEME["log_text"]
PLACEHOLDER = THEME["placeholder"]
BUTTON_TEXT = THEME["accent_text"]
QR_WHITE = "#ffffff"
QR_BLACK = "#000000"


class NoDisplay(Exception):
    """Es gibt keinen Bildschirm, auf dem ein Fenster geöffnet werden könnte."""


# Tasten, die allein nichts bedeuten (Umschalter) und beim Anlernen ignoriert werden
_MODIFIERS = {"Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Meta_L", "Meta_R", "Super_L", "Super_R",
              "Caps_Lock", "Num_Lock", "Scroll_Lock", "ISO_Level3_Shift", "Mode_switch", "Win_L", "Win_R"}
# Tk-Tastenname -> Tastenname im Browser (KeyboardEvent.key), damit die Laptop-Seite dieselbe Taste erkennt
_JS_KEYS = {"Prior": "PageUp", "Next": "PageDown", "Left": "ArrowLeft", "Right": "ArrowRight", "Up": "ArrowUp",
            "Down": "ArrowDown", "Home": "Home", "End": "End", "Tab": "Tab", "BackSpace": "Backspace",
            "Delete": "Delete", "Insert": "Insert", "space": " "}


def js_key_for(event):
    """(Browser-Tastenname, Anzeigename) für eine Tk-Tastenaktion oder None, wenn die Taste nicht verwendbar ist."""
    ks = event.keysym
    if ks in _JS_KEYS:
        key = _JS_KEYS[ks]
    elif re.fullmatch(r"F([1-9]|1[0-2])", ks):
        key = ks
    elif len(event.char) == 1 and event.char.isprintable() and not event.char.isspace():
        key = event.char
    else:
        return None
    return key, ("Leertaste" if key == " " else key)


def fmt_left(sec):
    """Verbleibende Foto-Aufbewahrungszeit für die Tabelle als Minuten und Sekunden formatieren."""
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def fmt_size(n):
    """Dateigröße kompakt für die Fotoliste im Admin-Fenster anzeigen."""
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def run(api, auto_close_ms=None):
    """Admin-Fenster mit den von foto_server bereitgestellten Server-Callbacks aufbauen.

    Die Callbacks entkoppeln die Oberfläche von HTTP-Handlern und Serverzustand.
    auto_close_ms dient nur dazu, das Fenster in UI-Tests ohne Eingabe zu schließen.
    """
    try:
        root = tk.Tk()
    except tk.TclError as e:
        raise NoDisplay(str(e))

    # QR-Code und Vorschaubilder brauchen kleine Zusatzpakete (werden bei Bedarf installiert)
    segno = None
    if api["install"]("segno"):
        import segno  # noqa: F811
    PILImage = ImageTk = None
    if api["install"]("PIL", "pillow"):
        try:
            from PIL import Image as PILImage, ImageTk  # noqa: F811
        except ImportError:
            PILImage = ImageTk = None

    root.title("Admin – " + api.get("title", "Foto-Aktion"))
    screen_width = root.winfo_screenwidth()
    screen_height = root.winfo_screenheight()
    window_width = min(1080, max(600, screen_width - 40))
    window_height = min(740, max(480, screen_height - 80))
    root.geometry(f"{window_width}x{window_height}")
    root.minsize(min(860, window_width), min(600, window_height))
    root.configure(bg=BG)
    # Fenster in den Vordergrund holen (sonst liegt es leicht hinter dem Browser)
    root.lift()
    root.attributes("-topmost", True)
    root.after(800, lambda: root.attributes("-topmost", False))
    root.focus_force()

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=26, borderwidth=0)
    style.configure("Treeview.Heading", background=SECONDARY, foreground=TEXT, relief="flat")
    style.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", BUTTON_TEXT)])
    style.configure("Vertical.TScrollbar", background=SECONDARY, troughcolor=PANEL, borderwidth=0)

    def panel(parent, title):
        f = tk.Frame(parent, bg=PANEL, padx=14, pady=12)
        tk.Label(f, text=title.upper(), bg=PANEL, fg=MUTED, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 8))
        return f

    def button(parent, text, cmd, color=ACCENT):
        return tk.Button(parent, text=text, command=cmd, bg=color, fg=BUTTON_TEXT, activebackground=color,
                         activeforeground=BUTTON_TEXT, relief="flat", bd=0, padx=14, pady=7, cursor="hand2",
                         font=("Segoe UI", 10, "bold"))

    # ---------- Kopf: Status ----------
    head = tk.Frame(root, bg=BG)
    head.pack(fill="x", padx=14, pady=(12, 0))
    tk.Label(head, text="🛠  Admin", bg=BG, fg=TEXT, font=("Segoe UI", 16, "bold")).pack(side="left")
    chips = {}
    for key in ("phone", "tunnel", "server"):
        chips[key] = tk.Label(head, text="", bg=SECONDARY, fg=MUTED, padx=10, pady=3, font=("Segoe UI", 9, "bold"))
        chips[key].pack(side="right", padx=(6, 0))

    def chip(key, text, color=None):
        chips[key].configure(text=text, fg=color or MUTED)

    camera_lookup = {}

    def camera_choices(snapshot):
        """Stabile Auswahl-IDs und lesbare Namen aus der aktuellen Geräteliste bilden."""
        choices = [
            ("auto", "Automatik (WLAN-Handy bevorzugen)"),
            ("wifi", "Handy über WLAN"),
        ]
        for index, device in enumerate(snapshot.get("camera_devices", []), 1):
            label = device["label"].strip() or f"Kamera {index}"
            display = f"Laptop: {label}"
            if display in {text for _, text in choices}:
                display += f" #{index}"
            choices.append(("device:" + device["deviceId"], display))
        return choices

    def open_settings():
        """Dialog zum Auswählen und Speichern der Startkamera öffnen."""
        try:
            snapshot = api["snapshot"]()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Einstellungen", f"Kameraliste konnte nicht geladen werden: {e}", parent=root)
            return

        choices = camera_choices(snapshot)
        lookup = {display: key for key, display in choices}
        saved = snapshot.get("default_camera_selection", "auto")
        if saved not in lookup.values():
            unavailable = "Gespeicherte Kamera (derzeit nicht verfügbar)"
            choices.append((saved, unavailable))
            lookup[unavailable] = saved

        dialog = tk.Toplevel(root)
        dialog.title("Einstellungen")
        dialog.transient(root)
        dialog.configure(bg=BG)
        dialog.resizable(False, False)
        frame = tk.Frame(dialog, bg=PANEL, padx=18, pady=16)
        frame.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(frame, text="STANDARDKAMERA", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 8))
        tk.Label(frame, text="Diese Kamera wird bei jedem Start automatisch ausgewählt.",
                 bg=PANEL, fg=MUTED, wraplength=360, justify="left",
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 10))
        setting_var = tk.StringVar()
        setting_combo = ttk.Combobox(frame, textvariable=setting_var, state="readonly",
                                     values=[display for _, display in choices], width=48)
        setting_combo.pack(fill="x")
        setting_combo.set(next((display for key, display in choices if key == saved), choices[0][1]))

        winter_var = tk.BooleanVar(value=snapshot.get("winter_mode", False))
        tk.Checkbutton(frame, text="Schneeflocken auf der Laptop-Anzeige",
                       variable=winter_var, bg=PANEL, fg=TEXT, selectcolor=SURFACE_DARK,
                       activebackground=PANEL, activeforeground=TEXT).pack(anchor="w", pady=(12, 0))

        def save_settings():
            """Standardkamera speichern; bei Fehler bleibt der Dialog geöffnet."""
            selection = lookup.get(setting_var.get())
            try:
                if not selection:
                    raise ValueError("Bitte eine gültige Kamera auswählen.")
                api["set_default_camera"](selection)
            except (OSError, ValueError) as e:
                messagebox.showerror("Einstellungen", str(e), parent=dialog)
                return
            dialog.destroy()

        # Veranstaltung (Profil), Öffnungszeiten, Lösch-PIN
        def section(title, hint):
            tk.Label(frame, text=title, bg=PANEL, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(16, 4))
            tk.Label(frame, text=hint, bg=PANEL, fg=MUTED, wraplength=360, justify="left", font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 6))

        profiles = snapshot.get("profiles", [])
        section("VERANSTALTUNG", "Profile liegen im Ordner profiles/ (eigener Rahmentext, Logos, Aufbewahrungszeit, Links, Einverständnis).")
        profile_var = tk.StringVar(value=snapshot.get("profile") or "(keine)")
        ttk.Combobox(frame, textvariable=profile_var, state="readonly", values=["(keine)"] + profiles, width=48).pack(fill="x")
        section("ÖFFNUNGSZEITEN", "Zum Beispiel 10:00-17:00. Außerhalb ist die Kamera gesperrt, beim Schließen werden alle Fotos gelöscht. Leer = immer geöffnet.")
        hours_var = tk.StringVar(value=snapshot.get("hours", ""))
        tk.Entry(frame, textvariable=hours_var, bg=SURFACE_DARK, fg=TEXT, insertbackground=TEXT, relief="flat").pack(fill="x", ipady=4)
        section("LÖSCH-PIN", "Wenn gesetzt, fragt das Löschen von Fotos (hier und in der Fernsteuerung) nach dieser PIN.")
        pin_var = tk.StringVar()
        pin_row = tk.Frame(frame, bg=PANEL)
        pin_row.pack(fill="x")
        tk.Entry(pin_row, textvariable=pin_var, show="*", bg=SURFACE_DARK, fg=TEXT, insertbackground=TEXT, relief="flat").pack(side="left", fill="x", expand=True, ipady=4)
        remove_pin = tk.BooleanVar(value=False)
        tk.Checkbutton(pin_row, text="PIN entfernen" if snapshot.get("pin_set") else "keine PIN gesetzt", variable=remove_pin,
                       state="normal" if snapshot.get("pin_set") else "disabled", bg=PANEL, fg=TEXT, selectcolor=SURFACE_DARK,
                       activebackground=PANEL, activeforeground=TEXT).pack(side="left", padx=(10, 0))
        tk.Label(frame, text="Neue PIN eintippen, um sie zu setzen oder zu ändern." if snapshot.get("pin_set") else "PIN eintippen, um sie zu setzen.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))

        def save_settings_all():
            try:
                selection = lookup.get(setting_var.get())
                if not selection:
                    raise ValueError("Bitte eine gültige Kamera auswählen.")
                if profile_var.get() != (snapshot.get("profile") or "(keine)"):
                    api["set_profile"]("" if profile_var.get() == "(keine)" else profile_var.get())
                if hours_var.get().strip() != snapshot.get("hours", ""):
                    api["set_hours"](hours_var.get())
                if remove_pin.get():
                    if not api["check_pin"](simpledialog.askstring("Lösch-PIN", "Aktuelle PIN zum Entfernen:", show="*", parent=dialog) or ""):
                        raise ValueError("Falsche PIN.")
                    api["set_pin"](None)
                elif pin_var.get():
                    if snapshot.get("pin_set") and not api["check_pin"](simpledialog.askstring("Lösch-PIN", "Aktuelle PIN:", show="*", parent=dialog) or ""):
                        raise ValueError("Falsche PIN.")
                    api["set_pin"](pin_var.get())
                if winter_var.get() != snapshot.get("winter_mode", False):
                    api["set_winter_mode"](winter_var.get())
                api["set_default_camera"](selection)
            except (OSError, ValueError) as e:
                messagebox.showerror("Einstellungen", str(e), parent=dialog)
                return
            dialog.destroy()

        actions = tk.Frame(frame, bg=PANEL)
        actions.pack(fill="x", pady=(14, 0))
        button(actions, "Speichern", save_settings_all).pack(side="right")
        tk.Button(actions, text="Abbrechen", command=dialog.destroy, bg=SECONDARY, fg=TEXT,
                  activebackground=SECONDARY, activeforeground=TEXT, relief="flat", bd=0,
                  padx=14, pady=7, cursor="hand2", font=("Segoe UI", 10, "bold")).pack(side="right", padx=(0, 8))
        dialog.grab_set()

    button(head, "⚙ Einstellungen", open_settings, SECONDARY).pack(side="left", padx=(12, 0))

    def paint_qr(canvas, size, url):
        canvas.delete("all")
        if segno is None:
            canvas.create_text(size // 2, size // 2, text="QR nicht möglich:\npip install segno", fill=PLACEHOLDER, justify="center")
            return
        matrix = [list(row) for row in segno.make(url, error="m", micro=False).matrix]
        n = len(matrix)
        cell = size / (n + 4)
        for r, row in enumerate(matrix):
            for c, v in enumerate(row):
                if v:
                    x0, y0 = (c + 2) * cell, (r + 2) * cell
                    canvas.create_rectangle(x0, y0, x0 + cell + 0.5, y0 + cell + 0.5, fill=QR_BLACK, width=0)

    def open_remote():
        try:
            url = api["snapshot"]().get("remote_url")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Fernsteuerung", str(e), parent=root)
            return
        dialog = tk.Toplevel(root)
        dialog.title("Fernsteuerung")
        dialog.transient(root)
        dialog.configure(bg=BG)
        dialog.resizable(False, False)
        frame = tk.Frame(dialog, bg=PANEL, padx=18, pady=16)
        frame.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(frame, text="FERNSTEUERUNG", bg=PANEL, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 8))
        if not url:
            tk.Label(frame, text="Keine WLAN-Adresse gefunden. Server mit --lan-ip starten.", bg=PANEL, fg=ERR,
                     wraplength=320, justify="left").pack(anchor="w")
        else:
            c = tk.Canvas(frame, width=280, height=280, bg=QR_WHITE, highlightthickness=0)
            c.pack()
            paint_qr(c, 280, url)
            tk.Label(frame, text="Mit dem eigenen Handy (selbes WLAN) scannen. Dort kann man auslösen und Fotos löschen. "
                     "Beim ersten Mal die Zertifikatswarnung bestätigen. Den Link nicht weitergeben.",
                     bg=PANEL, fg=MUTED, wraplength=320, justify="left", font=("Segoe UI", 9)).pack(anchor="w", pady=(8, 0))
            tk.Label(frame, text=url, bg=PANEL, fg=MUTED, wraplength=320, justify="left",
                     font=("Consolas", 8)).pack(anchor="w", pady=(6, 0))
        button(frame, "Schließen", dialog.destroy, SECONDARY).pack(anchor="e", pady=(12, 0))

    button(head, "📱 Fernsteuerung", open_remote, SECONDARY).pack(side="left", padx=(8, 0))

    def export_log():
        path = filedialog.asksaveasfilename(parent=root, title="Protokoll speichern", defaultextension=".zip",
                                            initialfile="foto-protokoll-" + datetime.datetime.now().strftime("%Y%m%d-%H%M") + ".zip",
                                            filetypes=[("ZIP-Datei", "*.zip")])
        if not path:
            return
        try:
            api["export_log"](path)
            messagebox.showinfo("Protokoll", "Gespeichert:\n" + path + "\n\nEnthält Protokoll, Versionen und Einstellungen (ohne PIN), keine Fotos.", parent=root)
        except (OSError, ValueError) as e:
            messagebox.showerror("Protokoll", str(e), parent=root)

    def photo_of_the_day():
        files = api["consent_files"]()
        dialog = tk.Toplevel(root)
        dialog.title("Foto des Tages")
        dialog.transient(root)
        dialog.configure(bg=BG)
        frame = tk.Frame(dialog, bg=PANEL, padx=18, pady=16)
        frame.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(frame, text="FOTO DES TAGES", bg=PANEL, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        info = tk.Label(frame, text="", bg=PANEL, fg=MUTED, wraplength=380, justify="left", font=("Segoe UI", 9))
        info.pack(anchor="w", pady=(4, 8))
        img_lbl = tk.Label(frame, bg=SURFACE_DARK, fg=MUTED, width=48, height=14)
        img_lbl.pack()
        keep = {"img": None, "path": None}

        def pick():
            path = api["consent_pick"]()
            keep["img"] = None
            keep["path"] = path
            if not path:
                info.configure(text="Noch kein Foto mit Einverständnis. Das Einverständnis gibt es nur, wenn das Profil einen consent_text hat.")
                img_lbl.configure(image="", text="(leer)")
                return
            info.configure(text=f"{len(api['consent_files']())} Foto(s) mit Einverständnis. Ausgewählt (zufällig):\n{path}")
            if PILImage is None or ImageTk is None:
                img_lbl.configure(image="", text="(Vorschau nur mit Pillow)")
                return
            try:
                im = PILImage.open(path)
                im.thumbnail((420, 320))
                keep["img"] = ImageTk.PhotoImage(im)
                img_lbl.configure(image=keep["img"], text="", width=im.width, height=im.height)
            except Exception:  # noqa: BLE001
                img_lbl.configure(image="", text="Vorschau nicht möglich")

        row = tk.Frame(frame, bg=PANEL)
        row.pack(fill="x", pady=(12, 0))
        button(row, "🎲 Anderes Foto", pick).pack(side="left")
        button(row, "📂 Ordner öffnen", lambda: api["open_consent_folder"](), SECONDARY).pack(side="left", padx=(8, 0))
        button(row, "Schließen", dialog.destroy, SECONDARY).pack(side="right")
        pick()

    button(head, "🏆 Foto des Tages", photo_of_the_day, SECONDARY).pack(side="left", padx=(8, 0))
    button(head, "📦 Protokoll exportieren", export_log, SECONDARY).pack(side="left", padx=(8, 0))

    def selftest(auto=False):
        """Prüfliste mit grünen, orangen und roten Punkten. Bei auto nur öffnen, wenn etwas rot ist."""
        try:
            items = api["selftest"]()
        except Exception as e:  # noqa: BLE001
            if not auto:
                messagebox.showerror("Selbsttest", str(e), parent=root)
            return
        if auto and not any(i["ok"] is False for i in items):
            return
        dialog = tk.Toplevel(root)
        dialog.title("Selbsttest")
        dialog.transient(root)
        dialog.configure(bg=BG)
        frame = tk.Frame(dialog, bg=PANEL, padx=18, pady=16)
        frame.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(frame, text="SELBSTTEST", bg=PANEL, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        box = tk.Frame(frame, bg=PANEL)
        box.pack(fill="x", pady=(8, 0))

        def fill(entries):
            for w in box.winfo_children():
                w.destroy()
            for i in entries:
                color, mark = (OK, "✓") if i["ok"] is True else ((ERR, "✗") if i["ok"] is False else (WARNING, "!"))
                row = tk.Frame(box, bg=PANEL)
                row.pack(fill="x", pady=2)
                tk.Label(row, text=mark, bg=PANEL, fg=color, width=2, font=("Segoe UI", 11, "bold")).pack(side="left")
                tk.Label(row, text=i["name"], bg=PANEL, fg=TEXT, width=20, anchor="w", font=("Segoe UI", 9, "bold")).pack(side="left")
                tk.Label(row, text=i["detail"], bg=PANEL, fg=MUTED, wraplength=360, justify="left", anchor="w", font=("Segoe UI", 9)).pack(side="left")

        def again():
            try:
                fill(api["selftest"]())
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Selbsttest", str(e), parent=dialog)

        fill(items)
        row = tk.Frame(frame, bg=PANEL)
        row.pack(fill="x", pady=(12, 0))
        button(row, "🔄 Erneut prüfen", again).pack(side="left")
        button(row, "Schließen", dialog.destroy, SECONDARY).pack(side="right")

    button(head, "🩺 Selbsttest", selftest, SECONDARY).pack(side="left", padx=(8, 0))

    body = tk.Frame(root, bg=BG)
    body.pack(fill="both", expand=True, padx=14, pady=12)
    body.columnconfigure(1, weight=1)
    body.rowconfigure(0, weight=1)

    # ---------- links: QR und Adressen ----------
    left = tk.Frame(body, bg=BG, width=290)
    left.grid(row=0, column=0, sticky="ns", padx=(0, 12))

    p_qr = panel(left, "Handy koppeln")
    p_qr.pack(fill="x")
    QR = 250
    qr_canvas = tk.Canvas(p_qr, width=QR, height=QR, bg=QR_WHITE, highlightthickness=0)
    qr_canvas.pack()
    qr_hint = tk.Label(p_qr, text="Handy quer halten, ins selbe WLAN, QR-Code scannen. Beim ersten Mal die "
                       "Zertifikatswarnung bestätigen („Erweitert“ → „Trotzdem fortfahren“) und die Kamera erlauben.",
                       bg=PANEL, fg=MUTED, wraplength=250, justify="left", font=("Segoe UI", 9))
    qr_hint.pack(anchor="w", pady=(8, 0))
    qr_link = tk.Label(p_qr, text="", bg=PANEL, fg=MUTED, wraplength=250, justify="left", font=("Consolas", 8))
    qr_link.pack(anchor="w", pady=(6, 0))

    p_camera = panel(left, "Kamera verwenden")
    p_camera.pack(fill="x", pady=(12, 0))
    camera_var = tk.StringVar()
    camera_combo = ttk.Combobox(p_camera, textvariable=camera_var, state="readonly")
    camera_combo.pack(fill="x")
    camera_hint = tk.Label(p_camera, text="Erlaube den Kamerazugriff auf der Laptop-Seite, um Kameras zu finden.",
                           bg=PANEL, fg=MUTED, wraplength=250, justify="left", font=("Segoe UI", 9))
    camera_hint.pack(anchor="w", pady=(6, 0))
    display_layout_choices = (
        ("Automatisch (größtes Bild)", "auto"),
        ("Manuell: rechts", "side"),
        ("Manuell: unten", "bottom"),
    )
    display_layout_lookup = {label: layout for label, layout in display_layout_choices}
    display_layout_var = tk.StringVar()
    tk.Label(p_camera, text="QR-Code und Fotoanzeige", bg=PANEL, fg=MUTED,
             font=("Segoe UI", 9)).pack(anchor="w", pady=(8, 2))
    display_layout_combo = ttk.Combobox(
        p_camera, textvariable=display_layout_var, state="readonly",
        values=[label for label, _ in display_layout_choices],
    )
    display_layout_combo.pack(fill="x")
    last_shoot = {"at": 0.0}

    def trigger_shoot(_event=None):
        """Enter und Schaltfläche entprellen, damit Tastaturwiederholung keine Fotos stapelt."""
        now = time.monotonic()
        if now - last_shoot["at"] < 0.6:
            return "break"
        last_shoot["at"] = now
        try:
            api["shoot"]()
        except ValueError as e:
            messagebox.showerror("Auslösen", str(e), parent=root)
        return "break"

    button(p_camera, "📸  Auslösen (Enter)", trigger_shoot).pack(fill="x", pady=(8, 0))

    # Funk-Auslöser (z. B. Presenter/Fernauslöser, der eine Taste sendet): Taste anlernen, Enter bleibt
    trig = {"info": None, "learning": False}
    trig_lbl = tk.Label(p_camera, text="Funk-Auslöser: nicht angelernt", bg=PANEL, fg=MUTED, wraplength=250,
                        justify="left", font=("Segoe UI", 9))
    trig_row = tk.Frame(p_camera, bg=PANEL)

    def show_trigger():
        if trig["learning"]:
            trig_lbl.configure(text="Drücke jetzt die Taste am Funk-Auslöser … (Esc = abbrechen)", fg=ACCENT)
            learn_btn.configure(text="Warte auf Taste …")
        else:
            info = trig["info"]
            trig_lbl.configure(text=f"Funk-Auslöser: Taste „{info['label']}“" if info else "Funk-Auslöser: nicht angelernt",
                               fg=OK if info else MUTED)
            learn_btn.configure(text="🎯  Funk-Auslöser anlernen" if not info else "🎯  Neu anlernen")
        remove_btn.configure(state="normal" if trig["info"] and not trig["learning"] else "disabled")

    def start_learning():
        trig["learning"] = True
        show_trigger()
        root.focus_set()

    def remove_trigger():
        try:
            api["set_trigger_key"](None)
        except ValueError as e:
            messagebox.showerror("Funk-Auslöser", str(e), parent=root)
            return
        trig["info"] = None
        show_trigger()

    learn_btn = button(trig_row, "🎯  Funk-Auslöser anlernen", start_learning, SECONDARY)
    learn_btn.pack(side="left", fill="x", expand=True)
    remove_btn = button(trig_row, "✕", remove_trigger, SECONDARY)
    remove_btn.pack(side="left", padx=(6, 0))
    remove_btn.configure(state="disabled")
    trig_row.pack(fill="x", pady=(10, 0))
    trig_lbl.pack(anchor="w", pady=(6, 0))

    def on_key(event):
        if event.keysym in _MODIFIERS:
            return None
        if trig["learning"]:
            if event.keysym == "Escape":
                trig["learning"] = False
                show_trigger()
                return "break"
            found = js_key_for(event)
            if not found:
                trig_lbl.configure(text="Diese Taste kann nicht verwendet werden. Bitte eine andere Taste am Auslöser drücken (Esc = abbrechen).", fg=ERR)
                return "break"
            info = {"key": found[0], "keysym": event.keysym, "label": found[1]}
            try:
                api["set_trigger_key"](info)
            except ValueError as e:
                messagebox.showerror("Funk-Auslöser", str(e), parent=root)
                return "break"
            trig["info"], trig["learning"] = info, False
            show_trigger()
            return "break"
        info = trig["info"]
        if info and event.keysym.lower() == info["keysym"].lower():
            return trigger_shoot()
        return None

    root.bind("<Key>", on_key)
    root.bind("<Return>", lambda e: (trig_lbl.configure(text="Enter löst immer aus. Bitte eine andere Taste am Funk-Auslöser drücken.", fg=ERR), "break")[1]
              if trig["learning"] else trigger_shoot(e))

    def select_camera(_event=None):
        """Die im Hauptfenster gewählte temporäre Kameraquelle aktivieren."""
        selection = camera_lookup.get(camera_var.get())
        if selection:
            try:
                api["select_camera"](selection)
            except ValueError as e:
                messagebox.showerror("Kamera", str(e), parent=root)

    camera_combo.bind("<<ComboboxSelected>>", lambda e: (select_camera(e), root.focus_set()))

    def select_display_layout(_event=None):
        """Die Laptop-Seitenleiste automatisch oder an einer festen Position anzeigen."""
        layout = display_layout_lookup.get(display_layout_var.get())
        if layout:
            try:
                api["set_display_layout"](layout)
            except ValueError as e:
                messagebox.showerror("Laptop-Anzeige", str(e), parent=root)

    display_layout_combo.bind("<<ComboboxSelected>>", select_display_layout)

    p_url = panel(left, "Abhol-Adresse")
    p_url.pack(fill="x", pady=(12, 0))
    url_lbl = tk.Label(p_url, text="noch keine", bg=PANEL, fg=TEXT, wraplength=250, justify="left", font=("Consolas", 9))
    url_lbl.pack(anchor="w")
    ttl_lbl = tk.Label(p_url, text="", bg=PANEL, fg=MUTED, wraplength=250, justify="left", font=("Segoe UI", 9))
    ttl_lbl.pack(anchor="w", pady=(6, 0))

    # ---------- rechts: Fotos und Protokoll ----------
    right = tk.Frame(body, bg=BG)
    right.grid(row=0, column=1, sticky="nsew")
    right.columnconfigure(0, weight=1)
    right.rowconfigure(0, weight=3)
    right.rowconfigure(1, weight=2)

    p_ph = panel(right, "Fotos")
    p_ph.grid(row=0, column=0, sticky="nsew")
    p_ph.columnconfigure(0, weight=1)
    p_ph.rowconfigure(1, weight=1)
    count_lbl = tk.Label(p_ph, text="", bg=PANEL, fg=TEXT, font=("Segoe UI", 10, "bold"))
    count_lbl.place(relx=1.0, x=0, y=-2, anchor="ne")

    tools = tk.Frame(p_ph, bg=PANEL)
    tools.pack(fill="x", pady=(0, 8))
    tree_wrap = tk.Frame(p_ph, bg=PANEL)
    tree_wrap.pack(fill="both", expand=True)
    tree_wrap.columnconfigure(0, weight=1)
    tree_wrap.rowconfigure(0, weight=1)
    tree = ttk.Treeview(tree_wrap, columns=("zeit", "rest", "groesse", "hinweis"), show="headings", selectmode="extended", height=6)
    for col, title, w in (("zeit", "Aufgenommen", 100), ("rest", "Noch", 70), ("groesse", "Größe", 70), ("hinweis", "Hinweis", 110)):
        tree.heading(col, text=title)
        tree.column(col, width=w, anchor="w")
    tree.grid(row=0, column=0, sticky="nsew")
    sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=tree.yview)
    sb.grid(row=0, column=1, sticky="ns")
    tree.configure(yscrollcommand=sb.set)
    preview = tk.Label(tree_wrap, text="Foto auswählen für Vorschau", bg=SURFACE_DARK, fg=MUTED,
                       font=("Segoe UI", 9), justify="center", wraplength=240, anchor="center")
    preview.grid(row=0, column=2, sticky="nsew", padx=(10, 0))
    preview_layout: dict[str, bool | None] = {"side_by_side": None}

    def update_preview_layout(_event=None):
        """Bei wenig Platz die Vorschau unter statt neben der Fotoliste anordnen."""
        side_by_side = tree_wrap.winfo_width() >= 700
        if preview_layout["side_by_side"] == side_by_side:
            return
        preview_layout["side_by_side"] = side_by_side
        if side_by_side:
            preview.grid_configure(row=0, column=2, columnspan=1, padx=(10, 0), pady=0)
        else:
            preview.grid_configure(row=1, column=0, columnspan=3, padx=0, pady=(8, 0))

    tree_wrap.bind("<Configure>", update_preview_layout)
    tree_wrap.after_idle(update_preview_layout)
    keep: dict[str, object | None] = {"img": None}

    paths = {}

    def show_preview(_e=None):
        """Nur das gewählte Foto als Vorschau laden und die Tk-Bildreferenz behalten."""
        sel = tree.selection()
        keep["img"] = None
        if not sel:
            preview.configure(image="", text="Foto auswählen für Vorschau")
            return
        if PILImage is None or ImageTk is None:
            preview.configure(image="", text="(Vorschau nur mit Pillow:\npip install pillow)")
            return
        try:
            im = PILImage.open(paths[sel[0]])
            available_width = tree_wrap.winfo_width()
            if preview_layout["side_by_side"]:
                available_width -= 340
            else:
                available_width -= 20
            max_width = max(200, min(500, available_width))
            max_height = max(180, min(420, tree_wrap.winfo_height() - 20))
            im.thumbnail((max_width, max_height))
            keep["img"] = ImageTk.PhotoImage(im)
            preview.configure(image=keep["img"], text="")
        except Exception:  # noqa: BLE001
            preview.configure(image="", text="Vorschau nicht möglich")

    tree.bind("<<TreeviewSelect>>", show_preview)

    def pin_ok():
        """Fragt die Lösch-PIN ab, falls eine gesetzt ist. True = weiter."""
        try:
            if not api["snapshot"]().get("pin_set"):
                return True
            pin = simpledialog.askstring("Lösch-PIN", "PIN zum Löschen eingeben:", show="*", parent=root)
            if pin is None:
                return False
            if api["check_pin"](pin):
                return True
            messagebox.showerror("Lösch-PIN", "Falsche PIN.", parent=root)
        except ValueError as e:
            messagebox.showerror("Lösch-PIN", str(e), parent=root)
        return False

    def delete_selected():
        """Gewählte Foto-Token löschen und die Ansicht danach aktualisieren."""
        sel = list(tree.selection())
        if not sel:
            messagebox.showinfo("Löschen", "Bitte zuerst ein oder mehrere Fotos in der Liste auswählen.", parent=root)
            return
        if not pin_ok():
            return
        api["delete"](sel)
        refresh(once=True)

    def delete_all():
        """Vor dem Löschen aller Fotos warnen, da dadurch bestehende QR-Links ungültig werden."""
        if messagebox.askyesno("Alle Fotos löschen",
                               "Wirklich alle gespeicherten Fotos löschen?\nBereits gescannte QR-Codes funktionieren dann nicht mehr.",
                               parent=root) and pin_ok():
            api["delete"](None)
            refresh(once=True)

    button(tools, "🗑  Auswahl löschen", delete_selected, ERR).pack(side="left")
    button(tools, "Alle löschen", delete_all, DANGER).pack(side="left", padx=(8, 0))

    p_log = panel(right, "Protokoll")
    p_log.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
    log_wrap = tk.Frame(p_log, bg=PANEL)
    log_wrap.pack(fill="both", expand=True)
    log_wrap.columnconfigure(0, weight=1)
    log_wrap.rowconfigure(0, weight=1)
    log = tk.Text(log_wrap, height=8, bg=SURFACE_DARK, fg=LOG_TEXT, relief="flat", wrap="word", font=("Consolas", 9),
                  state="disabled", padx=8, pady=6)
    log.grid(row=0, column=0, sticky="nsew")
    lsb = ttk.Scrollbar(log_wrap, orient="vertical", command=log.yview)
    lsb.grid(row=0, column=1, sticky="ns")
    log.configure(yscrollcommand=lsb.set)
    log.tag_configure("t", foreground=MUTED)
    log.tag_configure("bad", foreground=ERR)

    # ---------- QR zeichnen ----------
    qr_state = {"url": object()}

    def draw_qr(url):
        """Die aktuelle Handy-Kopplungsadresse als scharfe schwarze Module zeichnen."""
        qr_canvas.delete("all")
        if not url:
            qr_canvas.create_text(QR // 2, QR // 2, text="Keine WLAN-Adresse gefunden.\nServer mit --lan-ip starten.",
                                  fill=PLACEHOLDER, justify="center")
            qr_link.configure(text="")
            return
        qr_link.configure(text=url)
        if segno is None:
            qr_canvas.create_text(QR // 2, QR // 2, text="QR nicht möglich:\npip install segno", fill=PLACEHOLDER, justify="center")
            return
        matrix = [list(row) for row in segno.make(url, error="m", micro=False).matrix]
        n = len(matrix)
        quiet = 2
        cell = QR / (n + 2 * quiet)
        for r, row in enumerate(matrix):
            for c, v in enumerate(row):
                if v:
                    x0 = (c + quiet) * cell
                    y0 = (r + quiet) * cell
                    qr_canvas.create_rectangle(x0, y0, x0 + cell + 0.5, y0 + cell + 0.5, fill=QR_BLACK, width=0)

    # ---------- Aktualisieren ----------
    state = {"last_log": 0, "photos_key": None, "after": None}
    update_lbl = tk.Label(root, text="", bg=WARNING_PANEL, fg=WARNING_TEXT, font=("Segoe UI", 9, "bold"), pady=5)
    root.after(1500 if auto_close_ms else 30000, lambda: selftest(auto=True))  # nach dem Start einmal prüfen, bei Fehlern automatisch zeigen

    def refresh(once=False):
        """Status, Kameraauswahl und Fotos aktualisieren sowie nur neue Protokollzeilen anhängen."""
        try:
            s = api["snapshot"]()
        except Exception as e:  # noqa: BLE001
            chip("server", "Fehler: " + str(e), ERR)
            s = None
        if s:
            chip("server", "Server ✓", OK)
            upd = s.get("update")
            if upd and upd.get("ahead"):
                update_lbl.configure(text=f"⬆ Update verfügbar: {upd['ahead']} neue Änderung(en) auf GitHub ({upd.get('message', '')}). Zum Aktualisieren im Ordner „git pull“ ausführen und neu starten.")
                if not update_lbl.winfo_ismapped():
                    update_lbl.pack(fill="x", before=body)
            elif update_lbl.winfo_ismapped():
                update_lbl.pack_forget()
            chip("tunnel", "Tunnel ✓" if s["tunnel"] else "Tunnel startet …", OK if s["tunnel"] else ERR)
            chip("phone", "Handy verbunden ✓" if s["phone"] else "Handy: nicht verbunden", OK if s["phone"] else MUTED)
            url_lbl.configure(text=s["tunnel"] or "noch keine")
            st = s.get("stats", {})
            ttl_lbl.configure(text=(f"Fotos werden nach {round(s['ttl'] / 60)} Minuten automatisch gelöscht."
                                    + (f"\nVeranstaltung: {s['profile']}" if s.get("profile") else "")
                                    + (f"\nÖffnungszeiten: {s['hours']}" + (" (jetzt geschlossen)" if s.get("closed") else "") if s.get("hours") else "")
                                    + f"\nHeute: {st.get('taken', 0)} Fotos, {st.get('picked', 0)} abgeholt"
                                    + f", 👍 {st.get('up', 0)} 👎 {st.get('down', 0)}, ✔ {st.get('consent', 0)} Einverständnis"))
            choices = camera_choices(s)
            camera_lookup.clear()
            camera_lookup.update({display: key for key, display in choices})
            camera_combo.configure(values=[display for _, display in choices])
            selected_camera = s.get("camera_selection", "auto")
            camera_var.set(next((display for key, display in choices if key == selected_camera),
                                choices[0][1]))
            selected_layout = s.get("display_layout", "auto")
            display_layout_var.set(next((label for label, layout in display_layout_choices
                                         if layout == selected_layout),
                                        display_layout_choices[0][0]))
            camera_hint.configure(
                text=("Laptop-/USB-Kameras erscheinen hier. Für das WLAN-Handy den QR-Code scannen."
                      if s.get("camera_devices") else
                      "Erlaube den Kamerazugriff auf der Laptop-Seite, um angeschlossene Kameras zu finden.")
            )
            if not trig["learning"] and s.get("trigger_key") != trig["info"]:
                trig["info"] = s.get("trigger_key")
                show_trigger()
            if s["lan_url"] != qr_state["url"]:
                qr_state["url"] = s["lan_url"]
                draw_qr(s["lan_url"])

            # Fotoliste abgleichen (Auswahl bleibt erhalten)
            existing = set(tree.get_children())
            current = {p["token"]: p for p in s["photos"]}
            for t in existing - set(current):
                tree.delete(t)
                paths.pop(t, None)
            for i, p in enumerate(s["photos"]):
                taken = datetime.datetime.now() - datetime.timedelta(seconds=p["age"])
                hints = ", ".join(("⚠ " if h == "unscharf" else "👁 ") + h for h in p.get("hints", []))
                vals = (taken.strftime("%H:%M:%S"), fmt_left(p["left"]), fmt_size(p["size"]), hints)
                if p["token"] in existing:
                    tree.item(p["token"], values=vals)
                else:
                    tree.insert("", i, iid=p["token"], values=vals)
                paths[p["token"]] = p["path"]
            count_lbl.configure(text=f"{len(s['photos'])} gespeichert")
            if not tree.selection():
                show_preview()

            # neue Protokollzeilen anhängen
            new = [e for e in s["log"] if e[0] > state["last_log"]]
            if new:
                at_end = log.yview()[1] >= 0.99
                log.configure(state="normal")
                for n, t, m in new:
                    stamp = datetime.datetime.fromtimestamp(t).strftime("%H:%M:%S")
                    log.insert("end", stamp + "  ", "t")
                    log.insert("end", m.strip() + "\n", "bad" if m.startswith("!!") else "")
                    state["last_log"] = n
                log.configure(state="disabled")
                if at_end:
                    log.see("end")
        if not once:
            state["after"] = root.after(1000, refresh)

    def on_close():
        """Vor dem Schließen des Admin-Fensters und des Servers eine Bestätigung verlangen."""
        if messagebox.askyesno("Beenden", "Server beenden?\nDann sind Laptop-Seite und Foto-Abholung nicht mehr erreichbar.", parent=root):
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    refresh()
    if auto_close_ms:
        root.after(auto_close_ms, root.destroy)
    root.mainloop()
