// Element builders the All panels cards share, and the help popover their info buttons open. Text is only ever
// assigned as text, never markup.
import { setAttr } from './dom-update.mjs';

export function element(tag, attributes = {}, text = null) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== null) node.textContent = text;
  return node;
}

export function option(value, text) {
  const element = document.createElement('option');
  element.value = value;
  element.textContent = text;
  return element;
}

export function fill(select, options) {
  const value = select.value;
  select.replaceChildren();
  for (const [optionValue, text] of options) select.append(option(optionValue, text));
  select.value = value;
}

// A card's help opens in the shared help popover beside its button, as a Settings row's help does on the
// panel; on a phone the shared rule docks it at the bottom instead.
export function showHelp(help, button, open) {
  setAttr(help, 'class', open ? 'cfg-help open' : 'cfg-help');
  button?.setAttribute('aria-expanded', String(open));
  if (!open || !button || (globalThis.innerWidth ?? 0) <= 600 || typeof button.getBoundingClientRect !== 'function') return;
  const at = button.getBoundingClientRect();
  help.style.left = `${Math.max(16, Math.min(at.left, (globalThis.innerWidth ?? 0) - help.offsetWidth - 16))}px`;
  help.style.top = `${at.bottom + 6}px`;
}
