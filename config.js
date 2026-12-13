// ============================================================
//  EINSTELLUNGEN – hier einmal anpassen
// ============================================================
window.CONFIG = {
  // Adresse der GitHub-Pages-Seite (mit / am Ende). Dorthin führt der QR-Code zum Abholen.
  PAGES_URL: "https://schnax3.github.io/web-cam-upload/",

  // Adresse des Foto-Servers. Leer lassen = derselbe Server, von dem die Seite kommt
  // (Normalfall: Laptop-Seite läuft auf http://localhost:8765/).
  LOCAL_SERVER: "",

  // Maximale gespeicherte Bildkante in Pixeln; dies begrenzt das Foto, nicht die Kameraauflösung.
  MAX_SIZE: 3840,

  // Countdown vor dem Foto in Sekunden (0 = sofort auslösen)
  COUNTDOWN: 3,

  // Wie das Livebild in den Vorschaubereich des Laptops eingepasst wird:
  // "cover"   = füllt den Vorschaubereich, Ränder werden abgeschnitten
  // "contain" = zeigt das ganze Bild unverzerrt, freie Flächen werden schwarz aufgefüllt
  VIEW_FIT: "contain",

  // Serienbild: so viele Bilder werden bei jedem Auslösen kurz hintereinander aufgenommen, der Server wählt das
  // schärfste (und eines mit offenen Augen). 1 = aus. Mehr Bilder = etwas längere Aufnahme.
  BURST: 3,
  BURST_GAP_MS: 150,     // Pause zwischen den Bildern einer Serie

  // Rand um das Foto (wie bei Sofortbildern), Besucher können ihn auf der Foto-Seite ein- und ausschalten.
  // Text und Datum sind fest eingebaut. FRAME_TEXT leer lassen = keine Textzeile.
  FRAME_TEXT: "Aktionsstand",
  FRAME_DATE: true,       // Datum unter dem Text (Datum des Besuchs auf der Foto-Seite)
  FRAME_DEFAULT: false,   // true = Rand ist beim Öffnen schon eingeschaltet
  FRAME_PLAIN: false,     // true = auch ohne Text und Datum ein einfacher weißer Rand

  // Titel (Browser-Tab)
  TITLE: "Foto-Aktion"
};
