// Element builders the All panels pages share, and the help popover their info buttons open. Text is only ever
// assigned as text, never markup.
import { setAttr } from './dom-update.mjs';

export function element(tag, attributes = {}, text = null) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== null) node.textContent = text;
  return node;
}

// The Entity filter page's builder: most of its nodes are a text and a class.
export function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.setAttribute('class', className);
  return element;
}

// A line of facts: each "·"-separated fact stays whole and carries its separator in front, so a wrapped
// line neither starts nor ends with a separator (the shared .fact-line rules clip a line's first one).
export function factLine(text) {
  const line = node('small', undefined, 'fact-line');
  const run = node('span', undefined, 'fact-run');
  for (const part of String(text ?? '').split(' · ')) {
    const fact = node('span', undefined, 'fact');
    fact.append(node('span', '·', 'fact-sep'), node('span', part));
    run.append(fact);
  }
  line.append(run);
  return line;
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
// panel; on a phone the shared rule docks it at the bottom instead. Its Close button takes the focus, so Escape
// closes it; keep-focus.mjs then returns the focus to the button that opened it.
export function showHelp(help, button, open) {
  setAttr(help, 'class', open ? 'cfg-help open' : 'cfg-help');
  button?.setAttribute('aria-expanded', String(open));
  if (open) help.querySelector?.('.cfg-help-close')?.focus();
  if (!open || !button || (globalThis.innerWidth ?? 0) <= 600 || typeof button.getBoundingClientRect !== 'function') return;
  const at = button.getBoundingClientRect();
  help.style.left = `${Math.max(16, Math.min(at.left, (globalThis.innerWidth ?? 0) - help.offsetWidth - 16))}px`;
  help.style.top = `${at.bottom + 6}px`;
}
