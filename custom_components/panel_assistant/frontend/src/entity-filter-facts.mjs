// The Entity filter page's Details and Discovery lines, as text by element id.
import { formatFrontendMessage } from './frontend-localization.mjs';
import { integer, validDate } from './entity-filter-checks.mjs';

const REGISTRATION = { registered: 'registrationRegistered', missing: 'registrationMissing', replaced: 'registrationReplaced', unavailable: 'statusUnavailable' };

export const FACT_IDS = ['ef-dashboard-title', 'ef-document-key', 'ef-registration', 'ef-observed-count', 'ef-report-day',
  'ef-last-change', 'ef-coverage', 'ef-panel-convergence', 'ef-summary', 'ef-analyzed',
  'ef-discovery-server', 'ef-discovery-panel', 'ef-discovery-browser'];

// One line per place entities are found: the saved configuration, panel reports and browsers.
function discoveryFacts(discovery, messages, text) {
  const when = value => validDate(value) ? new Date(value).toLocaleString() : null;
  const server = discovery?.server, facts = {};
  const checked = when(server?.read_at) ?? when(server?.analyzed_at);
  facts['ef-discovery-server'] = checked && integer(server.static)
    ? text('discoveryServer', { time: checked, count: server.static })
    : messages.discoveryServerNever;
  for (const [observer, key] of [['panel', 'discoveryPanel'], ['browser', 'discoveryBrowser']]) {
    const row = discovery?.[observer], last = when(row?.last);
    facts['ef-discovery-' + observer] = last && integer(row.ids) && row.ids > 0 && integer(row.outside)
      ? text(key, { count: row.ids, time: last, outside: row.outside, added: integer(row.added) ? row.added : 0 })
      : messages[key + 'None'];
  }
  return facts;
}

export function documentFacts(doc, messages) {
  const text = (key, values) => formatFrontendMessage(messages[key], values);
  const change = doc.last_change;
  return {
    'ef-dashboard-title': text('documentTitle', {
      title: doc.registration_status === 'registered' && typeof doc.title === 'string' && doc.title.trim()
        ? doc.title : messages.statusUnavailable,
    }),
    'ef-document-key': text('documentKey', { key: doc.dashboard }),
    'ef-registration': text('registrationStatus', {
      status: messages[typeof doc.registration_status === 'string' && Object.hasOwn(REGISTRATION, doc.registration_status)
        ? REGISTRATION[doc.registration_status] : 'statusUnavailable'],
    }),
    'ef-observed-count': text('observedCount', {
      count: integer(doc.counts?.observed) ? doc.counts.observed : messages.statusUnavailable,
    }),
    'ef-report-day': text('reportDay', { day: integer(doc.report_day) ? doc.report_day : messages.statusUnavailable }),
    'ef-last-change': change && validDate(change.at) && integer(change.added) && integer(change.removed)
      && Array.isArray(change.reasons) && change.reasons.every(reason => typeof reason === 'string' && reason.trim())
      ? text('lastChange', { time: new Date(change.at).toLocaleString(), added: change.added, removed: change.removed,
        reasons: change.reasons.map(reason => reason.replaceAll('_', ' ')).join(', ') })
      : text('lastChangeUnavailable', { status: messages.statusUnavailable }),
    'ef-coverage': text('coverageStatus', {
      status: doc.coverage?.status === 'unqualified' ? messages.coverageUnqualified : messages.statusUnavailable,
    }),
    'ef-panel-convergence': text('panelConvergence', { status: messages.statusUnavailable }),
    'ef-summary': text('summary', { static: doc.counts?.static ?? 0,
      candidates: doc.counts?.candidates ?? 0, pins: doc.counts?.pins ?? 0, exclusions: doc.counts?.exclusions ?? 0 })
      + (integer(doc.counts?.inactive_exclusions) ? ` · ${text('inactiveCount', { count: doc.counts.inactive_exclusions })}` : ''),
    'ef-analyzed': doc.analyzed_at
      ? text('analyzedAt', { time: new Date(doc.analyzed_at).toLocaleString(), revision: doc.revision }) : messages.notAnalyzed,
    ...discoveryFacts(doc.discovery, messages, text),
  };
}
