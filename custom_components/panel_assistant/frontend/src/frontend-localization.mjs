import { FRONTEND_TRANSLATIONS } from './translations/index.mjs';

export const ENGLISH_MESSAGES = FRONTEND_TRANSLATIONS.en;
const SUPPORTED = Object.keys(FRONTEND_TRANSLATIONS);

export function frontendLocale(signal) {
  if (typeof signal !== 'string') return 'en';
  const tag = signal.trim().replaceAll('_', '-').toLowerCase();
  const base = tag.split('-')[0];
  if (base === 'pt') {
    if (/^pt-br(?:-|$)/.test(tag)) return 'pt-BR';
    return tag === 'pt' || /^pt-pt(?:-|$)/.test(tag) ? 'pt' : 'en';
  }
  if (base === 'zh') {
    if (/^zh-hans(?:-|$)/.test(tag)) return 'zh-Hans';
    if (/^zh-(?:hant|tw|hk|mo)(?:-|$)/.test(tag)) return 'zh-Hant';
    return tag === 'zh' || /^zh-(?:cn|sg)(?:-|$)/.test(tag) ? 'zh-Hans' : 'en';
  }
  if (tag === 'no' || /^no-no(?:-|$)/.test(tag)) return 'nb';
  return SUPPORTED.includes(base) ? base : 'en';
}

const messageSources = new WeakMap();
const cardinalRules = new Map();

function cardinalCategory(locale, count) {
  if (typeof Intl.PluralRules !== 'function') return count === 1 ? 'one' : 'other';
  if (!cardinalRules.has(locale)) {
    cardinalRules.set(locale, new Intl.PluralRules(locale === 'pt' ? 'pt-PT' : locale));
  }
  return cardinalRules.get(locale).select(count);
}

function placeholders(text) {
  return [...text.matchAll(/\{([A-Za-z_]+)\}/g)].map(match => match[1]).sort().join(',');
}

export function frontendMessages(group, language, catalogues = FRONTEND_TRANSLATIONS) {
  const english = ENGLISH_MESSAGES[group];
  const locale = frontendLocale(language);
  const translated = catalogues[locale]?.[group];
  const available = {};
  const messages = {};
  for (const [key, value] of Object.entries(english)) {
    const candidate = translated?.[key];
    const valid = typeof candidate === 'string' && (candidate || !value) && placeholders(candidate) === placeholders(value);
    if (valid) available[key] = candidate;
    // Optional categories are usable only if present in this catalogue.
    if (valid || !key.includes('.')) messages[key] = valid ? candidate : value;
  }
  messageSources.set(messages, { english, locale, available });
  return messages;
}

export function formatFrontendPlural(messages, stem, otherKey, count, values) {
  const { english, locale, available } = messageSources.get(messages);
  const category = cardinalCategory(locale, count);
  const oneKey = `${stem}One`;
  const countSafeOne = Object.hasOwn(english, `${stem}.one`);
  // The preserved singular for these families contains the literal 1.
  const single = category === 'one' && (!countSafeOne || count === 1) ? available[oneKey] : undefined;
  const template = single ?? available[`${stem}.${category}`] ?? available[otherKey]
    ?? english[cardinalCategory('en', count) === 'one' ? oneKey : otherKey];
  return formatFrontendMessage(template, values);
}

export function formatFrontendMessage(template, values) {
  return template.replace(/\{([A-Za-z_]+)\}/g, (match, key) => Object.hasOwn(values, key) ? String(values[key]) : match);
}

export function installerLocale(location = globalThis.location, navigator = globalThis.navigator) {
  const explicit = new URLSearchParams(location?.search ?? '').get('lang');
  if (explicit !== null) return frontendLocale(explicit);
  return frontendLocale(navigator?.languages?.[0] ?? navigator?.language);
}
