// The sidebar's addresses: which panel, page and card a Home Assistant route names, and the way back.
import { ALL, ALL_TABS } from './all-panels.mjs';
import { panelPath } from './overview.mjs';

export const ADD_PANEL_PATH = '/config/integrations/dashboard/add?domain=panel_assistant';
export const SETTINGS_PATH = '/config/integrations/integration/panel_assistant';
// A card on a panel's page a route or a move may name (the route's third part).
export const ANCHOR = /^[A-Za-z0-9_-]{1,64}$/;

// A route `/<entry>/<page>/<anchor>` opens that panel at one of its pages, scrolled to the element
// the anchor names (a Repair's link to a settings card). Anything else after the entry is ignored.
// `/all/<tab>` opens All panels at one of its tabs; a route naming no panel opens All panels too.
export const ROUTE_PAGES = new Set(['configure', 'setup', 'install', 'entities']);
export function routeTarget(path) {
  const [entryId = '', page, anchor] = typeof path === 'string' ? path.slice(1).split('/') : [];
  if (entryId === ALL) return { entryId, suffix: ALL_TABS.includes(page) ? page : '' };
  // Bookmarks to the old embedded Profile page now open the central library.
  if (entryId && page === 'profiles') return { entryId: ALL, suffix: page, replace: true };
  // The panel's own Logs page is retired too: All panels' Logs tab opens with that panel chosen.
  if (entryId && page === 'logs') return { entryId: ALL, suffix: page, replace: true, panel: entryId };
  if (!ROUTE_PAGES.has(page)) return { entryId, suffix: '' };
  return { entryId, suffix: ANCHOR.test(anchor ?? '') ? `${page}#${anchor}` : page };
}

export const panelRoute = (entryId, page, anchor) => `${panelPath(entryId)}${page ? '/' + page : ''}${page && anchor ? '/' + anchor : ''}`;

export function navigate(path) {
  history.pushState(null, '', path);
  window.dispatchEvent(new CustomEvent('location-changed', { detail: { replace: false } }));
}
