// The dot on a narrow screen's menu button while Home Assistant holds a notification, as its own sidebar shows.
// The panel list's subscription says when they change: it is kept live, where one of the dot's own could be ended by
// its number without a word (see subscription_end.py).
export class NotificationDot {
  #dot; #changed; #asked = 0;

  constructor(dot, changed) { this.#dot = dot; this.#changed = changed; }

  // Asks `hass` whether it holds a notification; without one the dot is hidden.
  read(hass) {
    const asked = ++this.#asked;
    if (!hass) { this.#show(false); return; }
    hass.callWS({ type: 'persistent_notification/get' })
      .then(held => { if (asked === this.#asked) this.#show(held.length > 0); })
      .catch(() => { /* The next change or list asks again. */ });
  }

  #show(waiting) {
    this.#dot.hidden = !waiting;
    this.#changed();
  }
}
