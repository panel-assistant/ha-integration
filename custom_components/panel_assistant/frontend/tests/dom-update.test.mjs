import test from 'node:test';
import assert from 'node:assert/strict';
import './fixtures/sidebar-harness.mjs';
import { keyedRows } from '../src/dom-update.mjs';

test('a refresh that changes, adds or drops a row leaves the unchanged rows in the page', () => {
  const list = document.createElement('div');
  const draw = items => keyedRows(list, items, item => item.id, item => item.text, item => {
    const row = document.createElement('div'); row.textContent = item.text; return row;
  });
  const shown = () => list.children.map(row => row.textContent);
  const [, kept] = draw([{ id: 'a', text: 'a1' }, { id: 'b', text: 'b1' }, { id: 'c', text: 'c1' }]);
  const { removeChild, insertBefore } = list;
  // Taking a focused row out of the page drops its focus, even when it goes straight back.
  list.removeChild = row => { assert.notEqual(row, kept, 'removed'); return removeChild.call(list, row); };
  list.insertBefore = (row, before) => { assert.notEqual(row, kept, 'moved'); return insertBefore.call(list, row, before); };
  list.replaceChildren = () => assert.fail('every row taken out');
  draw([{ id: 'a', text: 'a2' }, { id: 'b', text: 'b1' }, { id: 'c', text: 'c1' }]);
  assert.deepEqual(shown(), ['a2', 'b1', 'c1']);
  draw([{ id: 'n', text: 'n1' }, { id: 'b', text: 'b1' }, { id: 'd', text: 'd1' }]);
  assert.deepEqual(shown(), ['n1', 'b1', 'd1']);
  draw([{ id: 'b', text: 'b1' }]);
  assert.deepEqual(shown(), ['b1']);
});
