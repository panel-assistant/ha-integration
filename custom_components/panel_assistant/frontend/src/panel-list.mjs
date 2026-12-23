// The panel list Home Assistant pushes to the sidebar: its display contract, and nothing else let through.
import { parseConnection } from './connection-details.mjs';

export const REPO_URL = 'https://github.com/panel-assistant/ha-integration';
const STATES = new Set(['reachable', 'unreachable', 'not_loaded', 'restarting']);
const REASONS = new Set(['update', 'settings', 'recovery', 'reboot']);

export function parsePanels(value) {
  if (!value || !Array.isArray(value.panels) || value.panels.length > 200) throw Error('invalid panels');
  const ids = new Set();
  return value.panels.map(row => {
    if (!row || typeof row.entry_id !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(row.entry_id) || ids.has(row.entry_id) ||
      typeof row.title !== 'string' || row.title.length > 256 || !STATES.has(row.state) ||
      (row.state === 'restarting' && !REASONS.has(row.reason)) ||
      (row.device_id !== null && row.device_id !== undefined && typeof row.device_id !== 'string') ||
      (row.catalog !== undefined && !(Number.isSafeInteger(row.catalog) && row.catalog >= 0))) throw Error('invalid panel');
    ids.add(row.entry_id);
    // `catalog` moves whenever the panel's profile catalogue may have changed (the Profiles tab reads it then).
    const connection = parseConnection(row.connection);
    const feedback = row.setup_feedback;
    const drafts = typeof feedback?.discussion === 'string' && feedback.discussion.startsWith(REPO_URL + '/discussions/new?') &&
      typeof feedback.report === 'string' && feedback.report.startsWith(REPO_URL + '/issues/new?');
    return { entry_id: row.entry_id, title: row.title, state: row.state, device_id: row.device_id ?? null,
      ...(drafts ? { feedback } : {}),
      catalog: row.catalog ?? 0, ...(connection ? { connection } : {}), ...(row.state === 'restarting' ? { reason: row.reason } : {}) };
  });
}
