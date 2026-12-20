// The app's pages are documents of their own: their rem base is the browser's 16px and their text starts
// from the browser's defaults. Panel Assistant's own pages draw the same shared components inside a shadow
// root in Home Assistant's document, where rem resolves against Home Assistant's root (14px) and the host
// inherits Home Assistant's font size and smoothing. Measured in the real frontend: the tab bar's .95rem was
// 13.3px against the panel page's 15.2px. These two helpers give a shadow root the app document's base.

// The app document's rem base (no rule in info.css sets the root size, so it is the browser default).
export const APP_REM_PX = 16;

// Rewrites every rem length as pixels at the app's base, so the shared rules size the same in any document.
export function appRem(css) {
  return css.replace(/(^|[^\w.#])(\d*\.?\d+)rem\b/g, (_, prefix, n) => `${prefix}${+(Number(n) * APP_REM_PX).toFixed(4)}px`);
}

// What the app's <body> gives its content and a shadow root otherwise takes from Home Assistant: the
// inherited text properties, set to the app document's values on the container of a Panel Assistant page.
export const APP_TEXT_BASE = `font-size:${APP_REM_PX}px;font-weight:400;font-style:normal;line-height:normal;letter-spacing:normal;word-spacing:normal;`
  + 'text-transform:none;text-align:start;-webkit-font-smoothing:auto;-moz-osx-font-smoothing:auto;text-rendering:auto;'
  + '-webkit-text-size-adjust:auto;text-size-adjust:auto;font-kerning:auto;font-feature-settings:normal;font-variation-settings:normal';
