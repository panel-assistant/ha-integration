// What the Broadcast card takes from the look every Panel Assistant page shares: the mark and the pill.
// The card's build runs this file and keeps only its two results, so a dashboard loads those and not the whole sheet.
import { ICON_SVG, COMPONENTS_CSS } from './tokens.mjs';

// Whole top-level rules of a stylesheet, picked by their exact selectors. A selector the sheet no longer has
// is an error: the card would otherwise quietly lose a shape.
export function sharedRules(css, selectors) {
  const rules = new Map();
  const plain = css.replace(/\/\*[^]*?\*\//g, '');
  for (let at = 0, depth = 0, start = 0, open = 0; at < plain.length; at++) {
    if (plain[at] === '{' && depth++ === 0) open = at;
    else if (plain[at] === '}' && --depth === 0) {
      rules.set(plain.slice(start, open).trim(), plain.slice(open, at + 1));
      start = at + 1;
    }
  }
  return selectors.map(selector => {
    if (!rules.has(selector)) throw Error(`the shared look has no rule for ${selector}`);
    return selector + rules.get(selector);
  }).join('');
}

export const MARK_SVG = ICON_SVG.trim();
export const PILL_CSS = sharedRules(COMPONENTS_CSS, ['.pill,.notice-pill', '.pill.dot::before,.notice-pill::before']);
