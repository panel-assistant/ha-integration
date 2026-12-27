// Writes that touch the page only when the value differs. The sidebar refreshes every few seconds with
// what is usually unchanged data; rewriting equal text, attributes or rows would repaint the tab, close an
// open menu, move focus and reset scroll each time.

export function setText(element, text) {
  const value = String(text ?? '');
  if (element.textContent !== value) element.textContent = value;
}

// null, undefined or false removes the attribute.
export function setAttr(element, name, value) {
  if (value === null || value === undefined || value === false) {
    if (element.getAttribute(name) !== null) element.removeAttribute(name);
  } else if (element.getAttribute(name) !== String(value)) element.setAttribute(name, String(value));
}

export function setHidden(element, hidden) {
  if (element.hidden !== Boolean(hidden)) element.hidden = Boolean(hidden);
}

export function setDisabled(element, disabled) {
  if (element.disabled !== Boolean(disabled)) element.disabled = Boolean(disabled);
}

// Makes these the list's children, in this order. Only those that went, came or moved are written: taking a kept
// one out, even to put it straight back, would drop its focus and close its open menu.
export function place(list, elements) {
  const shown = new Set(elements);
  for (const element of Array.from(list.children)) if (!shown.has(element)) list.removeChild(element);
  elements.forEach((element, index) => { if (list.children[index] !== element) list.insertBefore(element, list.children[index] ?? null); });
}

// Keyed rows: a row whose key and signature are unchanged is kept as it is; a new or changed one is built.
// Each row carries its current item as row.item, so a kept row's handlers act on the data now shown.
export function keyedRows(list, items, key, signature, build) {
  const held = new Map();
  for (const row of list.children) if (row.rowKey !== undefined) held.set(row.rowKey, row);
  const rows = items.map(item => {
    const rowKey = key(item);
    const rowSignature = signature(item);
    let row = held.get(rowKey);
    held.delete(rowKey);
    if (!row || row.rowSignature !== rowSignature) {
      row = build(item, () => row.item);
      row.rowKey = rowKey;
      row.rowSignature = rowSignature;
    }
    row.item = item;
    return row;
  });
  place(list, rows);
  return rows;
}
