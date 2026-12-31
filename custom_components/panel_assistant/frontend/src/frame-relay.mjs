// Carries requests between the panel's page in the sidebar's frame and panel_assistant/ui: the page has no Home
// Assistant connection of its own, so its calls, subscriptions and sign-in windows go through here.
export const RELAY_TYPE = 'panel-assistant-ui';

export class FrameRelay {
  #root; #host;
  // Relayed subscriptions by the page's command ID; a new generation drops late answers.
  #relays = new Map(); #generation = 0;
  // Set when the panel's session closed the relayed subscriptions: the page reopens them
  // once the list shows that session back.
  #closed = false;

  // host: hass() and entry(), the panel whose session is open, or null.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
  }

  // The frame's pages run with an opaque origin (the embed view's sandbox header), which no target origin
  // but '*' names; the message goes to this frame's own window only.
  post(message) {
    this.#root.querySelector('#frame').contentWindow?.postMessage(message, '*');
  }

  // Tells the page its subscriptions can be opened again, or that they are gone.
  opened() { this.post({ type: RELAY_TYPE, open: true }); }
  closed() { this.post({ type: RELAY_TYPE, closed: true }); }

  // A new panel list: a page whose subscriptions the panel's session closed opens them once a session is back. A
  // panel answering polls is reachable without one; a row leaves `connection` out while its session serves the sidebar.
  listed(panels) {
    const entryId = this.#host.entry();
    if (!this.#closed || !entryId || !panels.some(panel => panel.entry_id === entryId && panel.state === 'reachable' && panel.connection?.live_session !== false)) return;
    this.#closed = false;
    this.opened();
  }

  // Ends every relayed subscription; after a reconnect they are already gone and must not be ended.
  end(unsubscribe) {
    this.#generation++;
    this.#closed = false;
    const relays = [...this.#relays.values()];
    this.#relays.clear();
    if (unsubscribe) for (const relay of relays) relay.then(end => end()).catch(() => {});
  }

  // A request from the frame's page goes to panel_assistant/ui; its answer, and a subscription's
  // updates, go back to that frame only. Messages from anywhere else are ignored.
  take(event) {
    const source = this.#root.querySelector('#frame').contentWindow;
    const request = event.data?.frame;
    if (!source || event.data?.type !== RELAY_TYPE || !request || typeof request !== 'object') return;
    // A page the frame is leaving ends its subscriptions as it goes, and by the time they arrive the browser
    // names no source for them. Only those are taken from a gone page of the frame: they can end nothing but
    // this sidebar's own subscriptions, and left unread they would hold the panel's subscriptions until the
    // panel refuses new ones. The frame's sandboxed pages have the opaque origin "null".
    const leaving = event.source === null && event.origin === 'null' && request.op === 'unsubscribe';
    if (event.source !== source && !leaving) return;
    const generation = this.#generation;
    const answer = frame => { if (!leaving && generation === this.#generation) this.post({ type: RELAY_TYPE, frame }); };
    const failed = () => answer({ command_id: request.command_id, outcome: 'failed', code: 'failed' });
    const entryId = this.#host.entry();
    if (!entryId) { failed(); return; }
    const message = { type: 'panel_assistant/ui', entry_id: entryId, request };
    const connection = this.#host.hass().connection;
    if (request.op === 'unsubscribe') {
      const relay = this.#relays.get(request.args?.subscription);
      this.#relays.delete(request.args?.subscription);
      relay?.then(end => end()).catch(() => {});
      answer({ command_id: request.command_id, outcome: 'applied' });
    } else if (connection.connected === false) {
      // Home Assistant's connection may keep a request made while it is away and send it once it is back, when
      // nobody waits for the answer. The page subscribes again itself after closed() and opened().
      failed();
    } else if (request.op === 'subscribe') {
      const relay = Promise.resolve().then(() => connection.subscribeMessage(update => {
        if (update?.kind === 'ended') {
          // The last word on every end (see subscription_end.py). One not ended here was ended by its number: the
          // page can only close and open them all.
          if (this.#relays.get(request.command_id) !== relay) return;
          this.#relays.delete(request.command_id);
          this.end(true);
          this.closed();
          this.opened();
        } else if (update?.closed === true) {
          this.#relays.delete(request.command_id);
          if (generation !== this.#generation) return;
          this.#closed = true;
          this.closed();
        } else answer(update);
      }, message, { resubscribe: false }));
      this.#relays.set(request.command_id, relay);
      relay.catch(() => { if (this.#relays.get(request.command_id) === relay) this.#relays.delete(request.command_id); failed(); });
    } else {
      // Reserve sign-in during the frame's click, before the asynchronous panel answer. The
      // opaque frame cannot detach an escaped popup's opener; its same-origin parent can.
      let signInWindow = null;
      if (request.op === 'ha.oauth.start') {
        try {
          signInWindow = window.open('', '_blank');
          if (signInWindow) signInWindow.opener = null;
        } catch {
          signInWindow?.close();
          signInWindow = null;
        }
      }
      Promise.resolve().then(() => this.#host.hass().callWS(message)).then(reply => {
        if (signInWindow && !signInWindow.closed) {
          let url;
          try { url = new URL(reply?.result?.authorization_url); } catch { /* A failed start has no destination. */ }
          // The page is supplied by the panel: a script URL must never execute in this blank HA tab.
          if (generation === this.#generation && reply?.outcome === 'applied' && ['http:', 'https:'].includes(url?.protocol)) {
            signInWindow.location.replace(url.href);
          } else signInWindow.close();
        }
        answer(reply);
      }, () => { signInWindow?.close(); failed(); });
    }
  }
}
