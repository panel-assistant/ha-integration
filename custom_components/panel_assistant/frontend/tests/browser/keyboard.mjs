// A keyboard user keeps their place in the sidebar: every control is reached with Tab and pressed with Enter, Space or an
// arrow key, and pressed again after the page has redrawn, in Chromium and WebKit. Run after `npm run build`:
//   node tests/browser/keyboard.mjs [part of a name]     (CHROME may name the Chromium binary, BUNDLE another ha-panel.js)
// The callbacks below run in the page, where these are set.
/* global answer:writable, calls:writable, hass, later, push, root */
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { readFile } from 'node:fs/promises';
import { build } from 'esbuild';
import { chromium, webkit } from 'playwright-core';
import { BRAND_HTML, WIZARD_CSS, journeyHtml } from '../../src/wizard-look.mjs';
import { server } from './sidebar-fixture.mjs';

const CODEMIRROR = process.env.CODEMIRROR || fileURLToPath(new URL('../../../static/profile-editor/codemirror.js', import.meta.url));
const chrome = [process.env.CHROME, '/usr/bin/google-chrome', '/usr/bin/chromium'].find(file => file && existsSync(file));
const ALL_ENGINES = [
  { name: 'chromium', type: chromium, launch: { executablePath: chrome, args: ['--no-sandbox'] }, tab: 'Tab' },
  // Safari's Tab skips buttons and links unless Option is held; both walk the same order.
  { name: 'webkit', type: webkit, launch: {}, tab: 'Alt+Tab' },
];
// A runner without WebKit (GitHub's) checks Chromium alone.
const ENGINES = ALL_ENGINES.filter(({ type, name }) => name === 'chromium' || existsSync(type.executablePath()));

// Before the fixture's own script: records what is asked of Home Assistant, lets a check answer it (answer(message)
// returns undefined for the fixture's own answer) and send events (push(type, event)), and counts what is unanswered (asking).
function hooks() {
  let hass;
  const listeners = {};
  window.calls = [];
  window.answer = () => undefined;
  window.push = (type, event) => { for (const listener of listeners[type] ?? []) listener(event); };
  window.root = () => document.querySelector('panel-assistant-sidebar').shadowRoot;
  window.asking = 0;
  const counted = promise => { window.asking++; return promise.finally(() => { window.asking--; }); };
  window.later = (value, ms = 120) => counted(new Promise((resolve, reject) => { setTimeout(() => (value instanceof Error ? reject(value) : resolve(value)), ms); }));
  Object.defineProperty(window, 'hass', { get: () => hass, set(value) {
    const ask = value.callWS, subscribe = value.connection.subscribeMessage;
    hass = value;
    value.callWS = message => { window.calls.push(message); const own = window.answer(message); return counted(Promise.resolve(own === undefined ? ask(message) : own)); };
    value.connection.subscribeMessage = (listener, message) => { (listeners[message.type] ??= []).push(listener); return subscribe(listener, message); };
  } });
}

const card = (id, title, more = {}) => ({ entry_id: id, title, state: 'online', status: 'connected', preview: true, preview_control: true,
  controls: ['screen', 'dashboard', 'identify', 'reboot', 'back'], screen: { on: true, brightness: 128 }, ...more });
const CARDS = [card('one', 'Panel by the window'), card('two', 'Second panel')];
const sent = (page, type, filter = {}) => page.evaluate(([kind, only]) => calls.filter(call => call.type === kind
  && Object.entries(only).every(([key, value]) => call[key] === value)), [type, filter]);
const overview = async (page, cards = CARDS) => {
  await page.evaluate(() => { answer = message => (message.type === 'panel_assistant/overview/command' ? later({}) : undefined); });
  await page.evaluate(panels => push('panel_assistant/overview', { panels }), cards);
};

// The panel answers a screenshot with a plain picture, 400 by 300.
const screenshot = page => page.evaluate(() => {
  const canvas = Object.assign(document.createElement('canvas'), { width: 400, height: 300 });
  canvas.getContext('2d').fillRect(0, 0, 400, 300);
  const data = canvas.toDataURL('image/png').split(',')[1];
  answer = message => (message.type === 'panel_assistant/overview/screen' ? later({ type: 'image/png', data }) : undefined);
});
const pictured = page => page.waitForFunction(() => root().querySelector('#ov-shot-img').naturalWidth === 400);

// The USB installer's own page and script, with Home Assistant's handoff already done and a panel that never answers.
async function installerPage() {
  const source = path => fileURLToPath(new URL(`../../${path}`, import.meta.url));
  const stubs = {
    'release-handoff.mjs': 'export * from "REAL"; export const handoffOptions = () => ({}); export const requestPanelAssistantKey = async () => null;'
      + 'export const receiveReleaseHandoff = () => ({ completion: Promise.resolve({ release: { descriptor: {} }, authenticate() {} }), cancel() {} });',
    'adb-daemon-webusb': 'export class AdbDaemonWebUsbDevice { static DeviceBusyError = class extends Error {}; } export class AdbDaemonWebUsbDeviceManager { async requestDevice() {'
      + 'return { raw: { close() {} }, serial: "1", connect: () => new Promise((_, reject) => { setTimeout(() => reject(Error("no answer")), 300); }) }; } }',
  };
  const { outputFiles } = await build({
    entryPoints: [source('src/install-main.mjs')], bundle: true, write: false, format: 'esm', target: 'es2022', logLevel: 'error',
    plugins: [{ name: 'stubs', setup(plugin) {
      plugin.onResolve({ filter: /(release-handoff\.mjs|adb-daemon-webusb)$/ }, ({ path, importer }) => (importer.endsWith('install-main.mjs')
        ? { path: Object.keys(stubs).find(name => path.endsWith(name)), namespace: 'stub' } : null));
      plugin.onLoad({ filter: /.*/, namespace: 'stub' }, ({ path }) => ({ contents: stubs[path].replace('REAL', source('src/release-handoff.mjs')), resolveDir: source('src') }));
    } }],
  });
  return (await readFile(source('index.html'), 'utf8'))
    .replace('<!-- wizard-look -->', () => `<style>${WIZARD_CSS}</style>`).replace('<!-- brand -->', () => BRAND_HTML).replace('<!-- journey -->', () => journeyHtml(1))
    .replace('<script type="module" src="/src/install-main.mjs"></script>', () => `<script type="module">${outputFiles[0].text.replaceAll('</script', '<\\/script')}</script>`);
}

// [name, tab of the page, check, viewport width]
const CHECKS = [
  ['the brightness slider takes one arrow press after another and sends where it stopped', 'overview', async ({ page, tabTo, press, settled }) => {
    await overview(page);
    // The panel answers the first step only once all six are made.
    await page.evaluate(() => { const first = new Promise(resolve => { window.answerFirst = resolve; }); answer = message => (message.type === 'panel_assistant/overview/command' ? first : undefined); });
    await tabTo('[data-entry="two"] input[type=range]');
    for (let i = 0; i < 6; i++) await press('ArrowRight');
    await page.evaluate(() => window.answerFirst({}));
    await settled();
    const commands = await sent(page, 'panel_assistant/overview/command', { entry_id: 'two', channel: 'screen' });
    assert.equal(commands.at(-1).value.brightness, Math.round(56 * 255 / 100), 'six steps up from 50%');
    assert.equal(commands.length, 2, 'steps made while a command was under way are sent as one');
  }],
  ['Identify answers again on the same card, also when a panel was added before it', 'overview', async ({ page, tabTo, press, settled }) => {
    await overview(page);
    await tabTo('[data-entry="two"] [data-control=identify]');
    await press('Enter');
    await page.evaluate(panels => push('panel_assistant/overview', { panels }), [card('new', 'A new panel'), ...CARDS]);
    await settled();
    await press('Enter');
    assert.deepEqual((await sent(page, 'panel_assistant/overview/command')).map(call => [call.entry_id, call.channel]), [['two', 'identify'], ['two', 'identify']]);
  }],
  ['Reboot asks and is answered from the same place, and Cancel hands over to the button it stood for', 'overview', async ({ page, tabTo, press, back }) => {
    await overview(page);
    await tabTo('[data-entry="one"] [data-control=reboot]');
    await press('Enter');
    await press(back);
    await press('Enter');
    await press('Enter');
    await page.waitForFunction(() => root().querySelector('#ov-dialog').open);
    await press('Escape');
    await tabTo('[data-entry="one"] [data-control=reboot]');
    await press('Enter');
    await press('Enter');
    assert.deepEqual((await sent(page, 'panel_assistant/overview/command')).map(call => call.channel), ['reboot']);
  }],
  ['a held Enter on Reboot asks and does not answer', 'overview', async ({ page, tabTo, press, settled }) => {
    await overview(page);
    await tabTo('[data-entry="one"] [data-control=reboot]');
    for (let i = 0; i < 4; i++) { await page.keyboard.down('Enter'); await page.waitForTimeout(150); }
    await page.keyboard.up('Enter');
    await settled();
    assert.equal((await sent(page, 'panel_assistant/overview/command')).length, 0);
    await press('Enter');
    assert.deepEqual((await sent(page, 'panel_assistant/overview/command')).map(call => call.channel), ['reboot']);
  }],
  ['a failed refresh stays said when the keyboard reaches the old screenshot', 'overview', async ({ page, tabTo, press, settled }) => {
    await overview(page);
    const said = () => page.evaluate(() => root().querySelector('#ov-shot-status').textContent);
    await screenshot(page);
    await tabTo('[data-entry="one"] [data-control=view]');
    await press('Enter');
    await pictured(page);
    await settled();
    const hint = await said();
    await page.evaluate(() => { answer = message => (message.type === 'panel_assistant/overview/screen' ? later(Error('no answer')) : undefined); });
    await tabTo('#ov-refresh');
    await press('Enter');
    await settled();
    const failure = await said();
    assert.notEqual(failure, hint);
    await tabTo('#ov-shot');
    assert.equal(await said(), failure);
    assert.doesNotMatch(failure, /arrow keys|^Click/);
    await pictured(page);
  }],
  ['Tab and Shift+Tab stay in the screenshot dialog while a refresh is under way', 'overview', async ({ page, tabTo, press, tab, back, settled }) => {
    await overview(page);
    await screenshot(page);
    await tabTo('[data-entry="one"] [data-control=view]');
    await press('Enter');
    await pictured(page);
    await settled();
    await page.evaluate(() => { answer = message => (message.type === 'panel_assistant/overview/screen' ? new Promise(resolve => { window.answerShot = resolve; }) : undefined); });
    // Refresh is the dialog's first control: back goes round to its last, and on goes to Close.
    for (const [key, to] of [[back, 'ov-screen'], [tab, 'ov-close']]) {
      await tabTo('#ov-refresh');
      await press('Enter');
      assert.equal(await page.evaluate(() => root().querySelector('#ov-refresh').disabled), true, 'the refresh is under way');
      await press(key);
      assert.equal(await page.evaluate(() => root().activeElement?.id), to, key);
      await page.evaluate(() => window.answerShot(Promise.reject(Error('no answer'))));
      await settled();
    }
  }],
  ['the screenshot is tapped where the arrow keys put the cross', 'overview', async ({ page, tabTo, press, settled }) => {
    await overview(page);
    await screenshot(page);
    await tabTo('[data-entry="one"] [data-control=view]');
    await press('Enter');
    await pictured(page);
    await tabTo('#ov-shot');
    await page.getByText('Move the cross with the arrow keys').waitFor();
    assert.equal(await page.locator('#ov-cross').isVisible(), true);
    for (const key of ['ArrowRight', 'ArrowRight', 'ArrowUp', 'Shift+ArrowUp']) await press(key);
    await press('Enter');
    await settled();
    await press('Enter');
    const taps = (await sent(page, 'panel_assistant/overview/screen')).filter(call => call.tap).map(call => call.tap);
    assert.equal(taps.length, 2);
    for (const tap of taps) { assert.ok(Math.abs(tap.x - 240) <= 1, `x ${tap.x}`); assert.ok(Math.abs(tap.y - 132) <= 1, `y ${tap.y}`); }
    await settled();
    await press('Escape');
    await press('Enter');
    await page.waitForFunction(() => root().querySelector('#ov-dialog').open);
  }],
  ...[['log', '#log-help-button', '#log-help'], ['gesture', '#gesture-info-two_left', '#gesture-help']].map(([name, button, help]) =>
    [`the ${name} help opens, closes with Escape or its Close button, and hands back`, 'settings', async ({ page, tabTo, press }) => {
      const shown = () => page.locator(`${help}.open`).count();
      await tabTo(button);
      for (const close of ['Escape', 'Enter']) {
        await press('Enter');
        assert.equal(await shown(), 1);
        await press(close);
        assert.equal(await shown(), 0, `${close} closes it`);
      }
      await press('Enter');
      assert.equal(await shown(), 1);
    }]),
  ['a wake word is ticked and unticked, and Remove hands over to the row left', 'settings', async ({ page, tabTo, press, settled }) => {
    await page.evaluate(async () => {
      let view = await hass.callWS({ type: 'panel_assistant/voice' });
      answer = message => {
        if (message.type === 'panel_assistant/voice') return view;
        if (!message.type.startsWith('panel_assistant/voice/')) return undefined;
        const word = message.wake_word, words = view.wake_words.filter(id => id !== word);
        if (message.type.endsWith('/remove')) view = { ...view, revision: view.revision + 1, wake_words: words, words: view.words.filter(row => row.id !== word) };
        else view = { ...view, revision: view.revision + 1, wake_words: words.length < view.wake_words.length ? words : [...words, word] };
        return later(view);
      };
    });
    await tabTo('#voice-word-alexa');
    for (let i = 0; i < 2; i++) { await press('Space'); await settled(); }
    const changes = () => page.evaluate(() => calls.filter(call => call.type.startsWith('panel_assistant/voice/')).length);
    assert.equal(await changes(), 2);
    await tabTo('#voice-remove-hey_home_assistant');
    await press('Enter');
    await settled();
    const at = await page.evaluate(() => root().activeElement?.closest('#voice-list')?.id);
    assert.equal(at, 'voice-list', 'still in the list of words');
  }],
  ['Next turns one page of entities after another, and a set of findings opens and closes', 'entities', async ({ page, tabTo, press, back, settled }) => {
    await page.evaluate(() => {
      const many = Array.from({ length: 350 }, (_, i) => ({ entity_id: `light.lamp_${1000 + i}`, static: true, candidate: false, pinned: false, excluded: false, observed: false, manual: null }));
      const ask = hass.callWS;
      hass.callWS = async message => {
        const reply = await ask(message);
        if (message.type !== 'panel_assistant/entity_filter/document/get') return reply;
        await later(null);
        const next = message.offset + message.limit;
        const found = { view: 'Overview', card: 'views[0].cards[1]', findings: [{ reason: 'unknown_card', present: true, accepted: false }] };
        const cards = message.finding_cards?.other === undefined ? null : { items: [found], total: 1, next_offset: null };
        const finding_sets = { learned: 0, sets: [{ set: 'other', dismissed: false, decided: 0, cards_total: 1, findings: 1, cards }] };
        return { ...reply, finding_sets, entities: { items: many.slice(message.offset, next), total: many.length, next_offset: next < many.length ? next : null } };
      };
    });
    await tabTo('#ef-reload');
    await press('Enter');
    await page.waitForFunction(() => root().querySelectorAll('#ef-entities tr').length === 100);
    await tabTo('#ef-next');
    for (const lamp of ['light.lamp_1100', 'light.lamp_1200']) {
      await press('Enter');
      await page.waitForFunction(id => root().querySelector('#ef-entities tr').dataset.entityRow === id, lamp);
      await settled();
    }
    // The last page has no Next. Shift+Tab goes on from its place, to Previous.
    await press('Enter');
    await page.waitForFunction(() => root().querySelector('#ef-entities tr').dataset.entityRow === 'light.lamp_1300');
    await settled();
    await press(back);
    await press('Enter');
    await page.waitForFunction(() => root().querySelector('#ef-entities tr').dataset.entityRow === 'light.lamp_1200');
    const set = '#ef-findings details';
    await tabTo(`${set} summary`);
    for (const open of [true, false]) {
      await press('Enter');
      await settled();
      assert.equal(await page.evaluate(wanted => root().querySelector(wanted).open, set), open);
    }
  }],
  ['a panel\'s backups open and close while another card changes', 'backups', async ({ page, tabTo, press, settled }) => {
    await tabTo('#pb-panels details summary');
    const open = () => page.evaluate(() => root().querySelector('#pb-panels details').open);
    const before = await open();
    await press('Enter');
    assert.equal(await open(), !before);
    await page.evaluate(async () => {
      const backups = await hass.callWS({ type: 'panel_assistant/panel_backups' });
      const [one, ...rest] = backups.panels;
      answer = message => (message.type === 'panel_assistant/panel_backups' ? { ...backups, panels: [{ ...one, stored_bytes: 5 }, ...rest] } : undefined);
      calls = [];
      push('panel_assistant/sidebar_updates', { kind: 'changed', topic: 'backups' });
    });
    await page.waitForFunction(() => calls.some(call => call.type === 'panel_assistant/panel_backups'));
    await settled();
    await press('Enter');
    assert.equal(await open(), before, 'the same card, drawn again');
  }],
  ...[false, true].map(atOnce => [`Check answers again, and Tab leaves the profile editor${atOnce ? ', where a disabled button loses focus at once' : ''}`, 'profiles', async ({ page, tabTo, press, tab, back, settled }) => {
    if (atOnce) await page.evaluate(() => {
      const disabled = Object.getOwnPropertyDescriptor(HTMLButtonElement.prototype, 'disabled');
      Object.defineProperty(HTMLButtonElement.prototype, 'disabled', { ...disabled, set(value) {
        const focused = value && this.matches(':focus');
        disabled.set.call(this, value);
        if (focused) this.blur();
      } });
    });
    await page.locator('#pr-library').selectOption('custom:wall');
    await page.locator('#pr-editor .cm-content').waitFor();
    await page.evaluate(() => { answer = message => (message.type === 'panel_assistant/profiles' && message.action === 'validate' ? later({ outcome: 'applied', result: { issues: [], valid: true } }) : undefined); });
    await tabTo('#pr-validate');
    for (let i = 0; i < 2; i++) { await press('Enter'); await settled(); }
    assert.equal((await sent(page, 'panel_assistant/profiles', { action: 'validate' })).length, 2);
    const text = () => page.evaluate(() => root().querySelector('#pr-editor .cm-content').innerText);
    const was = await text();
    // From the slider under the editor back into it, on out of it, and in again from Expand.
    await tabTo('#pr-grip', back);
    await press(back);
    assert.equal(await page.evaluate(() => !!root().activeElement.closest('.cm-editor')), true, 'in the editor');
    await press(tab);
    const grip = () => page.evaluate(() => Number(root().querySelector('#pr-grip').getAttribute('aria-valuenow')));
    const height = await grip();
    await press('ArrowDown');
    assert.notEqual(await grip(), height, 'Tab moved on to the slider');
    assert.equal(await text(), was, 'and typed nothing');
    // In the full window: the same Check, disabled while it runs, answers again.
    await tabTo('#pr-expand', back);
    await press('Enter');
    await settled();
    await press(tab);
    for (let i = 0; i < 2; i++) { await press('Enter'); await settled(); }
    assert.equal((await sent(page, 'panel_assistant/profiles', { action: 'validate' })).length, 4);
  }]),
  ['a redraw leaves focus in the full window after its heading was clicked', 'profiles', async ({ page, tabTo, press, settled }) => {
    await page.locator('#pr-library').selectOption('custom:wall');
    await page.locator('#pr-editor .cm-content').waitFor();
    await tabTo('#pr-expand');
    await press('Enter');
    await settled();
    await page.locator('#pr-full-title').click();
    await page.evaluate(() => { root().host.hass = { ...hass }; push('panel_assistant/sidebar_updates', { kind: 'changed', topic: 'profiles' }); });
    await settled();
    assert.equal(await page.evaluate(() => root().activeElement?.closest('#pr-full')?.id), 'pr-full', 'still in the full window');
    await press('Escape');
    assert.equal(await page.locator('#pr-full').isVisible(), false, 'Escape still closes it');
  }],
  ['a tab chosen from the menu hands back to the menu button', 'overview', async ({ page, tabTo, press }) => {
    const open = () => page.locator('#all-topbar.nav-open').count();
    await tabTo('#all-menu');
    await press('Enter');
    await tabTo('#tab-logs');
    await press('Enter');
    await page.waitForFunction(() => root().querySelector('#tab-logs').hasAttribute('aria-current'));
    assert.equal(await open(), 0);
    await press('Enter');
    assert.equal(await open(), 1);
  }, 390],
  ['a Community link hands back to its menu button', 'overview', async ({ page, tabTo, press }) => {
    await page.evaluate(() => root().querySelector('#discussions').addEventListener('click', event => event.preventDefault()));
    await tabTo('#github');
    for (let i = 0; i < 2; i++) {
      await press('Enter');
      assert.equal(await page.locator('#community[data-open]').count(), 1);
      await press('Enter');
      assert.equal(await page.locator('#community[data-open]').count(), 0);
    }
  }],
  ['Send answers again after a report failed', 'overview', async ({ page, tabTo, press, settled }) => {
    await page.evaluate(() => { answer = message => (message.type.startsWith('panel_assistant/sidebar_report/') ? later(Error('no route')) : undefined); });
    await tabTo('#ask, #github');
    await press('Enter');
    if (!await page.evaluate(() => root().querySelector('#report-dialog').open)) { await tabTo('#ask-menu'); await press('Enter'); }
    await tabTo('#report-message');
    await page.keyboard.type('It stopped');
    await tabTo('#send-report');
    for (let i = 0; i < 2; i++) { await press('Enter'); await settled(); }
    assert.equal((await sent(page, 'panel_assistant/sidebar_report/send')).length, 2);
  }],
  ['Try again on the install page answers again', 'install', async ({ page, tabTo, press, settled }) => {
    await page.locator('#retry').waitFor();
    await tabTo('#retry');
    const tries = await page.evaluate(() => window.tries);
    for (let i = 0; i < 2; i++) { await press('Enter'); await settled(); }
    assert.equal(await page.evaluate(() => window.tries) - tries, 2);
  }],
  ['each step of the USB installer goes on from its heading', 'usb', async ({ page, tabTo, press, tab }) => {
    const heading = () => page.evaluate(() => (document.activeElement.tagName === 'H2' ? document.activeElement.closest('.step').id : document.activeElement.tagName));
    await page.locator('#connect').waitFor();
    await tabTo('#connect');
    await press('Enter');
    await page.locator('#step-checking').waitFor();
    assert.equal(await heading(), 'step-checking');
    await page.locator('#step-error').waitFor();
    assert.equal(await heading(), 'step-error');
    const again = page.waitForEvent('load');
    await press(tab);
    await page.keyboard.press('Enter');
    await again;
    await page.locator('#connect').waitFor();
  }],
  ['the outcome of a restore at the end of the page stays in view', 'backups', async ({ page, settled }) => {
    await page.setViewportSize({ width: 360, height: 600 });
    // The last panel is the only one of its kind, so its oldest backup is the last thing on the page.
    await page.evaluate(async () => {
      const view = structuredClone(await hass.callWS({ type: 'panel_assistant/panel_backups' }));
      const last = view.panels.at(-1);
      last.profile = 'another-kind';
      const changed = () => push('panel_assistant/sidebar_updates', { kind: 'changed', topic: 'backups' });
      answer = message => {
        if (message.type === 'panel_assistant/panel_backups') return structuredClone(view);
        if (message.type !== 'panel_assistant/panel_backups/restore') return undefined;
        if (message.dry_run) return later({ config_keys: 42, profile_revisions: 1, wake_words: 2, profile_restart_required: true });
        // Home Assistant keeps a backup of the panel as it is, says so, and only then restores.
        setTimeout(() => {
          last.snapshots.push({ id: 'before', taken_at: '2026-11-30T03:30:00Z', trigger: 'before_restore', archive_size: 48213, version_code: 2894 });
          changed();
        }, 150);
        return later({ status: 'started', ended: 'partial' }, 500);
      };
      changed();
    });
    await settled();
    await page.locator('[data-entry="three"] summary').click();
    await page.locator('[data-snapshot="three-a"] button').nth(1).click();
    await page.locator('[data-phase="preview"]').waitFor();
    const scrolled = await page.evaluate(() => { const all = root().querySelector('#all'); all.scrollTop = all.scrollHeight; return all.scrollTop; });
    assert.ok(scrolled > 0, 'the page is long enough to scroll');
    await page.locator('[data-phase="preview"] .primary').click();
    await page.locator('[data-phase="started"]').waitFor();
    await settled();
    assert.match(await page.locator('[data-phase="started"]').innerText(), /Third panel was partly restored\./);
    const [box, view] = await page.evaluate(() => ['[data-phase="started"]', '#all'].map(selector => {
      const { top, bottom } = root().querySelector(selector).getBoundingClientRect();
      return { top, bottom };
    }));
    assert.ok(box.top >= view.top - 1 && box.bottom <= view.bottom + 1,
      `the restore message is out of view: ${JSON.stringify({ box, view })}`);
  }],
];

const only = process.argv[2] ?? '';
const base = `http://127.0.0.1:${server.address().port}/`;
async function run(engine, browser, [name, tabName, check, width = 1280]) {
  const page = await browser.newPage({ viewport: { width, height: 900 } });
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  try {
    const drawn = () => page.evaluate(() => new Promise(resolve => { let frames = 4; const next = () => (frames-- ? requestAnimationFrame(next) : resolve()); next(); }));
    // Everything the page asked for is answered and drawn, with nothing more asked meanwhile.
    const settled = async () => { do { await page.waitForFunction(() => window.asking === 0); await drawn(); } while (await page.evaluate(() => window.asking)); };
    await page.addInitScript(hooks);
    await page.route('**/*codemirror*', route => route.fulfill({ path: CODEMIRROR, contentType: 'text/javascript' }));
    if (tabName === 'usb') {
      await page.addInitScript(() => {
        Object.defineProperty(window, 'opener', { value: { closed: false } });
        Object.defineProperty(navigator, 'usb', { value: { addEventListener() {} } });
        window.root = () => document;
      });
      await page.route(`${base}usb`, async route => route.fulfill({ body: await installer, contentType: 'text/html' }));
      await page.goto(`${base}usb#handoff`);
    } else if (tabName === 'install') {
      await page.goto(base);
      await page.evaluate(() => {
        document.querySelector('panel-assistant-sidebar').remove();
        window.tries = 0;
        hass.fetchWithAuth = () => { window.tries++; return later(Error('no answer')); };
        const install = document.createElement('panel-assistant-usb-install');
        install.hass = hass; install.panel = { config: { installer_url: 'https://feed.test/' } };
        window.root = () => install.shadowRoot;
        document.body.append(install);
      });
    } else {
      await page.goto(`${base}?tab=${tabName}`);
      await page.waitForFunction(tab => root().querySelector(`#tab-${tab}`)?.hasAttribute('aria-current'), tabName);
      await settled();
    }
    const press = async key => { await page.keyboard.press(key); await drawn(); };
    const back = engine.tab.replace('Tab', 'Shift+Tab');
    const tabTo = async (selector, key = engine.tab) => {
      for (let i = 0; i < 600; i++) {
        await page.keyboard.press(key);
        if (await page.evaluate(wanted => !!root().activeElement?.matches(wanted), selector)) return;
      }
      throw Error(`Tab did not reach ${selector}`);
    };
    await check({ page, press, tabTo, settled, tab: engine.tab, back });
    assert.deepEqual(errors, []);
    return null;
  } catch (error) {
    return `${engine.name}: ${name}\n    ${String(error.message).split('\n').slice(0, 4).join('\n    ')}`;
  } finally { await page.close(); }
}

const installer = installerPage();
const wanted = CHECKS.filter(([name]) => name.includes(only));
const failed = (await Promise.all(ENGINES.map(async engine => {
  const browser = await engine.type.launch(engine.launch);
  try {
    const found = [];
    const waiting = [...wanted];
    await Promise.all(Array.from({ length: 3 }, async () => { while (waiting.length) found.push(await run(engine, browser, waiting.shift())); }));
    return found;
  } finally { await browser.close(); }
}))).flat().filter(Boolean);
server.close();
for (const line of failed) console.error(line);
console.log(`${wanted.length * ENGINES.length - failed.length}/${wanted.length * ENGINES.length} keyboard checks passed (${ENGINES.map(engine => engine.name).join(', ')})`);
process.exitCode = failed.length ? 1 : 0;
