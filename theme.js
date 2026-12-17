// Loads the shared palette and exposes it as CSS variables to every browser page.
(function () {
  "use strict";

  const root = document.documentElement;
  const source = document.currentScript && document.currentScript.src;
  const themeUrl = new URL("theme.json", source || location.href);
  const cssNames = {
    background: "--background",
    background_end: "--background-end",
    panel: "--panel",
    card: "--card",
    surface: "--surface",
    surface_dark: "--surface-dark",
    border: "--border",
    text: "--text",
    muted: "--muted",
    accent: "--accent",
    accent_end: "--accent-end",
    accent_text: "--accent-text",
    accent_soft: "--accent-soft",
    secondary: "--secondary",
    success: "--ok",
    success_soft: "--success-soft",
    error: "--err",
    error_soft: "--error-soft",
    warning: "--warning",
    warning_soft: "--warning-soft",
    warning_panel: "--warning-panel",
    warning_text: "--warning-text",
    danger: "--danger",
    log_text: "--log-text",
    placeholder: "--placeholder",
    closed_overlay: "--closed-overlay",
    photo_border: "--photo-border",
    shimmer: "--shimmer",
    accent_shadow: "--accent-shadow",
    shadow_strong: "--shadow-strong",
    white: "--white",
    black: "--black",
    overlay_soft: "--overlay-soft",
    overlay_medium: "--overlay-medium",
    overlay_strong: "--overlay-strong",
    frame_line: "--frame-line",
    frame_label: "--frame-label",
    photo_paper: "--photo-paper",
    photo_text: "--photo-text",
    photo_tag: "--photo-tag",
    photo_date: "--photo-date",
  };
  const validColor = /^(#[0-9a-f]{3,8}|rgba?\([\d.,%\s]+\))$/i;

  window.APP_THEME_READY = fetch(themeUrl, { cache: "no-store" })
    .then((response) => {
      if (!response.ok) throw new Error("theme.json konnte nicht geladen werden (" + response.status + ").");
      return response.json();
    })
    .then((theme) => {
      for (const [key, cssName] of Object.entries(cssNames)) {
        const color = theme[key];
        if (typeof color !== "string" || !validColor.test(color)) {
          throw new Error("Ungültiger Farbwert in theme.json: " + key);
        }
        root.style.setProperty(cssName, color);
      }
      if (!Array.isArray(theme.confetti) || theme.confetti.length === 0
          || theme.confetti.some((color) => typeof color !== "string" || !/^#[0-9a-f]{3,8}$/i.test(color))) {
        throw new Error("Ungültige Konfetti-Farben in theme.json.");
      }
      window.APP_THEME = theme;
      return theme;
    })
    .catch((error) => {
      console.error("Farbpalette konnte nicht geladen werden; Standardfarben werden verwendet.", error);
      return null;
    });
})();
