import test from 'node:test';
import assert from 'node:assert/strict';
import { createInstallController } from '../src/install-controller.mjs';
import { errorView } from '../src/install-view.mjs';
import { openJobStore } from '../src/job-store.mjs';
import { verifyReleaseBundle } from '../src/release-verifier.mjs';
import { FRONTEND_TRANSLATIONS } from '../src/translations/index.mjs';
import { buildTag, bundle, document, release } from './signed-feed.mjs';

// The smallest IndexedDB the job store needs: one object store, asynchronous
// request callbacks and a completing transaction. It does not roll back.
function fakeIndexedDB() {
  const rows = new Map();
  let created = false;
  const later = callback => setTimeout(callback, 0);
  const db = {
    objectStoreNames: { get length() { return created ? 1 : 0; }, contains: name => created && name === 'jobs' },
    createObjectStore() { created = true; },
    close() {},
    transaction() {
      let pending = 0, aborted = false;
      const tx = { abort() { aborted = true; later(() => tx.onabort?.()); } };
      const request = operation => {
        const req = {};
        pending++;
        later(() => {
          if (aborted) return;
          try { req.result = operation(); } catch (error) {
            req.error = error; pending--; req.onerror?.({ preventDefault() {} }); return;
          }
          pending--;
          req.onsuccess?.();
          later(() => { if (!aborted && pending === 0) tx.oncomplete?.(); });
        });
        return req;
      };
      tx.objectStore = () => ({
        get: key => request(() => rows.get(key)),
        count: key => request(() => (rows.has(key) ? 1 : 0)),
        add: (value, key) => request(() => {
          if (rows.has(key)) throw Object.assign(new Error('exists'), { name: 'ConstraintError' });
          rows.set(key, value);
        }),
        put: (value, key) => request(() => { rows.set(key, value); }),
        delete: key => request(() => { rows.delete(key); }),
      });
      return tx;
    },
  };
  return { rows, open() {
    const req = {};
    later(() => { req.result = db; if (!created) req.onupgradeneeded?.(); req.onsuccess?.(); });
    return req;
  } };
}

// Finished jobs exactly as the job store of integration 0.9.0 saved them, one
// for a release of the old app and one for a release of the current app.
const DEVICE_KEY = '50b2055016bf68fe0ceb22460cd3bba3ec85eafb191c93bc2722992fb9d9e716';
const OLD_APP_JOB = '{"schema":1,"id":"8a3c041dcd4096326160c1ebf207da5c","deviceKey":"50b2055016bf68fe0ceb22460cd3bba3ec85eafb191c93bc2722992fb9d9e716","revision":6,"phase":"healthy","target":{"model":"Test panel","serial":"serial","primaryAbi":"arm64-v8a","androidSdk":33,"rootMode":"rootless","usbVendorId":1,"usbProductId":2,"usbSerial":"usb"},"artifact":{"apkName":"ha-paneld-v0.9.7-manual-setup-required.apk","apkSha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","apkSize":4096,"databaseCompatibility":"hapaneld-db:v1:ha-paneld.db:11:14","launchComponent":"io.github.maxlyth.hapaneld/.MainActivity","minSdk":26,"packageId":"io.github.maxlyth.hapaneld","releaseTag":"v0.9.7","schema":"io.github.maxlyth.hapaneld.install.v1","signerCertificateSha256":"ac6193307fb0b70113aae205d7549406f96e063bc5491b67b1d5694a34b0e339","supportedAbis":["arm64-v8a","armeabi-v7a"],"versionCode":780,"versionName":"0.9.7"}}';
const CURRENT_APP_JOB = '{"schema":1,"id":"b223621cf2f3f90d6420616c3d171437","deviceKey":"50b2055016bf68fe0ceb22460cd3bba3ec85eafb191c93bc2722992fb9d9e716","revision":6,"phase":"healthy","target":{"model":"Test panel","serial":"serial","primaryAbi":"arm64-v8a","androidSdk":33,"rootMode":"rootless","usbVendorId":1,"usbProductId":2,"usbSerial":"usb"},"artifact":{"apkName":"panel-assistant-v0.9.9-manual-setup-required.apk","apkSha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","apkSize":4096,"databaseCompatibility":"hapaneld-db:v1:ha-paneld.db:11:14","launchComponent":"io.panelassistant.android/io.github.maxlyth.hapaneld.MainActivity","minSdk":26,"packageId":"io.panelassistant.android","releaseTag":"v0.9.9","schema":"io.github.maxlyth.hapaneld.install.v1","signerCertificateSha256":"ac6193307fb0b70113aae205d7549406f96e063bc5491b67b1d5694a34b0e339","supportedAbis":["arm64-v8a","armeabi-v7a"],"versionCode":1115,"versionName":"0.9.9"}}';

const target = { model: 'Test panel', serial: 'serial', primaryAbi: 'arm64-v8a', androidSdk: 33,
  rootMode: 'rootless', usbVendorId: 1, usbProductId: 2, usbSerial: 'usb' };
const { descriptor } = await verifyReleaseBundle(await bundle(await document()),
  { expectedRcTag: buildTag(772) }, release.publicKey);

// A panel with no app on it: the old one was uninstalled, or the panel reset.
function cleanPanel() {
  const state = { clean: true, staged: false, installed: false, healthy: false };
  return { state, ports: {
    authenticate: async () => ({ kind: 'authenticated-apk-bytes', descriptor }),
    inspect: async () => ({ target, ...state }),
    stage: async () => { state.staged = true; },
    install: async () => { state.clean = false; state.installed = true; },
    launch: async () => { state.healthy = true; },
    removeSetAside: async () => 'absent',
    commissionPermissions: async () => ({ permissionsVerified: true }),
  } };
}

// One opening of the installer window, from Connect through the Install press.
// Answers what the owner is left with: the installed release or the error text.
async function connectAndInstall(panel) {
  const store = await openJobStore();
  try {
    const controller = createInstallController({ store, ports: panel.ports,
      locks: { request: async (name, options, callback) => callback({}) } });
    await controller.preview(target);
    const { receipt } = await controller.install(true);
    return `installed ${receipt.artifact.releaseTag}`;
  } catch (error) {
    return FRONTEND_TRANSLATIONS.en.errors[errorView(error.code)];
  } finally { store.close(); }
}

// The old app's signed feed builds were named by their number alone.
const oldFeedJob = JSON.parse(OLD_APP_JOB);
Object.assign(oldFeedJob.artifact, { releaseTag: 'build-780', apkName: `${'a'.repeat(64)}.apk` });

for (const [name, saved] of [['the current app', CURRENT_APP_JOB], ['the old app', OLD_APP_JOB],
  ['a feed build of the old app', JSON.stringify(oldFeedJob)],
  ['the old app, stopped halfway', OLD_APP_JOB.replace('"healthy"', '"staged"')]]) {
  test(`a panel this browser once USB-installed with ${name} can be USB-installed again`, async () => {
    const idb = fakeIndexedDB();
    globalThis.indexedDB = idb;
    try {
      (await openJobStore()).close();
      idb.rows.set(DEVICE_KEY, saved);
      const panel = cleanPanel();
      const shown = [await connectAndInstall(panel)];
      // Try again reloads the window over the same saved jobs.
      if (!panel.state.installed) shown.push(await connectAndInstall(panel));
      assert.deepEqual(shown, [`installed ${buildTag(772)}`]);
      assert.equal(JSON.parse(idb.rows.get(DEVICE_KEY)).artifact.releaseTag, buildTag(772),
        'the new job replaced the old one');
    } finally { delete globalThis.indexedDB; }
  });
}

test('no new job can be saved for the old app', async () => {
  const idb = fakeIndexedDB();
  globalThis.indexedDB = idb;
  try {
    const store = await openJobStore();
    for (const { artifact } of [JSON.parse(OLD_APP_JOB), oldFeedJob]) {
      await assert.rejects(store.create(target, artifact), { code: 'job_malformed' });
      await assert.rejects(store.adopt(target, artifact), { code: 'job_malformed' });
    }
    assert.equal(idb.rows.size, 0);
    store.close();
  } finally { delete globalThis.indexedDB; }
});
