import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount, store, leaveSettings } from './fixtures/sidebar-harness.mjs';
import { formatFrontendMessage, frontendMessages } from '../src/frontend-localization.mjs';

const M = frontendMessages('allPanels', 'en');
const VIEW_KEY = 'ha-paneld.configure.view.v1';
const EVIL = '<b>Hey</b> & bye';

// What Panel Assistant sends (voice_settings.py).
function voice(changes = {}) {
  return {
    revision: 1, seeded: true, wake_words: ['okay_nabu', 'hey_pantry'], pipelines: { hey_pantry: 'kitchen' }, stop_word: true,
    words: [
      { id: 'okay_nabu', phrase: 'Okay Nabu', source: 'bundled' },
      { id: 'hey_jarvis', phrase: 'Hey Jarvis', source: 'bundled' },
      { id: 'hey_home_assistant', phrase: 'Hey Home Assistant', source: 'community' },
      { id: 'hey_pantry', phrase: EVIL, source: 'own' },
    ],
    community: [{ id: 'nocturna', phrase: 'Nocturna', author: 'M', license: 'Apache-2.0', license_url: 'https://x' }],
    assist_pipelines: [{ id: 'kitchen', name: 'Kitchen helper' }, { id: 'local', name: 'Local voice' }],
    status: { microphones: 3, following: ['Hallway', 'Study'], waiting: [], installing: [{ panel: 'Hallway', words: [EVIL] }], no_copy: [{ panel: 'Study', words: ['Nocturna', 'Hey Pip'] }], cannot_follow: ['Workshop'] },
    differed: [], visible: true, ...changes,
  };
}

function settingsHass(view) {
  const hass = fakeHass();
  hass.handlers['panel_assistant/fleet_log_policy'] = () => ({
    policy: { destination: 'none', host: '', port: 514, app_level: 5, system_level: 0, also_home_assistant: false }, saved: [], panels: [],
  });
  hass.state = view;
  hass.handlers['panel_assistant/voice'] = () => structuredClone(hass.state);
  for (const type of ['set', 'add', 'import', 'remove', 'dismiss']) {
    hass.handlers[`panel_assistant/voice/${type}`] = message => { change(hass.state, message); return structuredClone(hass.state); };
  }
  return hass;
}

// What Panel Assistant does with each write (voice_settings.py): a tick chooses or drops one word of those it keeps
// then, an Add chooses the word it adds, and every change raises the revision.
function change(state, message) {
  const kind = message.type.split('/').at(-1);
  if (message.wake_words) state.wake_words = message.wake_words;
  if (message.enable && !state.wake_words.includes(message.enable)) state.wake_words = [...state.wake_words, message.enable];
  if (message.disable) state.wake_words = state.wake_words.filter(id => id !== message.disable);
  if (kind === 'add') {
    state.words = [...state.words, { id: message.wake_word, phrase: 'Nocturna', source: 'community' }];
    state.wake_words = [...state.wake_words, message.wake_word];
  }
  if (kind === 'remove') {
    state.words = state.words.filter(word => word.id !== message.wake_word);
    state.wake_words = state.wake_words.filter(id => id !== message.wake_word);
  }
  if (kind === 'dismiss') state.differed = [];
  state.revision++;
}

// Each write is held until released, and Panel Assistant applies it then, so a tick can be made while an Add, a
// Remove or another tick is still on its way; a read is answered at once from what is kept.
function holdWrites(hass) {
  const held = [];
  for (const type of ['set', 'add', 'remove']) {
    hass.handlers[`panel_assistant/voice/${type}`] = message => new Promise(resolve => held.push(() => {
      change(hass.state, message);
      resolve(structuredClone(hass.state));
    }));
  }
  const one = async () => { held.shift()(); await tick(); await tick(); };
  return Object.assign(async () => { while (held.length) await one(); }, { one });
}

const chipFor = ($, phrase) => $('#voice-chips').children.find(chip => texts(chip).includes(phrase)).children[0];
const texts = node => [node.textContent, ...node.children.flatMap(texts)].filter(Boolean);
const sent = (hass, type) => hass.ws.filter(message => message.type === type);
const classOf = node => node.getAttribute('class');

async function open(view, advanced = false) {
  markup.length = 0;
  store.set(VIEW_KEY, JSON.stringify({ advanced, descriptions: true, revealed: [], filter: '' }));
  const hass = settingsHass(view);
  const mounted = await mount(hass, false, '/all/settings');
  await tick();
  return { hass, ...mounted };
}

test('the Voice card shows the chosen words as chips, the status, and offers three advanced settings', async () => {
  const { $ } = await open(voice());
  assert.equal($('#voice-card').hidden, false);
  assert.equal($('#voice-card-title').textContent, M.voiceCard);
  assert.equal(classOf($('#voice-card')), 'card vcard');
  const chips = $('#voice-chips').children;
  assert.deepEqual(chips.map(chip => chip.children[1].textContent), ['Okay Nabu', 'Hey Jarvis', 'Hey Home Assistant', EVIL]);
  assert.deepEqual(chips.map(chip => chip.children[0].checked), [true, false, false, true]);
  // Panel text is only ever text.
  assert.ok(!markup.some(html => html.includes(EVIL)));
  assert.deepEqual($('#voice-status').children.map(line => [classOf(line), line.textContent]), [
    ['ok', '✓ 2 panels with a microphone use these.'],
    ['warn', M.voiceInstalling.replace('{panel}', 'Hallway').replace('{words}', EVIL)],
    ['warn', M.voiceNoCopy.replaceAll('{panel}', 'Study').replace('{words}', 'Nocturna, Hey Pip')],
    ['warn', M.voiceCannotFollow.replace('{panel}', 'Workshop')],
  ]);
  const more = $('#voice-more');
  assert.equal(more.hidden, false);
  assert.equal(more.textContent, 'Show 3 advanced settings');
  more.fire('click');
  assert.equal(classOf($('#voice-card')), 'card vcard show-adv');
  assert.equal(more.textContent, M.voiceHideAdvanced);
  assert.equal(more.getAttribute('aria-expanded'), 'true');
});

test('Advanced lists each word with its pipeline on the same line, and the remembered view opens it', async () => {
  const { $ } = await open(voice(), true);
  assert.equal(classOf($('#voice-card')), 'card vcard show-adv');
  // In Advanced the card's own reveal is not offered.
  assert.equal($('#voice-more').hidden, true);
  const [head, ...rows] = $('#voice-list').children;
  assert.deepEqual(texts(head), [M.voiceWordHeader, M.voiceStarts]);
  assert.deepEqual(rows.map(row => row.getAttribute('id')), ['voice-row-okay_nabu', 'voice-row-hey_jarvis', 'voice-row-hey_home_assistant', 'voice-row-hey_pantry']);
  const [box, name, control] = rows[3].children;
  assert.equal(box.checked, true);
  assert.deepEqual(texts(name), [EVIL, 'Your own · ', 'Remove']);
  assert.deepEqual(texts(rows[2].children[1]), ['Hey Home Assistant', 'Community · ', 'Remove']);
  const select = control.children[0];
  assert.equal(select.value, 'kitchen');
  assert.deepEqual(select.children.map(item => [item.value, item.textContent]), [['', M.voicePreferred], ['kitchen', 'Kitchen helper'], ['local', 'Local voice']]);
  // An unticked word's pipeline cannot be chosen.
  assert.equal(rows[1].children[2].children[0].disabled, true);
  assert.equal(rows[0].children[2].children[0].disabled, false);
  // One menu adds a word: community words, then importing a trained one.
  const add = $('#voice-add');
  assert.deepEqual(add.children.map(group => [group.getAttribute('label'), group.children.map(item => item.value)]),
    [[M.voiceCommunity, ['nocturna']], [M.voiceOwn, ['import']]]);
  assert.equal(add.children[1].children[0].textContent, M.voiceImport);
  assert.equal($('#voice-stop').checked, true);
});

test('choices go to Panel Assistant one at a time, and the import opens the file picker from the Add button', async () => {
  const { $, hass } = await open(voice(), true);
  const rows = $('#voice-list').children.slice(1);
  const jarvis = rows[1].children[0];
  jarvis.checked = true;
  jarvis.fire('change');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/voice/set').at(-1), { type: 'panel_assistant/voice/set', enable: 'hey_jarvis' });
  const pipeline = $('#voice-list').children[1].children[2].children[0];
  pipeline.value = 'local';
  pipeline.fire('change');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/voice/set').at(-1), { type: 'panel_assistant/voice/set', wake_word: 'okay_nabu', pipeline: 'local' });
  $('#voice-stop').checked = false;
  $('#voice-stop').fire('change');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/voice/set').at(-1), { type: 'panel_assistant/voice/set', stop_word: false });
  $('#voice-list').children[4].children[1].children[1].children[0].fire('click');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/voice/remove'), [{ type: 'panel_assistant/voice/remove', wake_word: 'hey_pantry' }]);

  $('#voice-add').value = 'nocturna';
  $('#voice-add-button').fire('click');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/voice/add'), [{ type: 'panel_assistant/voice/add', wake_word: 'nocturna' }]);
  let picked = 0;
  $('#voice-file').click = () => { picked++; };
  $('#voice-add').value = 'import';
  $('#voice-add-button').fire('click');
  assert.equal(picked, 1);
  const file = (name, body) => ({ name, text: async () => body, arrayBuffer: async () => new TextEncoder().encode(body).buffer });
  $('#voice-file').fire('change', { target: { files: [file('Hey Pickle.json', '{"type":"micro"}'), file('hey_pickle.tflite', 'model')] } });
  await tick(); await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/voice/import'), [{ type: 'panel_assistant/voice/import', name: 'Hey Pickle.json', manifest: '{"type":"micro"}', model: btoa('model') }]);
  // One file alone is not a wake word.
  $('#voice-file').fire('change', { target: { files: [file('a.json', '{}')] } });
  await tick();
  assert.equal($('#voice-result').textContent, M.voiceImportFiles);
  assert.equal(sent(hass, 'panel_assistant/voice/import').length, 1);
});

test('a refusal says why, and the panels that differed are listed once until dismissed', async () => {
  const { $, hass } = await open(voice({ differed: [{ entry_id: 'a', panel: 'Study', gains: ['Okay Nabu'], loses: ['Alexa'] }] }));
  assert.equal($('#voice-differed').hidden, false);
  assert.equal($('#voice-differed-text').textContent, `${M.voiceDiffered} Study (adds Okay Nabu; drops Alexa).`);
  $('#voice-dismiss').fire('click');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/voice/dismiss'), [{ type: 'panel_assistant/voice/dismiss' }]);
  assert.equal($('#voice-differed').hidden, true);

  hass.handlers['panel_assistant/voice/set'] = () => { throw Object.assign(Error('Every panel needs at least one wake word.'), { code: 'last_wake_word' }); };
  const nabu = $('#voice-chips').children[0].children[0];
  nabu.checked = false;
  nabu.fire('change');
  await tick();
  assert.equal($('#voice-result').textContent, M.voiceErrorLastWord);
  assert.equal($('#voice-result').getAttribute('data-kind'), 'error');
  assert.equal($('#voice-chips').children[0].children[0].checked, true);
});

test('a wake word that could not be added says what to do for its cause', async () => {
  const { $, hass } = await open(voice(), true);
  const refuse = (type, code) => { hass.handlers[`panel_assistant/voice/${type}`] = () => { throw Object.assign(Error('a reason for the log'), { code }); }; };
  refuse('add', 'wake_word_download_failed');
  $('#voice-add').value = 'nocturna';
  $('#voice-add-button').fire('click');
  await tick(); await tick();
  assert.equal($('#voice-result').textContent, M.voiceErrorDownload);

  const file = name => ({ name, text: async () => '{}', arrayBuffer: async () => new ArrayBuffer(1) });
  // Home Assistant answers a file outside its size limits with invalid_format.
  for (const [code, text] of [['wake_word_name', M.voiceErrorName], ['wake_word_refused', M.voiceErrorRefused], ['invalid_format', M.voiceErrorRefused]]) {
    refuse('import', code);
    $('#voice-file').fire('change', { target: { files: [file('hey_pickle.json'), file('hey_pickle.tflite')] } });
    await tick(); await tick();
    assert.equal($('#voice-result').textContent, text, code);
  }
});

test('unseeded, the card says each panel keeps its own; with no microphone it is hidden', async () => {
  const { $ } = await open(voice({ seeded: false, wake_words: [], pipelines: {}, status: { microphones: 2, following: [], waiting: [], installing: [], cannot_follow: [] } }));
  assert.deepEqual($('#voice-status').children.map(line => line.textContent), [M.voiceUnseeded]);
  assert.ok($('#voice-chips').children.every(chip => chip.children[0].checked === false));
  const hidden = await open(voice({ seeded: false, visible: false }));
  assert.equal(hidden.$('#voice-card').hidden, true);
});

test('Home Assistant saying the voice settings changed reads them again', async () => {
  const { hass } = await open(voice());
  const reads = sent(hass, 'panel_assistant/voice').length;
  hass.state = voice({ wake_words: ['okay_nabu'] });
  await hass.notice('voice');
  assert.equal(sent(hass, 'panel_assistant/voice').length, reads + 1);
});

test('words ticked while earlier saves are still on their way are all kept', async () => {
  const { $, hass } = await open(voice({ wake_words: ['okay_nabu'], pipelines: {} }));
  const release = holdWrites(hass);
  chipFor($, 'Hey Jarvis').checked = true; chipFor($, 'Hey Jarvis').fire('change');
  chipFor($, 'Hey Home Assistant').checked = true; chipFor($, 'Hey Home Assistant').fire('change');
  await tick();
  await release.one(); // the first reply arrives while the second save waits
  chipFor($, EVIL).checked = true; chipFor($, EVIL).fire('change');
  await release();
  // Each tick is sent as the one word it changes, never as a list.
  assert.deepEqual(sent(hass, 'panel_assistant/voice/set').map(({ type, ...change }) => change),
    [{ enable: 'hey_jarvis' }, { enable: 'hey_home_assistant' }, { enable: 'hey_pantry' }]);
  assert.deepEqual(new Set(hass.state.wake_words), new Set(['okay_nabu', 'hey_jarvis', 'hey_home_assistant', 'hey_pantry']));
  assert.deepEqual($('#voice-chips').children.map(chip => chip.children[0].checked), [true, true, true, true]);
});


test('a word ticked while an Add is on its way keeps the added word', async () => {
  const { $, hass } = await open(voice({ wake_words: ['okay_nabu'], pipelines: {} }));
  const release = holdWrites(hass);
  $('#voice-add').value = 'nocturna';
  $('#voice-add-button').fire('click');
  await tick();
  const jarvis = chipFor($, 'Hey Jarvis');
  jarvis.checked = true; jarvis.fire('change');
  await tick();
  await release();
  assert.deepEqual(new Set(hass.state.wake_words), new Set(['okay_nabu', 'hey_jarvis', 'nocturna']));
  assert.equal(chipFor($, 'Nocturna').checked, true);
  assert.equal(chipFor($, 'Hey Jarvis').checked, true);
});

test('a word ticked while a Remove is on its way does not bring the removed word back', async () => {
  const { $, hass } = await open(voice({ wake_words: ['okay_nabu', 'hey_pantry'], pipelines: {} }), true);
  const release = holdWrites(hass);
  const pantry = $('#voice-list').children.find(row => texts(row).includes(EVIL));
  pantry.children[1].children[1].children[0].fire('click');
  assert.deepEqual(sent(hass, 'panel_assistant/voice/remove'), [{ type: 'panel_assistant/voice/remove', wake_word: 'hey_pantry' }]);
  await tick();
  const jarvis = chipFor($, 'Hey Jarvis');
  jarvis.checked = true; jarvis.fire('change');
  await tick();
  await release();
  assert.deepEqual(new Set(hass.state.wake_words), new Set(['okay_nabu', 'hey_jarvis']));
  assert.equal(hass.state.words.some(word => word.id === 'hey_pantry'), false);
});

test('a read answered while an Add is on its way neither hides the added word nor costs it on the next tick', async () => {
  const { $, hass } = await open(voice({ wake_words: ['okay_nabu'], pipelines: {} }));
  const release = holdWrites(hass);
  $('#voice-add').value = 'nocturna';
  $('#voice-add-button').fire('click');
  await tick();
  // Home Assistant says the settings changed; the read is answered before the Add is applied.
  await hass.notice('voice');
  await tick();
  chipFor($, 'Hey Jarvis').checked = true; chipFor($, 'Hey Jarvis').fire('change');
  await tick();
  await release();
  assert.deepEqual(new Set(hass.state.wake_words), new Set(['okay_nabu', 'nocturna', 'hey_jarvis']));
  assert.equal(chipFor($, 'Nocturna').checked, true);
  assert.equal(chipFor($, 'Hey Jarvis').checked, true);
});

test('a word removed on another card meanwhile says so and keeps the kept ticks', async () => {
  const { $, hass } = await open(voice({ wake_words: ['okay_nabu'], pipelines: {} }));
  hass.handlers['panel_assistant/voice/set'] = () => { throw Object.assign(Error('hey_jarvis is no longer kept'), { code: 'wake_word_unavailable' }); };
  chipFor($, 'Hey Jarvis').checked = true; chipFor($, 'Hey Jarvis').fire('change');
  await tick(); await tick();
  assert.equal($('#voice-result').textContent, M.voiceErrorUnavailable);
  assert.equal(chipFor($, 'Hey Jarvis').checked, false);
});

test('a pipeline choice lost with the connection leaves the menu on the pipeline Home Assistant keeps', async () => {
  // The owner picks Local voice for a word kept on Kitchen helper, and the connection drops before the reply. The
  // write either never reached Home Assistant, or did and only its reply was lost.
  const lose = async landed => {
    const { $, hass } = await open(voice(), true);
    const menu = () => $('#voice-list').children.find(row => texts(row).includes(EVIL)).children[2].children[0];
    assert.equal(menu().value, 'kitchen');
    let drop;
    hass.handlers['panel_assistant/voice/set'] = message => new Promise((_, reject) => {
      if (landed) { hass.state.pipelines = { ...hass.state.pipelines, [message.wake_word]: message.pipeline }; hass.state.revision++; }
      drop = () => reject(Object.assign(Error('Connection lost'), { code: 3 }));
    });
    menu().value = 'local';
    menu().fire('change');
    await tick();
    assert.deepEqual(sent(hass, 'panel_assistant/voice/set'), [{ type: 'panel_assistant/voice/set', wake_word: 'hey_pantry', pipeline: 'local' }]);
    // Home Assistant's connection holds a read made while it is away and sends it once it is back.
    const waiting = [];
    hass.handlers['panel_assistant/voice'] = () => new Promise(resolve => waiting.push(resolve));
    hass.connection.connected = false;
    drop();
    await tick();
    hass.connection.connected = true;
    hass.handlers['panel_assistant/voice'] = () => structuredClone(hass.state);
    for (const resolve of waiting) resolve(structuredClone(hass.state));
    hass.connection.listeners.get('ready')();
    await tick(); await tick();
    assert.equal($('#voice-result').getAttribute('data-kind'), 'error');
    return { shown: menu().value, kept: hass.state.pipelines.hey_pantry };
  };
  assert.deepEqual(await lose(true), { shown: 'local', kept: 'local' });
  assert.deepEqual(await lose(false), { shown: 'kitchen', kept: 'kitchen' });
});

test('panels that have yet to apply the voice settings are named, but not before anything is chosen', async () => {
  const status = { microphones: 3, following: ['Hallway'], waiting: ['Study', EVIL], installing: [], no_copy: [], cannot_follow: [] };
  const { $, hass } = await open(voice({ status }));
  const lines = () => $('#voice-status').children.map(line => line.textContent);
  assert.deepEqual(lines(), [
    '✓ 1 panel with a microphone uses these.',
    `Study, ${EVIL} have not applied these settings yet.`,
  ]);
  assert.ok(!markup.some(html => html.includes(EVIL)));
  // The panel's own report makes Home Assistant say so, and the line goes.
  hass.state = voice({ status: { ...status, following: ['Hallway', 'Study', EVIL], waiting: [] } });
  await hass.notice('voice');
  await tick();
  assert.deepEqual(lines(), ['✓ 3 panels with a microphone use these.']);
  const unseeded = await open(voice({ seeded: false, wake_words: [], pipelines: {}, status: { ...status, following: [] } }));
  assert.deepEqual(unseeded.$('#voice-status').children.map(line => line.textContent), [M.voiceUnseeded]);
});

test('a refused wake word is not still shown on the next visit', async () => {
  const { $, hass } = await open(voice());
  hass.handlers['panel_assistant/voice/set'] = () => { throw Object.assign(Error('no'), { code: 'last_wake_word' }); };
  const nabu = $('#voice-chips').children[0].children[0];
  nabu.checked = false;
  nabu.fire('change');
  await tick();
  assert.equal($('#voice-result').textContent, M.voiceErrorLastWord);
  await leaveSettings($);
  assert.equal($('#voice-result').textContent, '');
});
