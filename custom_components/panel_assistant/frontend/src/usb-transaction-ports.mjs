import { inspectCleanTarget } from './clean-inspection.mjs';
import { buildPosture, parsePosture } from './posture.mjs';
import { readShell, rendererPanel } from './shell-session.mjs';
import { buildPathState, parsePathState, buildStagedObservation, parseStagedFile, parseStagedObservation,
  buildStagedPreparation, parseStagedPreparation } from './staging-contract.mjs';
import { uploadApk } from './usb-upload.mjs';
import { buildInstall, parseInstall, buildFilesInstall, parseFilesInstall, buildLaunch, parseLaunch, buildAppReady,
  parseAppReady } from './install-contract.mjs';
import { inspectInstalledApk } from './installed-observation.mjs';
import { readUsbHealth, readUsbHomeProof } from './usb-health.mjs';
import { buildPermissionRead, parsePermissionRead, buildPermissionGrant, parsePermissionGrant,
  buildPermissionVerification, parsePermissionVerification } from './permission-contract.mjs';
import { META_PORTAL_DEVICES, SHELLY_LAUNCHER, buildVendorSetup, parseVendorSetup, buildVendorDisplaySettlement,
  parseVendorDisplaySettlement } from './vendor-provisioning.mjs';
import { displaySizing, buildDisplaySizing, parseDisplaySizing } from './display-provisioning.mjs';
import { buildPrefixCleanup, parsePrefixCleanup, buildSetAsideRemoval,
  parseSetAsideRemoval } from './cleanup-contract.mjs';
import { TransactionError } from './transaction.mjs';
import { newNonce } from './shared.mjs';

const fail = code => { throw new TransactionError(code); };
// Fifteen minutes for the owner to reach the panel and tap; a miss is a retry.
const PANEL_TAP_CHECKS = 300;
const PANEL_TAP_PAUSE_MS = 3000;

// Internal composition for a single live connection. Caller owns verified file
// selection, confirmation, receipt creation and device-wide transaction lock.
// No USB discovery, network ADB activation, HA credentials or entry creation.
export function createUsbTransactionPorts({ adb, usbDevice, authenticate,
  ensureCurrent = () => {}, quarantine, onUploadProgress = () => {}, onInstallOnPanel = () => {},
  pause = () => new Promise(resolve => { setTimeout(resolve, PANEL_TAP_PAUSE_MS); }) }) {
  if (!adb || !usbDevice || typeof authenticate !== 'function' ||
      typeof ensureCurrent !== 'function' || typeof quarantine !== 'function') fail('invalid_request');
  let stopped = false;
  let authenticated;
  let uploadedJob;
  // The port the app was last found listening on; 8888 until then.
  let appPort = 8888;
  const stop = () => { stopped = true; quarantine(); };
  const guard = () => { if (stopped) fail('transaction_unavailable'); ensureCurrent(); };
  const binding = (receipt, release) => {
    guard();
    if (release !== authenticated || release?.kind !== 'authenticated-apk-bytes') fail('artifact_changed');
    if (receipt.target.usbVendorId !== usbDevice.vendorId || receipt.target.usbProductId !== usbDevice.productId ||
        receipt.target.usbSerial !== (usbDevice.serialNumber ?? '')) fail('target_changed');
  };
  const admission = async (receipt, release) => {
    binding(receipt, release);
    const current = await authenticate();
    if (current?.kind !== 'authenticated-apk-bytes' ||
        JSON.stringify(current.descriptor) !== JSON.stringify(release.descriptor)) fail('artifact_changed');
    binding(receipt, release);
  };
  const posture = async (receipt, release) => {
    binding(receipt, release);
    const n = newNonce();
    const observed = parsePosture(await readShell(adb, buildPosture(n)), n, receipt.target);
    binding(receipt, release);
    return { ...observed, usbVendorId: usbDevice.vendorId, usbProductId: usbDevice.productId,
      usbSerial: usbDevice.serialNumber ?? '' };
  };
  const clean = async (receipt, release) => {
    const result = await inspectCleanTarget(adb, release.descriptor, guard);
    for (const key of ['model', 'serial', 'primaryAbi', 'androidSdk', 'rootMode']) {
      if (result[key] !== receipt.target[key]) fail('target_changed');
    }
    binding(receipt, release);
  };
  // Establish exactly 0644 on this job's file before either check reads it.
  const prepare = async receipt => {
    const n = newNonce();
    parseStagedPreparation(await readShell(adb, buildStagedPreparation(n, receipt.id),
      { timeoutMs: 30000 }), n);
  };
  const staged = async (receipt, release) => {
    await prepare(receipt);
    const n = newNonce();
    return parseStagedObservation(await readShell(adb, buildStagedObservation(n, receipt.id),
      { timeoutMs: 30000 }), n, receipt.id, release.descriptor);
  };
  // What this job's own path holds: whole, partial or damaged.
  const held = async receipt => {
    await prepare(receipt);
    const n = newNonce();
    return parseStagedFile(await readShell(adb, buildStagedObservation(n, receipt.id),
      {timeoutMs: 30000}), n, receipt.id);
  };
  // This job's staged APK and what was noted beside it, only as just observed.
  const discard = async (receipt, release) => {
    const observation = await held(receipt);
    binding(receipt, release);
    const n = newNonce();
    parsePrefixCleanup(await readShell(adb, buildPrefixCleanup(n, receipt.id, observation),
      {timeoutMs: 30000}), n);
    binding(receipt, release);
  };
  const recovery = async (receipt, release) => {
    const target = await posture(receipt, release);
    await clean(receipt, release);
    const n = newNonce();
    const present = parsePathState(await readShell(adb, buildPathState(n, receipt.id)), n);
    if (present) await held(receipt);
    binding(receipt, release);
    return {target, clean: true, absent: !present, removable: present};
  };
  // For firmware that refuses every install over ADB: the owner installs the
  // staged APK from the panel's own Files app, and only the installed app's
  // bytes, equal to the signed release's, end the wait. The copy goes with the
  // staged APK once the app is healthy, and here when the hand-over fails.
  const installOnPanel = async (receipt, release) => {
    const abandon = async (code, detail) => {
      await discard(receipt, release);
      throw Object.assign(new TransactionError(code), { detail });
    };
    const n = newNonce();
    const { opened, detail } = parseFilesInstall(await readShell(adb,
      buildFilesInstall(n, receipt.id, release.descriptor.apkSha256), { timeoutMs: 180000 }), n);
    binding(receipt, release);
    if (!opened) await abandon('adb_install_blocked', detail);
    onInstallOnPanel();
    for (let checks = 0; !await inspectInstalledApk(adb, release.descriptor, guard); checks++) {
      if (checks === PANEL_TAP_CHECKS) await abandon('panel_tap_missing');
      await pause();
      guard();
    }
  };
  // A panel that already runs the app is an answer, not a fault: the session
  // stays open so the installer can give Panel Assistant its route back.
  const protect = action => async (...args) => {
    try { return await action(...args); }
    catch (error) { if (error?.code !== 'target_installed') stop(); throw error; }
  };
  const ports = Object.freeze({
    appPort: () => appPort,
    authenticate: protect(async () => {
      guard();
      authenticated = await authenticate();
      guard();
      return authenticated;
    }),
    inspect: protect(async (receipt, release) => {
      const target = await posture(receipt, release);
      let isClean = false, isStaged = false, installed = false, healthy = false;
      const resumed = ['staging', 'staged'].includes(receipt.phase) && uploadedJob !== receipt.id;
      if (resumed) {
        // A lost completion receipt does not necessarily mean a partial upload.
        // A missing or damaged file needs recovery; a present one must pass all fresh
        // clean, regular-file, size and signed-hash checks below.
        const n = newNonce();
        if (!parsePathState(await readShell(adb, buildPathState(n, receipt.id)), n)) {
          binding(receipt, release);
          return { target, clean: false, staged: false, installed: false, healthy: false };
        }
      }
      if (['prepared', 'staging', 'staged'].includes(receipt.phase)) {
        await clean(receipt, release);
        isClean = true;
        if (resumed) {
          const file = await held(receipt);
          isStaged = file.size === release.descriptor.apkSize && file.sha256 === release.descriptor.apkSha256;
        } else if (receipt.phase !== 'prepared') isStaged = await staged(receipt, release);
      } else {
        installed = await inspectInstalledApk(adb, release.descriptor, guard);
        if (installed && receipt.phase === 'launching') {
          // Whether or not it reports listening in time, the strict read below decides.
          const n = newNonce();
          const found = parseAppReady(await readShell(adb, buildAppReady(n, release.descriptor.packageId),
            { timeoutMs: 75000, maximum: 4096 }), n);
          if (found !== null) appPort = found;
          guard();
          healthy = await readUsbHealth(adb, release.descriptor, { ensureCurrent: guard, quarantine: stop,
            port: appPort });
        }
      }
      binding(receipt, release);
      return { target, clean: isClean, staged: isStaged, installed, healthy };
    }),
    inspectRecovery: protect(recovery),
    cleanup: protect(async (receipt, release) => {
      if (receipt.phase !== 'cleanup_pending') fail('transaction_invalid');
      await posture(receipt, release);
      await clean(receipt, release);
      await discard(receipt, release);
    }),
    // The staged copy of a job set aside at preview, on this same panel. The
    // caller holds the device lock and lets that job's record go afterwards.
    removeSetAside: protect(async (jobId, target, release) => {
      await posture({ target }, release);
      const n = newNonce();
      const result = parseSetAsideRemoval(await readShell(adb, buildSetAsideRemoval(n, jobId),
        { timeoutMs: 30000 }), n);
      binding({ target }, release);
      return result;
    }),
    stage: protect(async (receipt, release) => {
      if (receipt.phase !== 'staging') fail('transaction_invalid');
      await posture(receipt, release);
      await clean(receipt, release);
      const n = newNonce();
      if (parsePathState(await readShell(adb, buildPathState(n, receipt.id)), n)) fail('staging_path_exists');
      binding(receipt, release);
      await admission(receipt, release);
      if (release.descriptor.renderer === 'gecko') {
        const panel = await rendererPanel(adb, receipt.target);
        if (panel.available_bytes === null || panel.available_bytes < 2 * release.descriptor.apkSize) {
          fail('insufficient_storage');
        }
        binding(receipt, release);
      }
      await uploadApk(adb, receipt.id, release, { ensureCurrent: guard, quarantine: stop,
        onProgress: onUploadProgress });
      uploadedJob = receipt.id;
    }),
    install: protect(async (receipt, release) => {
      if (receipt.phase !== 'installing') fail('transaction_invalid');
      await posture(receipt, release);
      await clean(receipt, release);
      await staged(receipt, release);
      binding(receipt, release);
      const n = newNonce();
      await admission(receipt, release);
      const result = parseInstall(await readShell(adb, buildInstall(n, receipt.id, receipt.target.androidSdk),
        { timeoutMs: 180000 }), n);
      if (result === 'shell_not_allowed') await installOnPanel(receipt, release);
      else if (result !== 'installed') fail('install_refused');
      binding(receipt, release);
    }),
    launch: protect(async (receipt, release) => {
      if (receipt.phase !== 'launching') fail('transaction_invalid');
      await posture(receipt, release);
      if (!await inspectInstalledApk(adb, release.descriptor, guard)) fail('installed_artifact_mismatch');
      binding(receipt, release);
      const n = newNonce();
      if (parseLaunch(await readShell(adb, buildLaunch(n, release.descriptor.packageId,
        release.descriptor.launchComponent, receipt.target.androidSdk, receipt.id),
        { timeoutMs: 30000 }), n) !== 'started') fail('launch_refused');
      binding(receipt, release);
    }),
    completeSetup: protect(async (receipt, release, display) => {
      if (receipt.phase !== 'healthy') fail('transaction_invalid');
      await posture(receipt, release);
      if (!await inspectInstalledApk(adb, release.descriptor, guard)) fail('installed_artifact_mismatch');
      await admission(receipt, release);
      let displayOutcome = 'not_recommended';
      const sizing = displaySizing(display);
      if (sizing) {
        const n = newNonce();
        // An unreadable sizing result remains best effort. A failed USB read
        // must quarantine instead: its late write cannot outlive settlement.
        const body = await readShell(adb, buildDisplaySizing(n, sizing),
          {maximum: 4096, timeoutMs: 15000});
        binding(receipt, release);
        try { displayOutcome = parseDisplaySizing(body, n, sizing); }
        catch { displayOutcome = 'unreadable'; }
      }
      const n = newNonce();
      const settlement = parseVendorDisplaySettlement(await readShell(adb,
        buildVendorDisplaySettlement(n, release.descriptor.packageId, release.descriptor.launchComponent), {maximum: 1024, timeoutMs: 30000}), n);
      binding(receipt, release);
      if (settlement === 'skipped') return Object.freeze({displaySizing: displayOutcome, settlement});
      // A native shutdown can unbind accessibility. Repair and read back the
      // installed build's grants/HOME before the final exact-component launch.
      const permissions = await ports.commissionPermissions(receipt, release);
      binding(receipt, release);
      await admission(receipt, release);
      const launching = {...receipt, phase: 'launching'};
      await ports.launch(launching, release);
      const state = await ports.inspect(launching, release);
      binding(receipt, release);
      if (state.healthy !== true) fail('health_unavailable');
      const foreground = await readUsbHomeProof(adb, {ensureCurrent: guard, quarantine: stop, port: appPort,
        requireOwnedHome: permissions.homeChooser !== 'deferred'});
      binding(receipt, release);
      if (!foreground) fail('health_unavailable');
      return Object.freeze({displaySizing: displayOutcome, settlement, permissions});
    }),
    commissionPermissions: protect(async (receipt, release) => {
      if (receipt.phase !== 'healthy') fail('transaction_invalid');
      await posture(receipt, release);
      if (!await inspectInstalledApk(adb, release.descriptor, guard)) fail('installed_artifact_mismatch');
      binding(receipt, release);
      let n = newNonce();
      const existing = parsePermissionRead(await readShell(adb, buildPermissionRead(n), {maximum: 8192}), n);
      binding(receipt, release);
      n = newNonce();
      // Grants go to the package whose installed bytes were verified above,
      // and name the service among the classes that exact build carries.
      const { packageId, launchComponent } = release.descriptor;
      const homeChooser = parsePermissionGrant(await readShell(adb,
        buildPermissionGrant(n, receipt.target.androidSdk, existing, packageId, launchComponent),
        {timeoutMs: 30000, maximum: 16384}), n);
      binding(receipt, release);
      n = newNonce();
      const verified = parsePermissionVerification(await readShell(adb,
        buildPermissionVerification(n, receipt.target.androidSdk, packageId, launchComponent),
        {timeoutMs: 30000, maximum: 16384}),
      n, receipt.target.androidSdk, existing, packageId, launchComponent);
      binding(receipt, release);
      const result = Object.freeze({...verified, homeChooser});
      // Every panel runs the vendor setup: it finds a Portal by its codename
      // and a Shelly Wall Display by its launcher, and changes nothing on any
      // other panel. What it read back is reported; an answer that cannot be
      // read is reported too, and never fails the install. A Meta Portal keeps
      // its screensaver and verifier deferred until first setup completes,
      // while a Shelly's corner overlay is denied immediately without touching
      // HOME and with its prior mode recorded for removal.
      if (homeChooser === 'deferred' && (!result.device || META_PORTAL_DEVICES.includes(result.device) ||
          (result.homeLauncher !== null && result.homeLauncher !== SHELLY_LAUNCHER))) return result;
      n = newNonce();
      const body = await readShell(adb, buildVendorSetup(n), {timeoutMs: 30000, maximum: 16384});
      binding(receipt, release);
      let vendor;
      try { vendor = parseVendorSetup(body, n); } catch { vendor = Object.freeze({converged: false}); }
      return vendor === null ? result : Object.freeze({...result, vendor});
    }),
  });
  return ports;
}
