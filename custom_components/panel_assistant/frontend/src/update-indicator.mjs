// The sidebar title's update indicator: an icon beside the build number when Panel Assistant has a
// release waiting in the store, a build on disk that only a Home Assistant restart will run, or a store pre-release setting.
// Hovering or clicking it opens a small card with the store setting and any update or restart action.
//
// Nothing here installs anything itself. A release is read from the store's own update entity
// (Marketplace or HACS) and installed through it; a waiting build is what the integration's restart
// check found (repairs_restart.py), pushed on the sidebar's update subscription.
import { formatFrontendMessage, frontendMessages } from './frontend-localization.mjs';

// The stores whose update entity can carry Panel Assistant; repairs_restart.py STORE_DOMAINS.
export const STORE_PLATFORMS = new Set(['marketplace', 'hacs']);
// Both stores picture an integration with its brand icon, named by its domain: Marketplace at
// /api/brands/integration/<domain>/icon.png (live on Core 2026.11.2), HACS at
// brands.home-assistant.io/_/<domain>/icon.png. Core adds a query to some brand pictures.
const OUR_PICTURE = /\/panel_assistant\/icon\.png(?:[?#]|$)/;
const VERSION = /^[0-9A-Za-z.+-]{1,32}$/;
const NOTE_LINES = 5;
const NOTE_LENGTH = 200;

const ICONS = {
  // mdi:arrow-up-circle-outline
  update: 'M12,20C7.59,20 4,16.41 4,12C4,7.59 7.59,4 12,4C16.41,4 20,7.59 20,12C20,16.41 16.41,20 12,20M12,22A10,10 0 0,0 22,12A10,10 0 0,0 12,2A10,10 0 0,0 2,12A10,10 0 0,0 12,22M11,10.83V16H13V10.83L15.59,13.41L17,12L12,7L7,12L8.41,13.41L11,10.83Z',
  // mdi:restart
  restart: 'M12,4C14.1,4 16.1,4.8 17.6,6.3C20.7,9.4 20.7,14.5 17.6,17.6C15.8,19.5 13.3,20.2 10.9,19.9L11.4,17.9C13.1,18.1 14.9,17.5 16.2,16.2C18.5,13.9 18.5,10.1 16.2,7.7C15.1,6.6 13.5,6 12,6V10.6L7,5.6L12,0.6V4M6.3,17.6C3.7,15 3.3,11 5.1,7.9L6.6,9.4C5.5,11.6 5.9,14.4 7.8,16.2C8.3,16.7 8.9,17.1 9.6,17.4L9,19.4C8,19 7.1,18.4 6.3,17.6Z',
};

export const UPDATE_CSS = `
      #update{position:relative;flex-shrink:0;display:inline-flex}
      #update-button{position:relative;width:40px;height:40px;min-height:40px;border-radius:50%}
      #update-button:focus-visible{outline:2px solid currentColor;outline-offset:-2px}
      #update-dot{pointer-events:none;position:absolute;top:6px;inset-inline-end:6px;width:8px;height:8px;box-sizing:content-box;background:var(--accent-color,#ff9800);border-radius:50%;border:2px solid var(--app-header-background-color,var(--primary-color,#03a9f4));box-shadow:inset 0 0 0 1px currentColor}
      #update-pop{position:absolute;z-index:3;top:100%;inset-inline-start:0;width:340px;max-width:calc(100vw - 32px);box-sizing:border-box;padding:16px;display:flex;flex-direction:column;gap:8px;background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);border-radius:8px;box-shadow:0 2px 4px -1px rgba(0,0,0,.2),0 4px 5px rgba(0,0,0,.14),0 1px 10px rgba(0,0,0,.12);font-size:.875rem;line-height:1.45}
      #update-pop p,#update-pop ul{margin:0}
      #update-title{font-size:1rem;font-weight:500;overflow-wrap:anywhere}
      #update-detail{color:var(--secondary-text-color,#727272);overflow-wrap:anywhere}
      #update-prerelease{color:var(--secondary-text-color,#727272);overflow-wrap:anywhere}
      #update-notes{padding-inline-start:18px;overflow-wrap:anywhere}
      #update-actions,#update-confirm{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;gap:8px;margin-top:4px}
      #update-pop a{color:var(--accent);min-height:36px;display:inline-flex;align-items:center;padding:0 4px;margin-inline-end:auto}
      #update-pop .pbtn{min-height:36px;padding:0 14px;white-space:nowrap}
      #update-pop .pbtn,#update-pop a{font-size:.875rem}
      [data-narrow] #update-pop{position:fixed;top:56px;inset-inline:16px;width:auto;max-width:none}
      /* A press on the panel's page reaches this window, and so closes the card, only if the frame does not take it. */
      [data-update-open] iframe{pointer-events:none}`;

export const UPDATE_MARKUP = `<span id="update" hidden><button id="update-button" type="button" aria-haspopup="dialog" aria-expanded="false" aria-controls="update-pop"><svg viewBox="0 0 24 24" aria-hidden="true"><path id="update-icon"/></svg><span id="update-dot"></span></button><div id="update-pop" role="dialog" aria-labelledby="update-title" hidden><p id="update-title"></p><p id="update-detail" role="status"></p><ul id="update-notes"></ul><div id="update-store" hidden><p id="update-prerelease"></p><a id="update-store-link"></a></div><div id="update-actions"><a id="update-link" target="_blank" rel="noopener"></a><a id="update-discuss" target="_blank" rel="noopener"></a><button id="update-action" class="pbtn primary" type="button"></button></div><div id="update-confirm" hidden><button id="update-cancel" class="pbtn" type="button"></button><button id="update-restart" class="pbtn primary" type="button"></button></div></div></span>`;

const version = value => typeof value === 'string' && VERSION.test(value) ? value : null;
// A store may show a release tag with its leading v (v1.0.4) where the manifest says 1.0.4.
const bare = value => typeof value === 'string' ? value.replace(/^v(?=\d)/, '') : value;
const build = value => Number.isSafeInteger(value) && value >= 0 ? value : null;

// What the integration pushed as an `integration` event's `pending`; anything malformed reads as none.
export function parsePending(value) {
  if (!value || typeof value !== 'object') return null;
  const pending = {
    loadedVersion: version(value.loaded_version), loadedBuild: build(value.loaded_build),
    installedVersion: version(value.installed_version), installedBuild: build(value.installed_build),
  };
  return Object.values(pending).every(part => part !== null) ? pending : null;
}

// The store update entities that could be Panel Assistant's: an update entity of Marketplace or HACS.
export function storeCandidates(hass) {
  return Object.entries(hass?.entities ?? {})
    .filter(([entityId, entry]) => entityId.startsWith('update.') && STORE_PLATFORMS.has(entry?.platform))
    .map(([entityId]) => entityId);
}

// Which candidate is ours: the one picturing panel_assistant. Read on every refresh, because a store
// entity's state can arrive after the entity list (just after a restart).
export function storeEntity(hass, candidates = storeCandidates(hass), platform) {
  for (const entityId of candidates) {
    if (platform && hass?.entities?.[entityId]?.platform !== platform) continue;
    const picture = hass?.states?.[entityId]?.attributes?.entity_picture;
    if (typeof picture === 'string' && OUR_PICTURE.test(picture)) return entityId;
  }
  return null;
}

// The release that entity offers, or null: nothing newer, a disabled entity, a store that cannot be
// reached, or a store whose record of the installed version is not the version running. That last
// one is a build copied in outside the store, where the store's offer could be older than what runs.
export function storeUpdate(hass, entityId, running) {
  const state = entityId ? hass?.states?.[entityId] : null;
  if (state?.state !== 'on') return null;
  const attributes = state.attributes ?? {};
  const latest = version(attributes.latest_version);
  const installed = version(attributes.installed_version);
  if (!latest || !installed || bare(installed) !== bare(running)) return null;
  const releaseUrl = typeof attributes.release_url === 'string' && /^https:\/\//.test(attributes.release_url) ? attributes.release_url : null;
  return { entityId, latest, installed, releaseUrl, installing: Boolean(attributes.in_progress) };
}

// A build waiting for a restart comes first: it is already installed, and it is what a store install
// leads to as well.
export function indicatorState(pending, update) {
  if (pending) return { kind: 'restart', ...pending };
  if (update) return { kind: 'update', ...update };
  return null;
}

// Release notes are the store's Markdown from GitHub: a few plain lines of it, never markup.
export function notesExcerpt(markdown) {
  if (typeof markdown !== 'string') return [];
  const lines = [];
  for (const raw of markdown.split('\n')) {
    const line = raw.trim();
    if (!line || line.startsWith('#') || line.startsWith('<') || /^[-*_]{3,}$/.test(line)) continue;
    const text = line.replace(/^[-*+]\s+|^\d+\.\s+/, '')
      .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
      .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/[*_`]/g, '')
      .trim();
    if (!text) continue;
    lines.push(text.length > NOTE_LENGTH ? `${text.slice(0, NOTE_LENGTH - 1)}…` : text);
    if (lines.length === NOTE_LINES) break;
  }
  return lines;
}

const label = (language, v, b) => formatFrontendMessage(frontendMessages('sidebar', language).versionLabel, { version: v, build: b });

export class UpdateIndicator {
  #root; #host; #hass; #running;
  // The store entity is looked for again only when Home Assistant's entity list changes.
  #entities; #candidates = [];
  #pending = null; #prerelease = null; #state = null; #drawn = ''; #open = false; #pinned = false; #notes = new Map();
  // A restart was confirmed here: not offered again until it is refused or Home Assistant is back.
  #restarting = false;

  constructor(root, { host, hass, running, navigate }) {
    this.#root = root; this.#host = host; this.#hass = hass; this.#running = running;
    const $ = id => root.querySelector(`#${id}`);
    const box = $('update');
    const button = $('update-button');
    box.addEventListener('mouseenter', () => this.#show(true));
    box.addEventListener('mouseleave', () => { if (!this.#pinned) this.#show(false); });
    // Focus alone never opens it: focus coming back from Home Assistant's update dialog would.
    // Focus moving to something else closes it. Focus with nowhere to go (a press on the page, a hidden
    // button) does not: the outside press handles the first, and the card moves focus itself first.
    box.addEventListener('focusout', event => { if (event.relatedTarget && !box.contains?.(event.relatedTarget)) { this.#pinned = false; this.#show(false); } });
    button.addEventListener('click', () => {
      this.#pinned = !(this.#open && this.#pinned);
      this.#show(this.#pinned);
    });
    box.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || !this.#open) return;
      this.#pinned = false;
      this.#show(false);
      button.focus?.();
    });
    $('update-store-link').addEventListener('click', event => {
      const path = event.currentTarget.getAttribute('href');
      if (!path || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      this.close();
      navigate(path);
    });
    $('update-action').addEventListener('click', () => this.#act());
    $('update-cancel').addEventListener('click', () => { this.#confirming(false); $('update-action').focus?.(); });
    $('update-restart').addEventListener('click', () => {
      this.#restarting = true;
      this.#confirming(false);
      button.focus?.();
      Promise.resolve().then(() => this.#hass().callService('homeassistant', 'restart')).catch(error => {
        this.#restarting = false;
        this.#pinned = true;
        this.#show(true);
        this.#confirming(false);
        const detail = $('update-detail');
        detail.textContent = formatFrontendMessage(this.#messages().updateRestartFailed, { error: String(error?.message ?? error ?? '') });
        detail.hidden = false;
      });
    });
  }

  // A press anywhere outside the indicator closes its card (a phone has no hover to leave).
  #outside = event => { if (!event.composedPath?.().includes(this.#root.querySelector('#update'))) { this.#pinned = false; this.#show(false); } };

  #messages() { return frontendMessages('updateIndicator', this.#hass()?.language); }
  #language() { return this.#hass()?.language; }

  // Closes the card, as when the sidebar leaves the page.
  close() { this.#pinned = false; this.#show(false); }

  // An integration event contains both the pending restart and the store setting.
  setIntegrationStatus(event) {
    if (!event) this.#restarting = false;
    this.#pending = parsePending(event?.pending);
    const prerelease = event?.store_prerelease;
    this.#prerelease = ['on', 'off', 'unknown', 'disabled'].includes(prerelease?.state) ? prerelease : null;
    this.refresh();
    this.#renderStore(this.#messages());
  }

  refresh() {
    const hass = this.#hass();
    if (hass?.entities !== this.#entities) { this.#entities = hass?.entities; this.#candidates = storeCandidates(hass); }
    const entityId = storeEntity(hass, this.#candidates, this.#prerelease?.store);
    const state = indicatorState(this.#pending, storeUpdate(hass, entityId, this.#running()))
      ?? (this.#prerelease ? { kind: 'status' } : null);
    const drawn = JSON.stringify([state, this.#language()]);
    const same = drawn === this.#drawn;
    this.#state = state;
    this.#drawn = drawn;
    const $ = id => this.#root.querySelector(`#${id}`);
    $('update').hidden = state === null;
    if (state === null) { this.#pinned = false; this.#show(false); this.#drawn = ''; return; }
    if (same) return;
    const messages = this.#messages();
    const title = state.kind === 'restart' ? messages.updateRestartTitle
      : state.kind === 'status' ? messages.updateStatus
      : formatFrontendMessage(state.installing ? messages.updateInstalling : messages.updateAvailable, { version: state.latest });
    const button = $('update-button');
    button.setAttribute('aria-label', title);
    $('update-icon').setAttribute('d', state.kind === 'restart' ? ICONS.restart : ICONS.update);
    $('update-dot').hidden = state.kind !== 'update';
    this.#fill(state, messages, title);
  }

  #fill(state, messages, title) {
    const $ = id => this.#root.querySelector(`#${id}`);
    $('update-title').textContent = title;
    const link = $('update-link');
    link.textContent = messages.updateNotes;
    link.hidden = state.kind !== 'update' || !state.releaseUrl;
    if (!link.hidden) link.setAttribute('href', state.releaseUrl); else link.removeAttribute('href');
    const discuss = $('update-discuss');
    discuss.textContent = messages.updateDiscuss;
    discuss.hidden = state.kind !== 'update';
    if (discuss.hidden) discuss.removeAttribute('href');
    else discuss.setAttribute('href', `https://panel-assistant.io/go/discuss?v=${encodeURIComponent(state.latest.replace(/^v/i, ''))}`);
    const action = $('update-action');
    action.textContent = state.kind === 'restart' ? messages.updateRestart : messages.updateInstall;
    action.hidden = state.kind === 'status' || (state.kind === 'update' && state.installing);
    $('update-cancel').textContent = messages.updateCancel;
    $('update-restart').textContent = messages.updateRestartNow;
    this.#confirming(false);
    this.#renderStore(messages);
    this.#renderNotes();
  }

  #renderStore(messages) {
    const $ = id => this.#root.querySelector(`#${id}`);
    const { state, url } = this.#prerelease ?? {};
    $('update-store').hidden = !state || !$('update-confirm').hidden;
    $('update-prerelease').textContent = ({
      on: messages.updatePrereleaseOn, off: messages.updatePrereleaseOff, unknown: messages.updatePrereleaseUnknown,
      disabled: messages.updatePrereleaseDisabled,
    })[state] ?? '';
    const link = $('update-store-link');
    link.textContent = state === 'disabled' ? messages.updateOpenHacsDevice : messages.updateOpenStore;
    // The destination is a local Home Assistant route supplied by the integration.
    link.hidden = typeof url !== 'string' || !/^\/(?!\/)[^\\\s]*$/.test(url);
    if (link.hidden) link.removeAttribute('href'); else link.setAttribute('href', url);
  }

  #renderNotes() {
    const list = this.#root.querySelector('#update-notes');
    const state = this.#state;
    const lines = state?.kind === 'update' ? this.#notes.get(`${state.entityId} ${state.latest}`) ?? [] : [];
    list.replaceChildren(...lines.map(text => {
      const item = document.createElement('li');
      item.textContent = text;
      return item;
    }));
    list.hidden = lines.length === 0;
  }

  // Notes are asked for when the card first opens for a release, never on a state change.
  #loadNotes() {
    const state = this.#state;
    if (state?.kind !== 'update') return;
    const key = `${state.entityId} ${state.latest}`;
    if (this.#notes.has(key)) return;
    this.#notes.set(key, []);
    Promise.resolve()
      .then(() => this.#hass()?.callWS?.({ type: 'update/release_notes', entity_id: state.entityId }))
      // Core 2026.12 answers {release_notes, messages}; earlier Cores answer the Markdown alone.
      .then(result => {
        const markdown = typeof result === 'string' ? result : result?.release_notes;
        this.#notes.set(key, notesExcerpt(markdown));
        this.#renderNotes();
      })
      .catch(() => { this.#notes.delete(key); });
  }

  #show(open) {
    const $ = id => this.#root.querySelector(`#${id}`);
    const was = this.#open;
    this.#open = open && this.#state !== null;
    if (this.#open !== was) {
      if (this.#open) window.addEventListener('pointerdown', this.#outside, true);
      else window.removeEventListener('pointerdown', this.#outside, true);
    }
    $('update-pop').hidden = !this.#open;
    // An attribute, not :has(): WebKit does not apply a :has() rule when the card opens.
    if (this.#open) $('root').setAttribute('data-update-open', ''); else $('root').removeAttribute('data-update-open');
    $('update-button').setAttribute('aria-expanded', String(this.#open));
    if (!this.#open) this.#confirming(false);
    else this.#loadNotes();
  }

  // The line under the title, or the restart question while it is asked.
  #confirming(on) {
    const $ = id => this.#root.querySelector(`#${id}`);
    $('update-confirm').hidden = !on;
    $('update-actions').hidden = on || this.#restarting || this.#state?.kind === 'status';
    $('update-store').hidden = on || !this.#prerelease;
    const state = this.#state;
    const messages = this.#messages();
    const language = this.#language();
    const detail = on ? messages.updateRestartConfirm
      : this.#restarting ? messages.updateRestarting
      : state?.kind === 'restart' ? formatFrontendMessage(messages.updateRestartDetail, {
        installed: label(language, state.installedVersion, state.installedBuild),
        loaded: label(language, state.loadedVersion, state.loadedBuild) })
      : state?.installed ? formatFrontendMessage(messages.updateCurrent, { version: state.installed }) : '';
    $('update-detail').textContent = detail;
    $('update-detail').hidden = !detail;
  }

  #act() {
    const state = this.#state;
    if (state?.kind === 'restart') {
      this.#pinned = true;
      this.#confirming(true);
      // The pressed button is hidden now; its focus goes to the question's answer, not the page.
      this.#root.querySelector('#update-restart').focus?.();
      return;
    }
    if (state?.kind !== 'update') return;
    // Home Assistant's own update dialog for the store's entity: its notes, backup choice and progress.
    this.#pinned = false;
    this.#show(false);
    this.#host.dispatchEvent(new CustomEvent('hass-more-info', { bubbles: true, composed: true, detail: { entityId: state.entityId } }));
  }
}
