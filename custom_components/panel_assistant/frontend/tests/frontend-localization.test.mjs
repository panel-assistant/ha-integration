import test from 'node:test';
import assert from 'node:assert/strict';
import { frontendLocale, frontendMessages, installerLocale, formatFrontendMessage, formatFrontendPlural, ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';
import { FRONTEND_TRANSLATIONS } from '../src/translations/index.mjs';

// The published steps check for another home app before the old one goes: without one the panel has no home screen.
const OLD_APP_STEPS = 'panel-assistant.io/go/repair?issue=old_app_needs_090';

test('an owner is never told to uninstall the old app without the safe steps', () => {
  const text = ENGLISH_MESSAGES.errors.installErrorNotClean;
  assert.ok(text.includes(`${OLD_APP_STEPS} `));
  assert.match(text, /no other home app, do not uninstall/);
});

test('every admitted frontend catalogue preserves English coverage and placeholders', () => {
  assert.deepEqual(Object.keys(FRONTEND_TRANSLATIONS).sort(), ['en', 'cs', 'da', 'de', 'es', 'fi', 'fr', 'hu', 'it', 'nb', 'nl', 'pl', 'pt', 'pt-BR', 'ro', 'sv', 'uk', 'zh-Hans', 'zh-Hant'].sort());
  const frozen = ['Home Assistant', 'Panel Assistant', 'ha-paneld', 'USB', 'Chrome', 'Edge', 'GitHub', 'Pickles', OLD_APP_STEPS];
  const count = (text, literal) => text.split(literal).length - 1;
  for (const [language, catalogue] of Object.entries(FRONTEND_TRANSLATIONS)) {
    for (const [group, english] of Object.entries(ENGLISH_MESSAGES)) {
      // English only until the next translation batch; remove this line with it.
      if (group === 'broadcast' && language !== 'en' && !catalogue[group]) continue;
      const expected = catalogue[group];
      const requiredKeys = keys => keys.filter(key => !key.includes('.')).sort();
      assert.deepEqual(requiredKeys(Object.keys(expected)), requiredKeys(Object.keys(english)), `${language}.${group}`);
      assert.deepEqual(frontendMessages(group, language), expected, `${language}.${group} must not silently fall back`);
      for (const [key, target] of Object.entries(catalogue[group])) {
        assert.ok(Object.hasOwn(english, key), `Unknown key ${language}.${group}.${key}`);
        const source = english[key];
        assert.equal(typeof target, 'string');
        if (source) assert.ok(target.length > 0, `${language}.${group}.${key} is empty`);
        for (const literal of frozen.filter(value => source.includes(value))) assert.equal(count(target, literal), count(source, literal), `${language}.${group}.${key} changed ${literal}`);
      }
    }
  }
});
test('locale lookup preserves distinct Portuguese and Chinese catalogue choices', () => {
  const signals = {
    pt: ['pt', 'PT_pt', 'pt-PT-u-nu-latn'],
    'pt-BR': [' PT_br ', 'pt-BR-u-nu-latn'],
    'zh-Hans': ['zh', 'zh-CN', 'zh-CN-u-nu-hanidec', 'zh-SG-u-ca-chinese', 'zh-Hans-CN', 'zh-Hans-TW'],
    'zh-Hant': ['zh-Hant', 'zh-Hant-CN', 'zh-Hant-TW', 'zh-TW-u-nu-hanidec', 'zh-HK', 'zh-MO'],
    en: ['pt-BRavo', 'pt-AO', 'zh-JP', 'nn', 'nn-NO', 'ja', '', null],
  };
  for (const [language, aliases] of Object.entries(signals)) {
    for (const alias of aliases) assert.equal(frontendLocale(alias), language, String(alias));
  }
});
test('locale lookup accepts regional aliases for the other supported catalogues', () => {
  const signals = {
    cs: ['cs', 'cs-CZ', 'cs_CZ-u-ca-gregory'],
    da: ['da-DK'], de: ['de-DE'], es: ['es_MX'], fi: ['fi-FI'], hu: ['hu-HU'],
    nb: ['nb', 'nb-NO', 'no', 'no-NO'], nl: ['nl-NL'], pl: ['pl-PL'], ro: ['ro-RO'],
    sv: ['sv-SE', 'sv-FI'], uk: ['uk-UA'],
  };
  for (const [language, aliases] of Object.entries(signals)) {
    for (const alias of aliases) assert.equal(frontendLocale(alias), language, alias);
  }
});
test('standalone installer uses explicit inherited language, then browser language, then English', () => {
  assert.equal(installerLocale({ search: '?lang=it-IT' }, { language: 'de' }), 'it');
  for (const [signal, language] of [['cs-CZ', 'cs'], ['pt-BR-u-nu-latn', 'pt-BR'], ['nl-NL', 'nl'], ['pl-PL', 'pl'], ['uk-UA', 'uk']]) {
    assert.equal(installerLocale({ search: '?lang=' + signal }, { language: 'de' }), language);
    assert.equal(installerLocale({ search: '' }, { language }), language);
  }
  assert.equal(installerLocale({ search: '?lang=ja' }, { language: 'de' }), 'en');
  assert.equal(installerLocale({ search: '?lang=pt-PT' }, { language: 'pt-BR' }), 'pt');
  assert.equal(installerLocale({ search: '?lang=zh-Hant-HK' }, { language: 'zh-CN' }), 'zh-Hant');
  assert.equal(installerLocale({ search: '?lang=pt-BRavo' }, { language: 'pt-BR' }), 'en');
  assert.equal(installerLocale({ search: '' }, { languages: ['no-NO'], language: 'nn-NO' }), 'nb');
  assert.equal(installerLocale({ search: '' }, { languages: ['fr-CA'], language: 'de' }), 'fr');
  assert.equal(installerLocale({ search: '' }, { language: 'ja' }), 'en');
});
for (const language of ['cs', 'pt-BR', 'de', 'nl', 'pl', 'uk']) test(`${language}: missing, empty or malformed translated placeholders safely show authoritative English`, () => {
  const fixture = { [language]: { sidebar: { more: '★ More', opening: '★ {wrong}', restarting: '', versionLabel: '★ {build}' } } };
  const messages = frontendMessages('sidebar', language, fixture);
  assert.equal(messages.more, '★ More');
  for (const key of ['opening', 'restarting', 'versionLabel', 'admin']) assert.equal(messages[key], ENGLISH_MESSAGES.sidebar[key]);
  assert.deepEqual(frontendMessages('sidebar', 'ja', fixture), ENGLISH_MESSAGES.sidebar);
  assert.equal(formatFrontendMessage('{panel} and {panel}', { panel: '<b>$&</b>' }), '<b>$&</b> and <b>$&</b>');
});

test('a literal singular stays at one and a count-safe form can cover Ukrainian 21', () => {
  const catalogue = { uk: { backups: { backupsOne: 'Literal 1', backupsMany: 'Generic {count}' } } };
  const text = count => formatFrontendPlural(frontendMessages('backups', 'uk-UA', catalogue), 'backups', 'backupsMany', count, { count });
  assert.equal(text(1), 'Literal 1');
  assert.equal(text(21), 'Generic 21');
  catalogue.uk.backups['backups.one'] = 'Singular {count}';
  assert.equal(text(1), 'Literal 1');
  assert.equal(text(21), 'Singular 21');
  catalogue.uk.backups['backups.one'] = 'Singular {bad}';
  assert.equal(text(21), 'Generic 21');
  delete catalogue.uk.backups.backupsMany;
  assert.equal(text(21), '21 backups kept');
});

test('the Portuguese sidebar catalogues retain their own plural rules at zero', () => {
  const backups = { 'backups.one': 'One {count}', backupsMany: 'Other {count}' };
  const catalogues = { pt: { backups }, 'pt-BR': { backups } };
  const text = language => formatFrontendPlural(frontendMessages('backups', language, catalogues),
    'backups', 'backupsMany', 0, { count: 0 });
  assert.equal(text('pt-PT'), 'Other 0');
  assert.equal(text('pt-BR'), 'One 0');
});
