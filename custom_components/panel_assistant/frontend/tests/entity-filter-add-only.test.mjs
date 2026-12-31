import test from 'node:test';
import assert from 'node:assert/strict';
import { tick, mount as mountSidebar } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, document, fail, server } from './fixtures/entity-filter-document.mjs';

const settle = async () => { for (let n = 0; n < 7; n++) await tick(); };
const mounted = [];
test.afterEach(() => { for (const panel of mounted.splice(0)) { panel.isConnected = false; panel.disconnectedCallback(); } });

function host(values) {
  const current = server({ documents: [document(values)] });
  current.hass.handlers[DOCUMENT + 'set_add_only'] = ({ add_only }) => {
    const doc = current.get('lovelace');
    const changed = doc.add_only !== add_only;
    doc.add_only = add_only; doc.edit_revision += Number(changed);
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision,
      revision: doc.revision, add_only, changed, stored: true, serving: false };
  };
  return current;
}
async function mount(current) {
  const view = await mountSidebar(current.hass, false, '/all/entities'); mounted.push(view.panel); await settle();
  return view;
}
const sent = current => current.hass.ws.filter(message => message.type === DOCUMENT + 'set_add_only');
const flip = (box, on) => { box.checked = on; box.fire('change', { target: box }); };

test('the switch shows the stored choice and saves the other one', async () => {
  const current = host({ add_only: false }), { $ } = await mount(current);
  const box = $('#ef-add-only');
  assert.equal($('#ef-add-only-row').hidden, false);
  assert.equal(box.checked, false);
  flip(box, true); await settle();
  assert.deepEqual(sent(current), [{ type: DOCUMENT + 'set_add_only', dashboard: 'lovelace',
    incarnation: 'incarnation-lovelace', edit_revision: 4, add_only: true }]);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.equal(box.checked, true);
  flip(box, false); await settle();
  assert.equal(current.get('lovelace').add_only, false);
  assert.equal(box.checked, false);
});

test('a refused change says so, and Reload shows what is stored', async () => {
  const current = host({ add_only: false }), { $ } = await mount(current);
  current.hass.handlers[DOCUMENT + 'set_add_only'] = () => fail('storage_error');
  flip($('#ef-add-only'), true); await settle();
  assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
  $('#ef-reload').fire('click', { button: 0, preventDefault() {} }); await settle();
  assert.equal($('#ef-add-only').checked, false);
});

test('a server without the choice shows no switch', async () => {
  const { $ } = await mount(host());
  assert.equal($('#ef-add-only-row').hidden, true);
});
