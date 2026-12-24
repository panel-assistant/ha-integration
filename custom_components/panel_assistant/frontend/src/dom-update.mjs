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

// Keyed rows: a row whose key and signature are unchanged is kept as it is; a new or changed one is built.
// Each row carries its current item as row.item, so a kept row's handlers act on the data now shown.
// Only rows that went, came or moved are written: taking a kept row out, even to put it straight back, would
// drop its focus and close its open menu.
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
  const shown = new Set(rows);
  for (const row of Array.from(list.children)) if (!shown.has(row)) list.removeChild(row);
  rows.forEach((row, index) => { if (list.children[index] !== row) list.insertBefore(row, list.children[index] ?? null); });
  return rows;
}
