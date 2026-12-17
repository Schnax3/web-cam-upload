// Exposes the shared CSS palette to page scripts that draw images and confetti.
(function () {
  "use strict";

  const root = document.documentElement;
  const styles = getComputedStyle(root);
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
  const theme = {};
  for (const [key, cssName] of Object.entries(cssNames)) {
    const color = styles.getPropertyValue(cssName).trim();
    if (!color) {
      console.error("Farbwert fehlt in theme.css: " + cssName);
      window.APP_THEME = null;
      window.APP_THEME_READY = Promise.resolve(null);
      return;
    }
    theme[key] = color;
  }
  theme.confetti = Array.from({ length: 5 }, (_, index) =>
    styles.getPropertyValue("--confetti-" + (index + 1)).trim());
  if (theme.confetti.some((color) => !color)) {
    console.error("Konfetti-Farbwerte fehlen in theme.css.");
    window.APP_THEME = null;
    window.APP_THEME_READY = Promise.resolve(null);
    return;
  }
  window.APP_THEME = theme;
  window.APP_THEME_READY = Promise.resolve(theme);
})();
