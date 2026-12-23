// What Panel Assistant last knew of the connection to an unreachable panel: read from the panel list, and shown
// under the failure with the age of the last answer counting up.
import { frontendLocale, formatFrontendMessage } from './frontend-localization.mjs';

const CONNECTION_OUTCOMES = new Map([
  ['timeout', 'connectionTimeout'], ['refused', 'connectionRefused'],
  ['tls', 'connectionTls'], ['dns', 'connectionDns'], ['invalid', 'connectionInvalid'],
  ['identity', 'connectionIdentity'], ['failed', 'connectionFailed'], ['answered', 'connectionAnswered'],
]);

function parseAttempt(attempt) {
  return typeof attempt?.address === 'string' && attempt.address.length > 0 &&
    attempt.address.length <= 512 && CONNECTION_OUTCOMES.has(attempt.outcome)
    ? { address: attempt.address, outcome: attempt.outcome } : null;
}

export function parseConnection(value) {
  if (typeof value?.live_session !== 'boolean') return undefined;
  return {
    live_session: value.live_session,
    last_success: typeof value.last_success === 'string' && Number.isFinite(Date.parse(value.last_success))
      ? value.last_success : null,
    attempt: parseAttempt(value.attempt),
    recovery: Array.isArray(value.recovery) ? value.recovery.slice(0, 8).map(parseAttempt).filter(Boolean) : [],
  };
}

function pollAge(time, messages, language) {
  const seconds = Math.max(0, Math.floor((Date.now() - time) / 1000));
  const [size, key] = [[86400, 'connectionDays'], [3600, 'connectionHours'],
    [60, 'connectionMinutes'], [1, 'connectionSeconds']].find(([size]) => seconds >= size)
    ?? [1, 'connectionSeconds'];
  const count = new Intl.NumberFormat(frontendLocale(language)).format(Math.floor(seconds / size));
  return formatFrontendMessage(messages[key], { count });
}

export class ConnectionDetails {
  #root; #connected; #age = null;

  // connected(): whether the sidebar is on the page, so the age keeps counting.
  constructor(root, connected) {
    this.#root = root;
    this.#connected = connected;
  }

  stop() { clearTimeout(this.#age); }

  show(evidence, messages, language) {
    this.stop();
    const root = this.#root;
    root.querySelector('#connection-details').hidden = !evidence;
    if (!evidence) return;
    const { last_success: lastSuccess, live_session: live, attempt, recovery } = evidence;
    const poll = root.querySelector('#connection-poll');
    poll.textContent = messages.connectionNoPoll;
    if (lastSuccess) {
      const time = Date.parse(lastSuccess);
      const date = new Intl.DateTimeFormat(frontendLocale(language), { dateStyle: 'medium', timeStyle: 'short' }).format(time);
      const showAge = () => {
        poll.textContent = formatFrontendMessage(messages.connectionPoll, { time: date, age: pollAge(time, messages, language) });
        if (this.#connected()) this.#age = setTimeout(showAge, 1000);
      };
      showAge();
    }
    root.querySelector('#connection-session').textContent = live ? messages.connectionSessionUp : messages.connectionSessionDown;
    const describe = ({ address, outcome }) =>
      formatFrontendMessage(messages.connectionAttempt, { address, outcome: messages[CONNECTION_OUTCOMES.get(outcome)] });
    const direct = root.querySelector('#connection-attempt');
    direct.textContent = attempt ? describe(attempt) : messages.connectionNoAttempt;
    for (const row of root.querySelectorAll('.connection-alternate')) row.remove();
    for (const alternate of recovery) {
      const row = document.createElement('li');
      row.className = 'connection-alternate';
      row.textContent = describe(alternate);
      direct.parentNode.append(row);
    }
  }
}
