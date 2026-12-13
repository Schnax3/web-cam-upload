// Gemeinsame Funktionen für die Laptop-Seite (laptop.html)
(function () {
  const CFG = window.CONFIG;
  // Der aktive Stream wird hier gespeichert, damit ein Kamerawechsel das vorige Gerät beendet.
  let currentStream = null;

  // Adresse des Foto-Servers (leer = gleicher Server wie die Seite)
  function server() {
    return CFG.LOCAL_SERVER || location.origin;
  }

  async function startCamera(video, facing, deviceId) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error("Kamera nicht verfügbar. Die Seite bitte über http://localhost:8765/ öffnen.");
    }
    stopCamera();
    const constraints = {
      video: {
        ...(deviceId ? { deviceId: { exact: deviceId } } : { facingMode: { ideal: facing } }),
        width: { ideal: 3840 },
        height: { ideal: 2160 },
      },
      audio: false,
    };
    currentStream = await navigator.mediaDevices.getUserMedia(constraints);
    try {
      video.srcObject = currentStream;
      await video.play();
    } catch (error) {
      stopCamera();
      video.srcObject = null;
      throw error;
    }
  }

  function cameraDevices() {
    // Browser zeigen Gerätenamen eventuell erst nach erteilter Kamerafreigabe an.
    return navigator.mediaDevices.enumerateDevices()
      .then((devices) => devices.filter((device) => device.kind === "videoinput"));
  }

  // Nur Video-IDs und Namen melden; der Server nutzt sie für die Kameraauswahl im Admin-Fenster.
  async function reportCameraDevices(devices) {
    const r = await fetch(server() + "/camera-devices", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ devices: devices.map(({ deviceId, label }) => ({ deviceId, label })) }),
    });
    if (!r.ok) throw new Error("Kameraliste konnte nicht an den Server gesendet werden (" + r.status + ").");
  }

  async function resetCameraSelection() {
    const r = await fetch(server() + "/camera-selection", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ selection: "auto" }),
    });
    if (!r.ok) throw new Error("Kameraauswahl konnte nicht zurückgesetzt werden (" + r.status + ").");
  }

  function currentCameraId() {
    const track = currentStream && currentStream.getVideoTracks()[0];
    return track ? track.getSettings().deviceId || "" : "";
  }

  function stopCamera() {
    if (currentStream) currentStream.getTracks().forEach((t) => t.stop());
    currentStream = null;
  }

  // Standbild aus dem Video holen (nicht gespiegelt), auf MAX_SIZE verkleinert
  function snapshot(video) {
    const w = video.videoWidth, h = video.videoHeight;
    if (!w || !h) throw new Error("Kamerabild noch nicht bereit.");
    const scale = Math.min(1, CFG.MAX_SIZE / Math.max(w, h));
    const c = document.createElement("canvas");
    c.width = Math.round(w * scale);
    c.height = Math.round(h * scale);
    c.getContext("2d").drawImage(video, 0, 0, c.width, c.height);
    return new Promise((resolve, reject) =>
      c.toBlob((b) => (b ? resolve(b) : reject(new Error("Foto konnte nicht erstellt werden."))), "image/jpeg", 0.94)
    );
  }

  // Serie aus mehreren Standbildern (CONFIG.BURST, Standard 3) kurz hintereinander
  async function snapshotBurst(video) {
    const n = Math.max(1, Math.min(6, Number(CFG.BURST) || 1));
    const blobs = [];
    for (let i = 0; i < n; i++) {
      if (i) await new Promise((r) => setTimeout(r, Number(CFG.BURST_GAP_MS) || 150));
      blobs.push(await snapshot(video));
    }
    return blobs;
  }

  // Körper für eine Serie: je [4 Byte Länge, Big Endian][JPEG]
  function packBurst(blobs) {
    const parts = [];
    blobs.forEach((b) => {
      const len = new DataView(new ArrayBuffer(4));
      len.setUint32(0, b.size);
      parts.push(len.buffer, b);
    });
    return new Blob(parts, { type: "application/octet-stream" });
  }

  // Countdown anzeigen (Element bekommt Zahlen), danach resolve
  async function countdown(el, seconds) {
    for (let i = seconds; i > 0; i--) {
      el.textContent = i;
      el.classList.remove("pop");
      void el.offsetWidth; // Animation neu starten
      el.classList.add("pop");
      await new Promise((r) => setTimeout(r, 1000));
    }
    el.textContent = "";
  }

  // Blitz-Effekt
  function flash(el) {
    el.classList.remove("go");
    void el.offsetWidth;
    el.classList.add("go");
  }

  // ---------- Foto-Server ----------
  // Kleine JSON-Statusantworten ohne Cache lesen, damit keine veralteten Werte verwendet werden.
  async function getJson(path) {
    const r = await fetch(server() + path, { cache: "no-store" });
    if (!r.ok) throw new Error("Server antwortet nicht richtig (" + r.status + ").");
    return r.json();
  }
  const serverInfo = () => getJson("/info");   // { public_url, ttl, lan_url, tls }
  const serverStatus = () => getJson("/status"); // { phone, seq, token, latest, tunnel }
  const laptopCommands = () => getJson("/laptop-commands"); // { commands }

  // Befehl an das Handy ("shoot" = auslösen)
  async function sendCmd(cmd) {
    const r = await fetch(server() + "/cmd", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cmd: cmd }),
    });
    if (r.status === 409) throw new Error("Kein Handy verbunden.");
    if (!r.ok) throw new Error("Befehl fehlgeschlagen (" + r.status + ").");
  }

  // Foto der Laptop-Kamera auf dem Server speichern. Gibt den Token zurück.
  async function saveBlob(blob) {
    let res;
    try {
      res = await fetch(server() + "/upload", {
        method: "POST",
        headers: { "Content-Type": "image/jpeg" },
        body: blob,
      });
    } catch (e) {
      throw new Error("Foto konnte nicht gespeichert werden. Läuft foto_server.py?");
    }
    const json = await res.json().catch(() => ({}));
    if (!res.ok || !json.token) throw new Error("Speichern fehlgeschlagen: " + (json.error || res.status));
    return json.token;
  }

  // Serie (oder einzelnes Foto) der Laptop-Kamera speichern. Der Server wählt das beste Bild.
  // Gibt {token} oder {retake: true} zurück (Augen geschlossen: einmal neu aufnehmen).
  async function saveBlobs(blobs, canRetake) {
    let res;
    try {
      res = await fetch(server() + "/upload", {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream", "X-Burst": "1", "X-Can-Retake": canRetake ? "1" : "0" },
        body: packBurst(blobs),
      });
    } catch (e) {
      throw new Error("Foto konnte nicht gespeichert werden. Läuft foto_server.py?");
    }
    const json = await res.json().catch(() => ({}));
    if (!res.ok || !(json.token || json.retake)) throw new Error("Speichern fehlgeschlagen: " + (json.error || res.status));
    return json;
  }

  // Aufnehmen und speichern, bei geschlossenen Augen einmal automatisch wiederholen. Gibt den Token zurück.
  async function takeAndSave(video, onRetake) {
    for (let attempt = 0; ; attempt++) {
      const result = await saveBlobs(await snapshotBurst(video), attempt === 0);
      if (result.token) return result.token;
      if (onRetake) onRetake();
    }
  }

  // Link im QR-Code: GitHub-Pages-Seite, Abhol-Adresse und Token stehen hinter dem #
  // (der Teil nach # wird nie an einen Server geschickt)
  function viewerLink(publicUrl, token) {
    return CFG.PAGES_URL + "foto.html#s=" + encodeURIComponent(publicUrl) + "&t=" + encodeURIComponent(token);
  }

  // QR-Code als SVG in ein Element zeichnen
  function renderQR(el, text) {
    const qr = qrcode(0, "M");
    qr.addData(text);
    qr.make();
    const n = qr.getModuleCount();
    const m = 2; // Ruhigen Rand lassen, damit Scanner die QR-Code-Kanten erkennen.
    let d = "";
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        if (qr.isDark(r, c)) d += "M" + (c + m) + " " + (r + m) + "h1v1h-1z";
      }
    }
    const s = n + 2 * m;
    el.innerHTML =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + s + " " + s +
      '" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/><path d="' +
      d + '" fill="#000"/></svg>';
  }

  window.WCU = {
    server, startCamera, stopCamera, cameraDevices, reportCameraDevices, resetCameraSelection,
    currentCameraId, snapshot, snapshotBurst, takeAndSave, saveBlobs, countdown, flash,
    serverInfo, serverStatus, laptopCommands, sendCmd, saveBlob, viewerLink, renderQR,
  };
})();
