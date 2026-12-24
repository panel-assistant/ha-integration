// The dot on a narrow screen's menu button while Home Assistant holds a notification, as its own sidebar shows.
const NOTIFICATION_EVENTS = new Set(['current', 'added', 'updated', 'removed']);

export class NotificationDot {
  #dot; #changed; #alerts = null;

  constructor(dot, changed) { this.#dot = dot; this.#changed = changed; }

  // Follows the notifications of this connection; none hides the dot.
  follow(connection) {
    const alerts = this.#alerts;
    if (alerts?.connection === connection) return;
    if (alerts) {
      this.#alerts = null;
      alerts.unsubscribe?.then(unsubscribe => unsubscribe()).catch(() => {});
      this.#dot.hidden = true;
      this.#changed();
    }
    if (!connection?.subscribeMessage) return;
    const next = { connection, notifications: {}, unsubscribe: null };
    this.#alerts = next;
    next.unsubscribe = Promise.resolve()
      .then(() => connection.subscribeMessage(event => this.#on(next, event), { type: 'persistent_notification/subscribe' }));
    next.unsubscribe.catch(() => {});
  }

  #on(alerts, event) {
    if (this.#alerts !== alerts || !NOTIFICATION_EVENTS.has(event?.type) || !event.notifications || typeof event.notifications !== 'object') return;
    // `current` is the server's whole snapshot (also after a reconnect resubscribes), so it replaces what is held.
    if (event.type === 'current') alerts.notifications = { ...event.notifications };
    else if (event.type === 'removed') for (const id of Object.keys(event.notifications)) delete alerts.notifications[id];
    else alerts.notifications = { ...alerts.notifications, ...event.notifications };
    this.#dot.hidden = Object.keys(alerts.notifications).length === 0;
    this.#changed();
  }
}
