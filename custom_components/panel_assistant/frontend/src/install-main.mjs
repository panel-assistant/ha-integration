import { Adb, AdbDaemonTransport } from '@yume-chan/adb';
import AdbWebCredentialStore from '@yume-chan/adb-credential-web';
import { AdbDaemonWebUsbDevice, AdbDaemonWebUsbDeviceManager } from '@yume-chan/adb-daemon-webusb';
import { boundedUsb } from './usb-bounds.mjs';
import { readUsbPanelIdentity } from './usb-health.mjs';
import { inspectSessionTarget } from './session-target.mjs';
import { openJobStore } from './job-store.mjs';
import { createUsbTransactionPorts } from './usb-transaction-ports.mjs';
import { createInstallController } from './install-controller.mjs';
import { installProgress, errorView } from './install-view.mjs';
import { frontendMessages, formatFrontendMessage, installerLocale } from './frontend-localization.mjs';
import { clearSavedWifi, handOverThenOpen, handoffOptions, receiveReleaseHandoff, requestPanelAssistantKey,
  requestSavedWifi, requestSetupHandover, requestWebViewAdmission, requestWebViewMirror, saveSavedWifi } from './release-handoff.mjs';
import { ensureNetworkAdb, panelAssistantKeyAuthenticator } from './panel-assistant-adb.mjs';
import { readSetupAddress } from './panel-address.mjs';
import { joinPanelWifiNetwork, openPanelWifiSettings, scanPanelWifiNetworks,
  supportsHiddenWifi, supportsInBrowserWifi, waitForPanelAddress } from './panel-wifi.mjs';
import { renderJourney } from './wizard-look.mjs';
import { keepFocus } from './keep-focus.mjs';
import { newNonce, parseSavedWifi } from './shared.mjs';
import { provisionUsbWebView } from './webview.mjs';

// A guided wizard for people who have never used a terminal. One step is on
// screen at a time; the single Install press is the consent for everything
// that follows, including granting the app its permissions. Every safety check
// below still runs, and technical detail only reaches "Details for support".

const element = id => document.getElementById(id);
const connect = element('connect');
const install = element('install');
let language = installerLocale();
let journeyStop = 1;
const bindings = new Map();
function bind(node, keys, group = 'installer', property = 'textContent') {
  const render = () => { const messages = frontendMessages(group, language); node[property] = keys.map(key => messages[key]).join(' '); };
  bindings.set(node, render);
  render();
}
function message(id, key, group = 'installer') { bind(element(id), [key], group); }
function formattedMessage(id, key, values = {}, group = 'installer') {
  const node = element(id);
  const render = () => { node.textContent = formatFrontendMessage(frontendMessages(group, language)[key], values); };
  bindings.set(node, render);
  render();
}
for (const node of document.querySelectorAll('[data-screen-message]')) bind(node, [node.dataset.screenMessage]);
for (const node of document.querySelectorAll('[data-screen-placeholder]')) bind(node, [node.dataset.screenPlaceholder], 'installer', 'placeholder');
function translatePage() {
  language = installerLocale();
  document.documentElement.lang = language;
  for (const render of bindings.values()) render();
  for (const node of document.querySelectorAll('[data-screen-aria]')) node.setAttribute('aria-label', frontendMessages('installer', language)[node.dataset.screenAria]);
  renderJourney(element('journey'), journeyStop, document, language);
  renderSupport();
}
window.addEventListener('languagechange', translatePage);
window.addEventListener('popstate', translatePage);

const STEPS = ['preparing', 'connect', 'checking', 'allow', 'confirm', 'progress', 'wifi', 'done', 'error'];
// A panel that trusts this computer, or never asks, answers within a moment.
// Only one still waiting after that is asking its owner to tap Allow.
const ALLOW_PROMPT_MS = 1500;
const manager = window.isSecureContext && navigator.usb
  ? new AdbDaemonWebUsbDeviceManager(boundedUsb(navigator.usb)) : undefined;
const supported = Boolean(manager && navigator.locks && globalThis.indexedDB);
let release, panelTarget, raw, adb, sessionAdb, store, controller, transactionPorts;
let handoff, handoffSettings, incomingAuthenticate, panelAssistantKey, chooseRenderer;
// Why the Home Assistant tab stopped, in words; any other code reads as a failed handoff.
const HOME_STOPPED = new Map([
  ['cancelled', ['handoffStopped', 'installer']],
  ['no_answer', ['handoffStopped', 'installer']],
  ['timeout', ['handoffNotReady', 'installer']],
  ['delivery_failed', ['handoffNotReady', 'installer']],
  ['invalid_response', ['handoffNotReady', 'installer']],
  ['unavailable', ['unavailable', 'haInstall']],
]);
let homeStop;
let anotherHomeAssistant = false;
let busy = false, quarantined = false, handoffFailed = false, causeShown = false;
let receipt = null;
let deadline;
let rejectStop;
const stopPromise = new Promise((_, reject) => { rejectStop = reject; });
void stopPromise.catch(() => {});

// Where each screen sits in the whole journey. Version was chosen in Home
// Assistant; Set up continues on the panel's own wizard. An error stays put.
const JOURNEY_STOP = Object.freeze({ preparing: 1, connect: 1, checking: 1, allow: 1, confirm: 2, progress: 2, wifi: 3, done: 3 });
keepFocus(document);
let place = null; // the step that last had the focus
document.addEventListener?.('focusin', event => { place = event.target.closest('.step'); });
function show(step) {
  for (const name of STEPS) element(`step-${name}`).hidden = name !== step;
  // The control just used went with its step: a keyboard or screen-reader user goes on from the new step's heading.
  if (place?.hidden && (document.activeElement === document.body || place.contains(document.activeElement))) {
    const heading = element(`step-${step}`).querySelector('h2');
    heading.tabIndex = -1;
    heading.focus();
  }
  if (Object.hasOwn(JOURNEY_STOP, step)) { journeyStop = JOURNEY_STOP[step]; renderJourney(element('journey'), journeyStop, document, language); }
}

// Support detail is collected, never shown unless the person opens it.
const supportLines = [];
const started = performance.now();
function support(label, value, template = null) {
  const at = ((performance.now() - started) / 1000).toFixed(1);
  supportLines.push({ label: label === 'Setup handover' ? 'setupHandover' : label, at, value, template });
  renderSupport();
}
function renderSupport() {
  const labels = frontendMessages('support', language);
  element('support-log').textContent = supportLines.map(({ label, at, value, template }) => {
    const text = template ? formatFrontendMessage(frontendMessages(template.group ?? 'installer', language)[template.messageKey], template.values ?? {})
      : typeof value === 'string' ? value : JSON.stringify(value, null, 2);
    return `${labels[label]} (+${at}s)\n${text}`;
  }).join('\n\n');
}

function progress(stepKey, percent) {
  message('activity', stepKey);
  element('progress-fill').style.width = `${percent}%`;
  element('step-progress').querySelector('.bar').setAttribute('aria-valuenow', String(percent));
}

// Close each acquired resource independently. Late chooser/authentication
// completions call this again, so resources acquired after cancellation close too.
function closeResources() {
  const closingAdb = adb, closingRaw = raw;
  for (const resource of [closingAdb, closingRaw]) {
    if (!resource) continue;
    let timer;
    void Promise.race([
      Promise.resolve().then(() => resource.close()),
      new Promise(resolve => { timer = setTimeout(resolve, 5000); }),
    ]).catch(() => {}).finally(() => clearTimeout(timer));
  }
  try { store?.close(); } catch { /* The connection is already closed. */ }
}

function hasLiveOpener() {
  const opener = window.opener;
  return Boolean(opener && !opener.closed);
}

// Any safety fault ends this connection. The saved job survives in this
// browser, so pressing Try again reconnects when Home Assistant still has
// the signed handoff.
function quarantine(key = 'installErrorConnection', group = 'errors') {
  // After success, closing our own USB connection (or the person unplugging)
  // releases quietly. An explicit handoff failure can also come from Retry
  // after a failed network reconnect already attempted to restart adbd.
  if (finished && key !== 'handoffFailure') { quarantined = true; closeResources(); return; }
  const terminalHandoff = key === 'handoffFailure' || !hasLiveOpener();
  const firstStop = !quarantined;
  if (firstStop) {
    quarantined = true;
    causeShown = key !== 'installErrorGeneric';
    clearTimeout(deadline);
    handoff?.cancel();
    rejectStop(new Error('session_closed'));
  }
  if (firstStop || (terminalHandoff && !handoffFailed)) {
    if (terminalHandoff) [key, group] = HOME_STOPPED.get(homeStop) ?? ['handoffFailure', 'installer'];
    if (terminalHandoff && homeStop) support('cause', homeStop);
    support('stopped', null, { messageKey: key, group });
    message('error-text', key, group);
    handoffFailed = terminalHandoff;
    if (handoffFailed) element('retry').hidden = true;
    show('error');
  }
  closeResources();
}

function ensureCurrent() {
  if (quarantined) throw new Error('session_closed');
  if (!incomingAuthenticate || !hasLiveOpener()) {
    quarantine('handoffFailure', 'installer');
    throw new Error('handoff_invalid');
  }
}

// Guard every command entry, including calls following an awaited observation.
// Resource cleanup uses the original Adb instance and remains allowed after stop.
function guardedAdb(value) {
  return new Proxy(value, {
    get(target, key) {
      const member = Reflect.get(target, key, target);
      return typeof member === 'function' ? (...args) => {
        ensureCurrent();
        return member.apply(target, args);
      } : member;
    },
  });
}

// A USB step that fails closes the session itself before its own rejection
// arrives, so every other pending step then reports session_closed. Keep the
// first real code: that is the one that explains what happened.
let firstFailure;
function failureCode(error) {
  return error instanceof AdbDaemonWebUsbDevice.DeviceBusyError
    ? 'usb_busy' : error?.code ?? error?.message;
}
function noteFailure(error) {
  // A handoff stop already tells the person to start again in Home Assistant.
  const code = failureCode(error);
  if (!handoffFailed && !firstFailure && code && code !== 'session_closed' && code !== 'handoff_cancelled') {
    firstFailure = code;
    support('cause', String(error?.code ?? error?.message ?? error));
    // Which check refused, when the step names it (the permission parsers do).
    if (typeof error.detail === 'string') support('failedCheck', error.detail);
    // A stop that already named its cause (the cable came out) is what happened.
    if (!causeShown) message('error-text', errorView(code), 'errors');
  }
  throw error;
}
function fail(error) {
  support('error', String(error?.code ?? error?.message ?? error));
  quarantine(errorView(firstFailure ?? failureCode(error)));
}

function releaseReady(verified) {
  release = verified;
  support('release', release.descriptor);
  show(supported ? 'connect' : 'error');
  if (!supported) message('error-text', 'unsupported');
}

// Starting again stays in this window: the Home Assistant tab hands a reloaded
// window the same verified release, and the saved job resumes where it stopped.
element('retry').addEventListener('click', () => {
  if (hasLiveOpener() && !homeStop) window.location.reload();
  else quarantine('handoffFailure', 'installer');
});
let leaving = false;
let finished = false;
window.addEventListener('pagehide', () => { if (!leaving) quarantine('pageClosed', 'installer'); });

connect.addEventListener('click', async () => {
  if (busy || !release || quarantined) return;
  busy = true;
  try {
    // requestDevice is invoked directly within this user gesture, never on load.
    const chosen = manager.requestDevice();
    await Promise.race([stopPromise, (async () => {
      const device = await chosen;
      if (device) raw = device.raw;
      if (quarantined) { closeResources(); return; }
      if (!device) { quarantine('noSelection', 'installer'); return; }
      ensureCurrent();
      show('checking');
      const connection = await device.connect();
      if (quarantined) { closeResources(); return; }
      ensureCurrent();
      // The owner's Allow approves Panel Assistant's own key, so Panel
      // Assistant can reach the panel over network ADB once the cable is out.
      // Without it (an older Home Assistant), this browser's own key is offered.
      const key = await panelAssistantKey;
      support('networkAdb', key ? 'panelAssistantKey' : 'browserKey');
      const asking = setTimeout(() => { if (!quarantined) show('allow'); }, ALLOW_PROMPT_MS);
      const transport = await AdbDaemonTransport.authenticate({
        serial: device.serial, connection,
        credentialStore: new AdbWebCredentialStore('ha-paneld-usb-installer'),
        ...(key ? { authenticators: [panelAssistantKeyAuthenticator(key)] } : {}),
        readTimeLimit: 10000,
      }).finally(() => clearTimeout(asking));
      adb = new Adb(transport);
      // Bound a silent cable only once the panel has allowed this computer.
      deadline = setTimeout(() => quarantine('connectionTimeout', 'installer'), 45000);
      if (quarantined) { closeResources(); return; }
      ensureCurrent();
      void adb.disconnected.then(() => quarantine('disconnected', 'installer'), fail);
      sessionAdb = guardedAdb(adb);
      show('checking');
      store = await openJobStore();
      if (quarantined) { closeResources(); return; }
      ensureCurrent();
      const target = await inspectSessionTarget(sessionAdb, release.descriptor, raw, ensureCurrent);
      ensureCurrent();
      panelTarget = target;
      support('panel', target);
      if (chooseRenderer) {
        clearTimeout(deadline);
        const identity = await readUsbPanelIdentity(sessionAdb, { ensureCurrent, quarantine }).catch(() => null);
        ensureCurrent();
        release = await chooseRenderer(sessionAdb, target, identity).catch(error => {
          if (error?.message === 'handoff_invalid') quarantine('handoffFailure', 'installer');
          throw error;
        });
        ensureCurrent();
        support('release', release.descriptor);
        deadline = setTimeout(() => quarantine('connectionTimeout', 'installer'), 45000);
      }
      const ports = createUsbTransactionPorts({
        adb: sessionAdb, usbDevice: raw, ensureCurrent,
        authenticate: async () => {
          ensureCurrent();
          const verified = await incomingAuthenticate().catch(error => {
            quarantine('handoffFailure', 'installer');
            throw error;
          });
          ensureCurrent();
          return verified;
        },
        // The step reports its own cause next; until then say nothing more specific.
        quarantine: () => quarantine('installErrorGeneric'),
        onInstallOnPanel() { progress('stepInstallOnPanel', 60); },
        onUploadProgress(sent, total) {
          if (sent >= total) {
            progress('stepFinishingCopy', 50);
            support('copied', null, { messageKey: 'copiedDetail', group: 'support', values: { bytes: total } });
          } else {
            progress('stepCopying', 10 + Math.floor((40 * sent) / total));
          }
        },
      });
      transactionPorts = ports;
      controller = createInstallController({ store, ports, ensureCurrent,
        onReceipt(value) {
          receipt = value;
          support('savedProgress', receipt);
          const { stepKey, percent } = installProgress(receipt);
          progress(stepKey, percent);
        },
        // Support detail only: a leftover copy is never the person's problem.
        onSetAside(value) { support('earlierCopy', value); },
        onStagedCopy(value) { support('stagedCopy', value); },
      });
      const preview = await controller.preview(target)
        .catch(error => (error?.code === 'target_installed' ? null : noteFailure(error)));
      ensureCurrent();
      if (!preview) { await reconnect(); return; }
      receipt = preview.receipt;
      support('savedProgress', receipt, receipt ? null : { messageKey: 'none', group: 'support' });
      // A job already under way resumes without asking again: the person
      // agreed to install when they started it.
      const confirmBody = [];
      // An unfinished attempt at another version was set aside rather than
      // refused. That is the person's own change of mind, so it is one
      // sentence on the step they were already on, not an error.
      if (preview.discarded) {
        support('setAside', preview.discarded);
        confirmBody.push('restartedDifferentVersion');
      }
      // The same build already on the panel is not an error: say so plainly,
      // and let the one press finish its setup.
      if (!receipt && preview.adopt) {
        support('alreadyInstalled', `${release.descriptor.versionName} (${release.descriptor.versionCode})`);
        bind(element('step-confirm').querySelector('h2'), ['alreadyInstalledHeading']);
        confirmBody.push('alreadyInstalledBody');
        bind(install, ['continueSetup']);
      } else {
        confirmBody.push('confirmBody');
      }
      bind(element('confirm-body'), confirmBody);
      if (receipt) await installAll(); else show('confirm');
    })().catch(error => { fail(error); throw error; })]);
  } catch (error) { fail(error); }
  finally { clearTimeout(deadline); busy = false; }
});

install.addEventListener('click', async () => {
  if (busy || !controller || quarantined) return;
  busy = true;
  try { await installAll(); } catch (error) { fail(error); } finally { busy = false; }
});

// The line shown once the engine step ends: "updated" only for a confirmed
// install, otherwise "left as it is"; a failure has its own Repair.
function webViewOutcomeKey(outcome) {
  return outcome === 'installed' ? 'stepWebViewUpdated' : 'stepWebViewKept';
}

function wifiSignalBars(rssi) {
  if (rssi >= -55) return '▂▄▆█';
  if (rssi >= -67) return '▂▄▆';
  if (rssi >= -78) return '▂▄';
  return '▂';
}

// In-browser Wi-Fi onboarding for Android 11+ panels over the open USB session.
// Passwords stay only in memory during the attempt (and in Home Assistant's
// admin-only storage once a join succeeds) — never in support details, logs,
// saved job progress, receipts or world-readable storage on the panel.
async function connectPanelWifiForm(initialResult, androidSdk) {
  const formAbort = new AbortController();
  const stopForm = () => formAbort.abort();
  void stopPromise.catch(stopForm);
  const formPane = element('wifi-form-pane');
  const panelPane = element('wifi-panel-pane');
  const form = element('wifi-form');
  const savedBar = element('wifi-saved-bar');
  const savedText = element('wifi-saved-text');
  const forgetBtn = element('wifi-forget');
  const networkSelect = element('wifi-network');
  const refreshBtn = element('wifi-refresh');
  const manualFields = element('wifi-manual-fields');
  const ssidInput = element('wifi-ssid');
  const securitySelect = element('wifi-security');
  const passwordRow = element('wifi-password-row');
  const passwordInput = element('wifi-password');
  const toggleBtn = element('wifi-toggle-password');
  const errorEl = element('wifi-error');
  const statusEl = element('wifi-form-status');
  const connectBtn = element('wifi-connect');
  const usePanelBtn = element('wifi-use-panel');
  const skipBtn = element('wifi-form-skip');
  const controls = [forgetBtn, networkSelect, refreshBtn, ssidInput, securitySelect, passwordInput, toggleBtn, connectBtn];

  let networks = [];
  let savedWifi = null;
  let savedSupported = false;
  let busyForm = false;
  let otherOption = null;

  const setDisabled = value => {
    for (const control of controls) control.disabled = value;
  };
  const showError = (key, values = {}) => {
    formattedMessage('wifi-error', key, values);
    errorEl.hidden = false;
  };
  const clearError = () => {
    bindings.delete(errorEl);
    errorEl.textContent = '';
    errorEl.hidden = true;
  };
  const showStatus = (key, values = {}) => {
    formattedMessage('wifi-form-status', key, values);
    statusEl.hidden = false;
  };
  const clearStatus = () => {
    bindings.delete(statusEl);
    statusEl.textContent = '';
    statusEl.hidden = true;
  };
  const renderSavedBar = () => {
    if (savedWifi) {
      formattedMessage('wifi-saved-text', 'wifiSavedBanner', { ssid: savedWifi.ssid });
      savedBar.hidden = false;
    } else {
      bindings.delete(savedText);
      savedText.textContent = '';
      savedBar.hidden = true;
    }
  };
  const currentChoice = () => {
    const val = networkSelect.value;
    if (typeof val === 'string' && val.startsWith('net:')) {
      const picked = networks[Number(val.slice(4))];
      if (picked) return { ssid: picked.ssid, security: picked.security, hidden: false };
    }
    return { ssid: (ssidInput.value ?? '').trim(), security: securitySelect.value || 'wpa2', hidden: true };
  };
  const matchesSavedWifi = choice => Boolean(
    savedWifi && choice.ssid === savedWifi.ssid && choice.security === savedWifi.security,
  );
  const syncFields = ({ prefillSaved = false } = {}) => {
    const isManual = networkSelect.value === '__other__';
    manualFields.hidden = !isManual;
    const choice = currentChoice();
    const needsPassword = choice.security === 'wpa2' || choice.security === 'wpa3';
    passwordRow.hidden = !needsPassword;
    if (!needsPassword) {
      passwordInput.value = '';
    } else if (prefillSaved && matchesSavedWifi(choice)) {
      passwordInput.value = savedWifi.password;
    }
  };
  const selectionSnapshot = () => {
    if (networkSelect.value === '__other__') {
      return { manual: true, ssid: (ssidInput.value ?? '').trim(), security: securitySelect.value || 'wpa2' };
    }
    const picked = typeof networkSelect.value === 'string' && networkSelect.value.startsWith('net:')
      ? networks[Number(networkSelect.value.slice(4))] : null;
    return picked ? { manual: false, ssid: picked.ssid, security: picked.security } : null;
  };
  const populateNetworks = ({ preferSaved = false, preserve = null } = {}) => {
    if (otherOption) bindings.delete(otherOption);
    const items = networks.map((net, index) => {
      const option = document.createElement('option');
      option.value = `net:${index}`;
      const lock = net.security === 'open' || net.security === 'owe' ? '' : ' 🔒';
      option.textContent = `${net.ssid}  ${wifiSignalBars(net.rssi)}${lock}`;
      return option;
    });
    otherOption = document.createElement('option');
    otherOption.value = '__other__';
    bind(otherOption, ['wifiOtherNetwork']);
    items.push(otherOption);
    networkSelect.replaceChildren(...items);
    if (preserve) {
      if (preserve.manual && (preserve.ssid || passwordInput.value)) {
        networkSelect.value = '__other__';
        syncFields({ prefillSaved: false });
        return;
      }
      if (!preserve.manual) {
        const keptIndex = networks.findIndex(net => net.ssid === preserve.ssid && net.security === preserve.security);
        if (keptIndex >= 0) {
          networkSelect.value = `net:${keptIndex}`;
          syncFields({ prefillSaved: false });
          return;
        }
      }
      passwordInput.value = '';
    }
    if (preferSaved && savedWifi) {
      const exactIndex = networks.findIndex(net => matchesSavedWifi(net));
      if (exactIndex >= 0) {
        networkSelect.value = `net:${exactIndex}`;
        syncFields({ prefillSaved: true });
        return;
      }
      const sameSsidIndex = networks.findIndex(net => net.ssid === savedWifi.ssid);
      if (sameSsidIndex >= 0) {
        networkSelect.value = `net:${sameSsidIndex}`;
        syncFields({ prefillSaved: false });
        return;
      }
      if (!preserve) {
        networkSelect.value = '__other__';
        ssidInput.value = savedWifi.ssid;
        securitySelect.value = savedWifi.security === 'owe' ? 'open' : savedWifi.security;
        syncFields({ prefillSaved: true });
        return;
      }
    }
    if (networks.length > 0) {
      networkSelect.value = 'net:0';
      syncFields({ prefillSaved: !preserve });
    } else {
      networkSelect.value = '__other__';
      syncFields({ prefillSaved: false });
    }
  };

  panelPane.hidden = true;
  formPane.hidden = false;
  clearError();
  renderSavedBar();
  showStatus('wifiScanning');
  setDisabled(true);
  show('wifi');

  let resolveDone;
  const donePromise = new Promise(resolve => { resolveDone = resolve; });
  const finishForm = result => {
    formAbort.abort();
    resolveDone(result);
  };

  const onNetworkChange = () => {
    clearError();
    const choice = currentChoice();
    if (matchesSavedWifi(choice)) {
      passwordInput.value = savedWifi.password;
    } else {
      passwordInput.value = '';
    }
    syncFields();
  };
  const onSecurityChange = () => {
    clearError();
    syncFields();
  };
  const onTogglePassword = () => {
    const showing = passwordInput.type === 'text';
    passwordInput.type = showing ? 'password' : 'text';
    bind(toggleBtn, [showing ? 'wifiShowPassword' : 'wifiHidePassword']);
  };
  const onRefresh = async () => {
    if (busyForm || quarantined || formAbort.signal.aborted) return;
    busyForm = true;
    clearError();
    showStatus('wifiScanning');
    setDisabled(true);
    try {
      const scan = await scanPanelWifiNetworks(sessionAdb, newNonce, {
        signal: formAbort.signal,
        androidSdk,
        port: transactionPorts.appPort(),
        ensureCurrent,
        quarantine,
      });
      if (formAbort.signal.aborted) return;
      ensureCurrent();
      if (!scan.ok) { finishForm({ fallback: true }); return; }
      const previous = selectionSnapshot();
      networks = scan.networks;
      support('wifiSettings', `scan:${networks.length}`);
      populateNetworks({ preferSaved: Boolean(savedWifi), preserve: previous });
      if (networks.length === 0) showStatus('wifiNoNetworksFound');
      else clearStatus();
    } catch (error) {
      if (!quarantined && !formAbort.signal.aborted) fail(error);
    } finally {
      busyForm = false;
      if (!formAbort.signal.aborted) setDisabled(false);
    }
  };
  const onForget = async () => {
    if (busyForm || quarantined || formAbort.signal.aborted || !savedWifi) return;
    busyForm = true;
    forgetBtn.disabled = true;
    try {
      const ok = await clearSavedWifi({ options: handoffSettings });
      if (formAbort.signal.aborted) return;
      if (ok) {
        passwordInput.value = '';
        savedWifi = null;
        renderSavedBar();
        support('wifiSettings', 'saved_cleared');
      }
    } finally {
      busyForm = false;
      if (!formAbort.signal.aborted) forgetBtn.disabled = false;
    }
  };
  const onUsePanel = () => finishForm({ fallback: true });
  const onSkip = () => finishForm({ skipped: true });
  const onSubmit = async event => {
    event?.preventDefault?.();
    if (busyForm || quarantined || formAbort.signal.aborted) return;
    clearError();
    const choice = currentChoice();
    if (!choice.ssid) {
      showError('wifiErrorNameRequired');
      ssidInput.focus?.();
      return;
    }
    if (choice.security === 'unsupported') {
      showError('wifiErrorUnsupported');
      return;
    }
    const password = choice.security === 'open' || choice.security === 'owe' ? '' : (passwordInput.value ?? '');
    if (!parseSavedWifi({ ssid: choice.ssid, security: choice.security, password })) {
      showError(choice.security === 'open' || choice.security === 'owe'
        ? 'wifiErrorNameRequired' : 'wifiErrorPasswordLength');
      passwordInput.focus?.();
      return;
    }
    // Android 12+ supports `-h` so manual entry joins both hidden and visible
    // networks; Android 11 joins manually typed broadcast networks without `-h`.
    const hidden = choice.hidden && supportsHiddenWifi(androidSdk);
    busyForm = true;
    setDisabled(true);
    showStatus('wifiConnecting', { ssid: choice.ssid });
    try {
      const joined = await joinPanelWifiNetwork(sessionAdb, newNonce, transactionPorts.appPort(), {
        ssid: choice.ssid,
        security: choice.security,
        password,
        hidden,
        androidSdk,
        ensureCurrent,
        quarantine,
        signal: formAbort.signal,
        isActive: () => !quarantined && !handoffFailed,
        onPhase: phase => {
          if (formAbort.signal.aborted) return;
          if (phase === 'waiting_address') showStatus('wifiWaitingAddress');
        },
      });
      if (formAbort.signal.aborted) return;
      ensureCurrent();
      if (joined.status === 'ready') {
        usePanelBtn.disabled = true;
        skipBtn.disabled = true;
        let persisted = false;
        const changed = !savedWifi || savedWifi.ssid !== choice.ssid ||
          savedWifi.security !== choice.security || savedWifi.password !== password;
        if (joined.wifiVerified === true && savedSupported && changed) {
          persisted = await Promise.race([
            stopPromise,
            saveSavedWifi({ options: handoffSettings, ssid: choice.ssid, security: choice.security, password }),
          ]);
          if (formAbort.signal.aborted) return;
        }
        support('wifiSettings', joined.wifiVerified === true
          ? (persisted ? 'joined_and_saved' : 'joined')
          : 'connected_other_network');
        finishForm({ addressResult: joined.addressResult });
        return;
      }
      if (joined.status === 'address_not_found') {
        support('wifiSettings', 'joined_no_ipv4');
        finishForm({ addressResult: joined.addressResult });
        return;
      }
      if (joined.status === 'wrong_password') {
        support('wifiSettings', 'wrong_password');
        passwordInput.value = '';
        clearStatus();
        showError('wifiErrorWrongPassword', { ssid: choice.ssid });
        passwordInput.focus?.();
        return;
      }
      if (joined.status === 'unsupported_security') {
        support('wifiSettings', 'unsupported_security');
        clearStatus();
        showError('wifiErrorUnsupported');
        return;
      }
      if (joined.status === 'unsupported') {
        finishForm({ fallback: true });
        return;
      }
      if (joined.status === 'failed') {
        support('wifiSettings', 'join_failed');
        clearStatus();
        showError('wifiErrorJoinFailed', { ssid: choice.ssid });
      }
    } catch (error) {
      if (!quarantined && !formAbort.signal.aborted) fail(error);
    } finally {
      busyForm = false;
      if (!formAbort.signal.aborted) setDisabled(false);
    }
  };

  networkSelect.addEventListener('change', onNetworkChange);
  securitySelect.addEventListener('change', onSecurityChange);
  toggleBtn.addEventListener('click', onTogglePassword);
  refreshBtn.addEventListener('click', onRefresh);
  forgetBtn.addEventListener('click', onForget);
  usePanelBtn.addEventListener('click', onUsePanel);
  skipBtn.addEventListener('click', onSkip);
  form.addEventListener('submit', onSubmit);

  try {
    const initialLoad = await Promise.race([
      stopPromise,
      donePromise,
      Promise.all([
        requestSavedWifi({ options: handoffSettings }),
        scanPanelWifiNetworks(sessionAdb, newNonce, {
          signal: formAbort.signal,
          androidSdk,
          port: transactionPorts.appPort(),
          ensureCurrent,
          quarantine,
        }),
      ]).then(([savedResult, scan]) => ({ initialReady: true, savedResult, scan })),
    ]);
    ensureCurrent();
    if (!initialLoad?.initialReady) return initialLoad;
    const { savedResult, scan } = initialLoad;
    if (!scan.ok) return { fallback: true };
    savedSupported = savedResult.supported;
    savedWifi = savedResult.saved;
    networks = scan.networks;
    support('wifiSettings', `scan:${networks.length}${savedWifi ? ':saved_loaded' : ''}`);
    renderSavedBar();
    populateNetworks({ preferSaved: Boolean(savedWifi) });
    if (networks.length === 0) showStatus('wifiNoNetworksFound');
    else clearStatus();
    setDisabled(false);
    return await Promise.race([stopPromise, donePromise]);
  } finally {
    formAbort.abort();
    passwordInput.value = '';
    passwordInput.type = 'password';
    bind(toggleBtn, ['wifiShowPassword']);
    ssidInput.value = '';
    clearError();
    clearStatus();
    bindings.delete(savedText);
    savedText.textContent = '';
    savedBar.hidden = true;
    if (otherOption) bindings.delete(otherOption);
    setDisabled(false);
    usePanelBtn.disabled = false;
    skipBtn.disabled = false;
    formPane.hidden = true;
    networkSelect.removeEventListener?.('change', onNetworkChange);
    securitySelect.removeEventListener?.('change', onSecurityChange);
    toggleBtn.removeEventListener?.('click', onTogglePassword);
    refreshBtn.removeEventListener?.('click', onRefresh);
    forgetBtn.removeEventListener?.('click', onForget);
    usePanelBtn.removeEventListener?.('click', onUsePanel);
    skipBtn.removeEventListener?.('click', onSkip);
    form.removeEventListener?.('submit', onSubmit);
  }
}

// Open Android's Wi-Fi settings on the panel over the open USB session, walk
// the owner through connecting there, and poll until the panel gets a private
// LAN address or the owner chooses to skip.
async function connectPanelWifiOnPanel(initialResult) {
  const abort = new AbortController();
  const stopWifi = () => abort.abort();
  void stopPromise.catch(stopWifi);
  const initialOpen = await Promise.race([
    stopPromise,
    openPanelWifiSettings(sessionAdb, newNonce, { signal: abort.signal }),
  ]);
  ensureCurrent();
  support('wifiSettings', initialOpen.opened ? initialOpen.action : 'unavailable');
  message('wifi-text', initialOpen.opened ? 'wifiOpenedBody' : 'wifiManualBody');
  element('wifi-form-pane').hidden = true;
  element('wifi-panel-pane').hidden = false;
  show('wifi');
  const openBtn = element('wifi-open');
  const skipBtn = element('wifi-skip');
  let reopening = false;
  const onOpen = async () => {
    if (reopening || quarantined || abort.signal.aborted) return;
    reopening = true;
    try {
      const outcome = await openPanelWifiSettings(sessionAdb, newNonce, { signal: abort.signal });
      if (abort.signal.aborted) return;
      ensureCurrent();
      support('wifiSettings', outcome.opened ? outcome.action : 'unavailable');
      message('wifi-text', outcome.opened ? 'wifiOpenedBody' : 'wifiManualBody');
    } catch (error) {
      if (!quarantined && !abort.signal.aborted) fail(error);
    } finally {
      reopening = false;
    }
  };
  let skipped = false;
  let latest = initialResult;
  const onSkip = () => { skipped = true; abort.abort(); };
  openBtn.addEventListener('click', onOpen);
  skipBtn.addEventListener('click', onSkip);
  try {
    const found = await Promise.race([
      stopPromise,
      waitForPanelAddress(sessionAdb, newNonce, transactionPorts.appPort(), {
        signal: abort.signal,
        isActive: () => !quarantined && !handoffFailed,
        onProbe: result => {
          if (result?.status === 'address_not_found' || result?.status === 'no_network') latest = result;
        },
      }),
    ]);
    ensureCurrent();
    show('progress');
    progress('stepOpening', 100);
    if (found) return found;
    if (skipped) support('wifiSettings', 'skipped');
    return latest;
  } finally {
    abort.abort();
    element('wifi-panel-pane').hidden = true;
    openBtn.removeEventListener?.('click', onOpen);
    skipBtn.removeEventListener?.('click', onSkip);
  }
}

async function connectPanelWifi(initialResult) {
  // This step waits on the owner or a silent panel, so no USB command may be due that would notice Home
  // Assistant's tab closing. A closed tab sends nothing: only looking finds it.
  const watch = setInterval(() => { if (!hasLiveOpener()) quarantine('handoffFailure', 'installer'); }, 1000);
  try {
    if (supportsInBrowserWifi(panelTarget?.androidSdk)) {
      const outcome = await connectPanelWifiForm(initialResult, panelTarget.androidSdk);
      ensureCurrent();
      if (outcome?.addressResult) {
        show('progress');
        progress('stepOpening', 100);
        return outcome.addressResult;
      }
      if (outcome?.skipped) {
        support('wifiSettings', 'skipped');
        show('progress');
        progress('stepOpening', 100);
        return initialResult;
      }
    }
    return await connectPanelWifiOnPanel(initialResult);
  } finally {
    clearInterval(watch);
  }
}

// The controller runs the whole install, permissions included, under the one
// consent; this screen only shows its progress and then hands over to the
// panel's own setup.
async function installAll() {
  clearTimeout(deadline);
  show('progress');
  const { stepKey, percent } = installProgress(receipt);
  progress(stepKey, percent);
  const installed = await Promise.race([stopPromise, controller.install(true).catch(noteFailure)]);
  ensureCurrent();
  support('permissions', installed.permissions);

  if (release.descriptor.renderer !== 'gecko') {
    progress('stepWebView', 95);
    const webView = await provisionUsbWebView(sessionAdb, `pa-usb-${installed.receipt.id}`,
      {
        ensureCurrent,
        quarantine,
        port: transactionPorts.appPort(),
        admit: (observation, identity) => requestWebViewAdmission({
          options: handoffSettings, observation, identity,
        }),
        mirror: (observation, identity) => requestWebViewMirror({
          options: handoffSettings, observation, identity,
        }),
      });
    support('webview', webView);
    progress(webViewOutcomeKey(webView), 97);
  }

  progress('stepOpening', 100);
  let addressResult = await readSetupAddress(sessionAdb, newNonce, transactionPorts.appPort());
  if (addressResult.status === 'no_network') {
    addressResult = await connectPanelWifi(addressResult);
    ensureCurrent();
  }
  const missingKey = addressResult.status === 'no_network' ? 'setupNoNetwork'
    : addressResult.status === 'probe_failed' ? 'setupProbeFailed' : 'setupMissing';
  support('setupAddress', addressResult.url,
    addressResult.url ? null : { messageKey: missingKey, group: 'support' });
  let display = null;
  await handOverThenOpen(addressResult.url, {
    handover: async address => {
      const outcome = await requestSetupHandover({ options: handoffSettings, address,
        onDisplay: value => { display = value; },
        onRegistration: () => { anotherHomeAssistant = true; } });
      return outcome;
    },
    support,
    beforeOpen: async () => {
      const result = await Promise.race([stopPromise,
        controller.completeSetup(display).catch(noteFailure)]);
      ensureCurrent();
      support('displaySizing', result);
      // Last, because adbd restarts to listen on the network and this USB
      // session ends with it: the install is finished by then.
      if (!installed.adopted) {
        support('networkAdb', await ensureNetworkAdb(sessionAdb, { beforeRestart: () => { finished = true; } }));
      }
    },
    open: url => finish(url, addressResult.status),
  });
}

// A panel that already runs the app gets nothing installed. Panel Assistant
// updates it over network ADB, and a panel it cannot reach (network ADB off
// after a restart or reset, or its key never allowed) has no other way back:
// the Allow just given trusted Panel Assistant's key, and this turns network
// ADB on. Panel Assistant then offers the update, with its own backup.
async function reconnect() {
  clearTimeout(deadline);
  support('alreadyInstalled', 'reconnect');
  const outcome = await ensureNetworkAdb(sessionAdb, { beforeRestart: () => { finished = true; } });
  if (handoffFailed) return;
  support('networkAdb', outcome);
  finished = true;
  if (outcome === 'failed') {
    if (!hasLiveOpener()) { quarantine('handoffFailure', 'installer'); return; }
    // The session may already be gone with adbd, so say it directly. Home
    // Assistant cannot reach this panel, so the way on is another attempt.
    message('error-text', 'installErrorConnection', 'errors');
    show('error');
    return;
  }
  bind(element('step-done').querySelector('h2'), ['reconnectedHeading']);
  message('done-text', 'reconnectedBody');
  show('done');
}

function finish(url, addressStatus = 'address_not_found') {
  if (handoffFailed) return;
  finished = true;
  show('done');
  const link = element('open-setup');
  if (!url) {
    message('done-text', addressStatus === 'no_network' ? 'doneNoWifi' : 'doneManual');
    return;
  }
  message('done-text', 'doneOpening');
  link.href = url;
  link.hidden = false;
  if (anotherHomeAssistant) {
    message('done-text', 'doneAnotherHomeAssistant');
    return;
  }
  // Same tab, so the panel's own wizard simply takes over. The visible button
  // stays in case this computer cannot reach the panel's network.
  setTimeout(() => {
    // Leaving on success is not a failure: release USB quietly, then go.
    leaving = true;
    closeResources();
    window.location.assign(url);
  }, 1200);
}

if (!supported) {
  message('error-text', 'unsupported');
  show('error');
  element('retry').hidden = true;
} else if (window.location.hash) {
  try {
    const options = handoffOptions(window.location.hash);
    handoffSettings = options;
    busy = true;
    const slow = setTimeout(() => { message('preparing-text', 'preparingSlow'); }, 15000);
    handoff = receiveReleaseHandoff({ options, onStop(code) { homeStop = code; } });
    void handoff.completion.then(({ release: verified, authenticate, chooseRenderer: choose }) => {
      if (quarantined) return;
      incomingAuthenticate = authenticate;
      chooseRenderer = choose;
      panelAssistantKey = requestPanelAssistantKey({ options });
      releaseReady(verified);
    }, () => {
      if (!quarantined) quarantine('handoffFailure', 'installer');
    }).finally(() => { clearTimeout(slow); busy = false; });
  } catch { quarantine('handoffFailure', 'installer'); busy = false; }
} else {
  quarantine('handoffFailure', 'installer');
}

translatePage();
