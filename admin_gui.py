"""
Admin-Fenster der Foto-Aktion (eigenes Python-Fenster mit tkinter, kein Browser).

Zeigt den Handy-Kopplungs-QR, den Status, alle gespeicherten Fotos (mit Vorschau, Löschen)
und das Protokoll. Wird von foto_server.py im Hauptthread gestartet; Schließen des Fensters
beendet (nach Rückfrage) den Server.
"""
import datetime
import time
import tkinter as tk
from tkinter import messagebox, ttk

BG = "#0f1420"
PANEL = "#1a2133"
TEXT = "#f2f5fb"
MUTED = "#98a2b8"
ACCENT = "#ff6b3d"
OK = "#3ddc97"
ERR = "#ff5470"


class NoDisplay(Exception):
    """Es gibt keinen Bildschirm, auf dem ein Fenster geöffnet werden könnte."""


def fmt_left(sec):
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def fmt_size(n):
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def run(api, auto_close_ms=None):
    """api: snapshot() -> dict, delete(tokens|None) -> int, install(name) -> bool, title.
    auto_close_ms: nur für Tests (Fenster nach dieser Zeit ohne Rückfrage schließen)."""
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
    root.geometry("1080x740")
    root.minsize(860, 600)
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
    style.configure("Treeview.Heading", background="#2b3550", foreground=TEXT, relief="flat")
    style.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", "#ffffff")])
    style.configure("Vertical.TScrollbar", background="#2b3550", troughcolor=PANEL, borderwidth=0)

    def panel(parent, title):
        f = tk.Frame(parent, bg=PANEL, padx=14, pady=12)
        tk.Label(f, text=title.upper(), bg=PANEL, fg=MUTED, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 8))
        return f

    def button(parent, text, cmd, color=ACCENT):
        return tk.Button(parent, text=text, command=cmd, bg=color, fg="#ffffff", activebackground=color,
                         activeforeground="#ffffff", relief="flat", bd=0, padx=14, pady=7, cursor="hand2",
                         font=("Segoe UI", 10, "bold"))

    # ---------- Kopf: Status ----------
    head = tk.Frame(root, bg=BG)
    head.pack(fill="x", padx=14, pady=(12, 0))
    tk.Label(head, text="🛠  Admin", bg=BG, fg=TEXT, font=("Segoe UI", 16, "bold")).pack(side="left")
    chips = {}
    for key in ("phone", "tunnel", "server"):
        chips[key] = tk.Label(head, text="", bg="#2b3550", fg=MUTED, padx=10, pady=3, font=("Segoe UI", 9, "bold"))
        chips[key].pack(side="right", padx=(6, 0))

    def chip(key, text, color=None):
        chips[key].configure(text=text, fg=color or MUTED)

    camera_lookup = {}

    def camera_choices(snapshot):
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

        def save_settings():
            selection = lookup.get(setting_var.get())
            try:
                if not selection:
                    raise ValueError("Bitte eine gültige Kamera auswählen.")
                api["set_default_camera"](selection)
            except (OSError, ValueError) as e:
                messagebox.showerror("Einstellungen", str(e), parent=dialog)
                return
            dialog.destroy()

        actions = tk.Frame(frame, bg=PANEL)
        actions.pack(fill="x", pady=(14, 0))
        button(actions, "Speichern", save_settings).pack(side="right")
        tk.Button(actions, text="Abbrechen", command=dialog.destroy, bg="#2b3550", fg=TEXT,
                  activebackground="#2b3550", activeforeground=TEXT, relief="flat", bd=0,
                  padx=14, pady=7, cursor="hand2", font=("Segoe UI", 10, "bold")).pack(side="right", padx=(0, 8))
        dialog.grab_set()

    button(head, "⚙ Einstellungen", open_settings, "#2b3550").pack(side="left", padx=(12, 0))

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
    qr_canvas = tk.Canvas(p_qr, width=QR, height=QR, bg="#ffffff", highlightthickness=0)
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
    last_shoot = {"at": 0.0}

    def trigger_shoot(_event=None):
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
    root.bind("<Return>", trigger_shoot)

    def select_camera(_event=None):
        selection = camera_lookup.get(camera_var.get())
        if selection:
            try:
                api["select_camera"](selection)
            except ValueError as e:
                messagebox.showerror("Kamera", str(e), parent=root)

    camera_combo.bind("<<ComboboxSelected>>", select_camera)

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
    tree = ttk.Treeview(tree_wrap, columns=("zeit", "rest", "groesse"), show="headings", selectmode="extended", height=6)
    for col, title, w in (("zeit", "Aufgenommen", 120), ("rest", "Noch", 90), ("groesse", "Größe", 90)):
        tree.heading(col, text=title)
        tree.column(col, width=w, anchor="w")
    tree.grid(row=0, column=0, sticky="nsew")
    sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=tree.yview)
    sb.grid(row=0, column=1, sticky="ns")
    tree.configure(yscrollcommand=sb.set)
    preview = tk.Label(tree_wrap, text="Foto auswählen für Vorschau", bg="#11172a", fg=MUTED, width=34,
                       font=("Segoe UI", 9))
    preview.grid(row=0, column=2, sticky="nsew", padx=(10, 0))
    keep: dict[str, object | None] = {"img": None}

    paths = {}

    def show_preview(_e=None):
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
            im.thumbnail((300, 260))
            keep["img"] = ImageTk.PhotoImage(im)
            preview.configure(image=keep["img"], text="")
        except Exception:  # noqa: BLE001
            preview.configure(image="", text="Vorschau nicht möglich")

    tree.bind("<<TreeviewSelect>>", show_preview)

    def delete_selected():
        sel = list(tree.selection())
        if not sel:
            messagebox.showinfo("Löschen", "Bitte zuerst ein oder mehrere Fotos in der Liste auswählen.", parent=root)
            return
        api["delete"](sel)
        refresh(once=True)

    def delete_all():
        if messagebox.askyesno("Alle Fotos löschen",
                               "Wirklich alle gespeicherten Fotos löschen?\nBereits gescannte QR-Codes funktionieren dann nicht mehr.",
                               parent=root):
            api["delete"](None)
            refresh(once=True)

    button(tools, "🗑  Auswahl löschen", delete_selected, ERR).pack(side="left")
    button(tools, "Alle löschen", delete_all, "#8a2f43").pack(side="left", padx=(8, 0))

    p_log = panel(right, "Protokoll")
    p_log.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
    log_wrap = tk.Frame(p_log, bg=PANEL)
    log_wrap.pack(fill="both", expand=True)
    log_wrap.columnconfigure(0, weight=1)
    log_wrap.rowconfigure(0, weight=1)
    log = tk.Text(log_wrap, height=8, bg="#0b0f1a", fg="#c9d2e6", relief="flat", wrap="word", font=("Consolas", 9),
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
        qr_canvas.delete("all")
        if not url:
            qr_canvas.create_text(QR // 2, QR // 2, text="Keine WLAN-Adresse gefunden.\nServer mit --lan-ip starten.",
                                  fill="#333", justify="center")
            qr_link.configure(text="")
            return
        qr_link.configure(text=url)
        if segno is None:
            qr_canvas.create_text(QR // 2, QR // 2, text="QR nicht möglich:\npip install segno", fill="#333", justify="center")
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
                    qr_canvas.create_rectangle(x0, y0, x0 + cell + 0.5, y0 + cell + 0.5, fill="#000000", width=0)

    # ---------- Aktualisieren ----------
    state = {"last_log": 0, "photos_key": None, "after": None}

    def refresh(once=False):
        try:
            s = api["snapshot"]()
        except Exception as e:  # noqa: BLE001
            chip("server", "Fehler: " + str(e), ERR)
            s = None
        if s:
            chip("server", "Server ✓", OK)
            chip("tunnel", "Tunnel ✓" if s["tunnel"] else "Tunnel startet …", OK if s["tunnel"] else ERR)
            chip("phone", "Handy verbunden ✓" if s["phone"] else "Handy: nicht verbunden", OK if s["phone"] else MUTED)
            url_lbl.configure(text=s["tunnel"] or "noch keine")
            ttl_lbl.configure(text=f"Fotos werden nach {round(s['ttl'] / 60)} Minuten automatisch gelöscht.")
            choices = camera_choices(s)
            camera_lookup.clear()
            camera_lookup.update({display: key for key, display in choices})
            camera_combo.configure(values=[display for _, display in choices])
            selected_camera = s.get("camera_selection", "auto")
            camera_var.set(next((display for key, display in choices if key == selected_camera),
                                choices[0][1]))
            camera_hint.configure(
                text=("Laptop-/USB-Kameras erscheinen hier. Für das WLAN-Handy den QR-Code scannen."
                      if s.get("camera_devices") else
                      "Erlaube den Kamerazugriff auf der Laptop-Seite, um angeschlossene Kameras zu finden.")
            )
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
                vals = (taken.strftime("%H:%M:%S"), fmt_left(p["left"]), fmt_size(p["size"]))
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
        if messagebox.askyesno("Beenden", "Server beenden?\nDann sind Laptop-Seite und Foto-Abholung nicht mehr erreichbar.", parent=root):
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    refresh()
    if auto_close_ms:
        root.after(auto_close_ms, root.destroy)
    root.mainloop()
