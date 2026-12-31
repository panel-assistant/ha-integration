import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {mkdtempSync, writeFileSync, readFileSync, existsSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createUsbTransactionPorts} from '../src/usb-transaction-ports.mjs';
import {ACCESSIBILITY_COMPONENTS, LAUNCH_COMPONENTS, PACKAGE_ID,
  homeComponentFor} from '../src/app-identity.mjs';
import {CHOOSER_DUMP} from '../src/home-chooser.mjs';
import {META_CONTROL_CENTER, META_RESTORE_RECORD, META_SCREENSAVER_COMPONENTS,
  META_SCREENSAVER_DEFAULT_COMPONENT, META_VERIFIER_RECORD, SHELLY_LAUNCHER, SHELLY_RESTORE_RECORD} from '../src/vendor-provisioning.mjs';

// The USB installer's grant, readback and Meta setup programs run unchanged in
// a real shell whose settings, appops, pm, cmd, getprop and dumpsys keep one
// panel's state in files. Only the restore records' paths move into that state.
const STAND_IN = String.raw`
am() {
  case "$*" in
    *"operation dashboard_home_policy"*)
      touch "$STATE/policy.asked"
      if [ -f "$STATE/incomplete.setup" ] || [ -f "$STATE/legacy.receiver" ]; then echo "Broadcast completed: result=0"
      else echo 'Broadcast completed: result=1, data="panel-assistant-home-builtin"'; fi ;;
    *"operation setup_eligibility"*)
      if [ -f "$STATE/legacy.receiver" ]; then echo "Broadcast completed: result=1"
      elif [ -f "$STATE/incomplete.setup" ] || [ -f "$STATE/setup.eligibility.refused" ]; then echo "Broadcast completed: result=0"
      else echo 'Broadcast completed: result=1, data="panel-assistant-setup-eligible"'; fi ;;
    *"operation acknowledge_home"*) echo "Broadcast completed: result=1" ;;
  esac
}
settings() {
  if [ "$1" = get ]; then
    if [ -f "$STATE/$3" ]; then cat "$STATE/$3"; else echo null; fi
  else
    echo "settings $*" >> "$STATE/calls"
    printf '%s\n' "$4" > "$STATE/$3"
  fi
}
appops() {
  if [ "$1" = set ]; then echo "appops $*" >> "$STATE/calls"; echo "$4" > "$STATE/appop.$2.$3"
  elif [ -f "$STATE/appop.$2.$3" ]; then echo "$3: $(cat "$STATE/appop.$2.$3")"
  else echo "$3: default"; fi
}
pm() {
  if [ "$1" = path ]; then [ ! -f "$STATE/package.$2" ] || echo "package:/system/app/$2.apk"
  elif [ "$1 $2 $3" = 'list packages -s' ]; then echo package:com.android.settings; echo package:com.facebook.alohaapps.launcher
  elif [ "$1" = list ]; then echo reqGlEsVersion=0x30002; [ ! -f "$STATE/microphone" ] || echo feature:android.hardware.microphone
    [ ! -f "$STATE/camera" ] || echo "feature:android.hardware.camera.any$(cat "$STATE/camera")"
    [ ! -f "$STATE/features.fail" ] || return 1
  elif [ "$1" = grant ]; then echo "pm $*" >> "$STATE/calls"; echo true > "$STATE/permission.$3"; fi
}
dumpsys() {
  echo "Package [$2]"
  # Unreadable once, for the HOME claim's receiver check; the permission reads
  # before it are not what this refusal is about.
  if [ -f "$STATE/package.unreadable" ] && [ -f "$STATE/policy.asked" ]; then
    mv "$STATE/package.unreadable" "$STATE/package.unreadable.read"; return 1
  fi
  # As a fresh install shows them: nobody has answered a permission not granted.
  for p in POST_NOTIFICATIONS CAMERA RECORD_AUDIO; do
    g='false, flags=[ USER_SENSITIVE_WHEN_GRANTED|USER_SENSITIVE_WHEN_DENIED]'
    [ ! -f "$STATE/permission.android.permission.$p" ] || g='true, flags=[ USER_SET]'
    echo "      android.permission.$p: granted=$g"
  done
}
cmd() {
  if [ "$2" = query-receivers ]; then
    if [ -f "$STATE/receiver.disabled" ]; then
      case " $* " in *" --query-flags 512 "*) ;;
        *) echo "No receivers found"; return ;; esac
    fi
    if [ -f "$STATE/receiver.query.error" ]; then echo "No receivers found"; return 1
    elif [ -f "$STATE/receiver.absent" ]; then echo "No receivers found"
    else echo io.panelassistant.android/.platform.PreservePreviousHomeReceiver; fi
  elif [ "$2" = resolve-activity ]; then
    echo "priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=true"
    if [ -f "$STATE/home" ]; then cat "$STATE/home"; else echo android/com.android.internal.app.ResolverActivity; fi
  elif [ "$2" = query-activities ]; then
    echo '    com.facebook.alohaapps.launcher/com.facebook.aloha.app.home.touch.HomeActivity'
    echo '    io.panelassistant.android/.DashboardActivity'
  elif [ "$2" = set-home-activity ]; then
    echo "cmd $*" >> "$STATE/calls"
    [ -f "$STATE/refuse.home" ] || echo "$3" > "$STATE/home"
  fi
}
getprop() { if [ -f "$STATE/prop.fail.once.$1" ]; then rm -f "$STATE/prop.fail.once.$1"; echo ""; elif [ -f "$STATE/prop.$1" ]; then cat "$STATE/prop.$1"; else echo generic; fi; }
sleep() { :; }
input() {
  echo "input $*" >> "$STATE/calls"
  if [ "$*" = "keyevent 3" ] && [ -f "$STATE/chooser.xml" ]; then touch "$STATE/chooser.shown"
  elif [ "$1" = tap ] && [ -f "$STATE/chooser.shown" ] && [ "$2 $3" = "$(cat "$STATE/chooser.tap")" ]; then
    cp "$STATE/chooser.home" "$STATE/home"; fi
}
uiautomator() { if [ -f "$STATE/chooser.shown" ]; then cp "$STATE/chooser.xml" "$2"; fi; }
`;
// The chooser a Portal showed on 2026-10-11 after set-home-activity, Always at
// [772,601][862,646]; the build under test, whose classes are still in the old
// package, is labelled ha-paneld as builds up to 0.9.11 are.
const CHOOSER = readFileSync(new URL('../../../../tests/fixtures/portal_home_chooser.xml', import.meta.url), 'utf8')
  .replaceAll('Panel Assistant', 'ha-paneld');
const OLD_CLASSES = LAUNCH_COMPONENTS[PACKAGE_ID][0];
const HOME = homeComponentFor(OLD_CLASSES);

function panel({portal = false, shelly = false, microphone = true, camera = false,
  launchComponent = OLD_CLASSES} = {}) {
  const state = mkdtempSync(join(tmpdir(), 'portal-setup-'));
  if (microphone) writeFileSync(join(state, 'microphone'), '');
  // A version suffix, as `pm list features` prints some features.
  if (camera) writeFileSync(join(state, 'camera'), camera === 'valued' ? '=1' : '');
  if (shelly) {
    writeFileSync(join(state, 'prop.ro.product.device'), 'Jenna\n');
    writeFileSync(join(state, `package.${SHELLY_LAUNCHER}`), '');
    writeFileSync(join(state, `appop.${SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW`), 'allow\n');
  }
  if (portal) {
    writeFileSync(join(state, 'prop.ro.product.device'), `${portal === true ? 'omni' : portal}\n`);
    writeFileSync(join(state, 'screensaver_components'), `${META_SCREENSAVER_COMPONENTS}\n`);
    writeFileSync(join(state, 'screensaver_default_component'), `${META_SCREENSAVER_DEFAULT_COMPONENT}\n`);
    writeFileSync(join(state, `package.${META_CONTROL_CENTER}`), '');
    writeFileSync(join(state, 'package_verifier_enable'), '1\n');
  }
  const target = {model: 'Portal', serial: 'serial', primaryAbi: 'arm64-v8a', androidSdk: 33,
    rootMode: 'rootless', usbVendorId: 1, usbProductId: 2, usbSerial: 'usb'};
  const artifact = {apkSize: 1234, apkSha256: 'a'.repeat(64),
    packageId: launchComponent.split('/')[0], launchComponent};
  const release = {kind: 'authenticated-apk-bytes', descriptor: artifact};
  const commands = [];
  const adb = {async createSocket(command) {
    commands.push(command);
    const n = command.match(/BEGIN:([a-f0-9]{32})/)[1];
    let body;
    if (command.includes('HAPANELD_POSTURE_BEGIN:')) {
      const fields = {MODEL: target.model, SERIAL: target.serial, ABI: target.primaryAbi, SDK: '33',
        UID: '2000', SECURE: '1', DEBUGGABLE: '0', SU: 'absent'};
      body = [`HAPANELD_POSTURE_BEGIN:${n}`, ...Object.entries(fields).flatMap(([key, value]) =>
        [`HAPANELD_POSTURE_${key}_BEGIN:${n}`, value, `HAPANELD_POSTURE_${key}_END:${n}:0`]),
      `HAPANELD_POSTURE_END:${n}`, ''].join('\n');
    } else if (command.includes('HAPANELD_INSTALLED_BEGIN:')) {
      const path = '/data/app/test/base.apk';
      body = [`HAPANELD_INSTALLED_BEGIN:${n}`, 'present', path,
        `HAPANELD_INSTALLED_MODE_BEGIN:${n}`, '81a4', `HAPANELD_INSTALLED_MODE_END:${n}:0`,
        `HAPANELD_INSTALLED_SIZE_BEGIN:${n}`, '1234', `HAPANELD_INSTALLED_SIZE_END:${n}:0`,
        `HAPANELD_INSTALLED_SHA_BEGIN:${n}`, `${artifact.apkSha256}  ${path}`,
        `HAPANELD_INSTALLED_SHA_END:${n}:0`, `HAPANELD_INSTALLED_END:${n}`, ''].join('\n');
    } else {
      body = spawnSync('/bin/sh', ['-c', STAND_IN +
        command.replace(/^shell:/, '').replaceAll(META_VERIFIER_RECORD, join(state, 'verifier-record'))
          .replaceAll(META_RESTORE_RECORD, join(state, 'restore-record'))
          .replaceAll(CHOOSER_DUMP, join(state, 'chooser-dump.xml'))
          .replaceAll(SHELLY_RESTORE_RECORD, join(state, 'shelly-record'))],
      {encoding: 'utf8', env: {PATH: process.env.PATH, STATE: state}}).stdout;
    }
    return {readable: new ReadableStream({start(controller) {
      controller.enqueue(new TextEncoder().encode(body)); controller.close();
    }}), close: async () => {}};
  }};
  const ports = createUsbTransactionPorts({adb,
    usbDevice: {vendorId: 1, productId: 2, serialNumber: 'usb'}, authenticate: async () => release,
    quarantine: () => {}});
  const read = name => existsSync(join(state, name)) ? readFileSync(join(state, name), 'utf8').replace(/\n$/, '') : null;
  const calls = () => (read('calls') ?? '').split('\n').filter(Boolean);
  const commission = async () => {
    await ports.authenticate();
    return ports.commissionPermissions({phase: 'healthy', target, artifact}, release);
  };
  return {state, commands, read, calls, commission,
    cleanup: () => rmSync(state, {recursive: true, force: true})};
}

test('every USB install makes the app HOME and grants the microphone, with no Meta steps', async () => {
  const p = panel();
  try {
    const result = await p.commission();
    assert.equal(result.permissionsVerified, true);
    assert.equal(result.home, true);
    assert.equal(result.microphone, 'granted');
    assert.equal(result.vendor, undefined);
    assert.equal(p.read('home'), HOME);
    assert.ok(p.calls().includes('pm grant io.panelassistant.android android.permission.RECORD_AUDIO'));
    assert.ok(!p.calls().some(call => /screensaver|alohaapps|stargate/.test(call)));
  } finally { p.cleanup(); }
});

test('a launcher that stays the home screen is named and left alone', async () => {
  const p = panel();
  const launcher = 'com.example.kiosk/.HomeActivity';
  writeFileSync(join(p.state, 'refuse.home'), '');
  writeFileSync(join(p.state, 'home'), `${launcher}\n`);
  try {
    const result = await p.commission();
    assert.equal(result.homeChooser, 'other_home');
    assert.equal(result.homeLauncher, 'com.example.kiosk');
    assert.equal(p.read('home'), launcher);
  } finally { p.cleanup(); }
});

test('a panel without a microphone is not granted one, and a HOME Android refuses is reported', async () => {
  const p = panel({microphone: false});
  writeFileSync(join(p.state, 'refuse.home'), '');
  try {
    const result = await p.commission();
    assert.equal(result.permissionsVerified, true);
    assert.equal(result.home, false);
    assert.equal(result.microphone, 'unsupported');
    assert.ok(!p.calls().some(call => call.includes('RECORD_AUDIO')));
  } finally { p.cleanup(); }
});

test('a panel with a camera is granted it, as a network install grants it; one without is not', async () => {
  const p = panel({camera: true});
  try {
    const result = await p.commission();
    assert.equal(result.permissionsVerified, true);
    assert.equal(result.camera, 'granted');
    assert.equal(p.calls().filter(call => call.endsWith('android.permission.CAMERA')).length, 1);
  } finally { p.cleanup(); }
  const none = panel();
  try {
    const result = await none.commission();
    assert.equal(result.camera, 'unsupported');
    assert.ok(!none.calls().some(call => call.includes('CAMERA')));
  } finally { none.cleanup(); }
});

test('a camera listed with a version and no microphone gets the camera alone', async () => {
  const p = panel({camera: 'valued', microphone: false});
  try {
    const result = await p.commission();
    assert.equal(result.camera, 'granted');
    assert.equal(result.microphone, 'unsupported');
    assert.ok(!p.calls().some(call => call.includes('RECORD_AUDIO')));
  } finally { p.cleanup(); }
});

test('a feature list Android fails to give grants neither permission and reads unknown, as the network install does', async () => {
  const p = panel({camera: true});
  writeFileSync(join(p.state, 'features.fail'), '');
  writeFileSync(join(p.state, 'permission.android.permission.CAMERA'), 'true');
  try {
    const result = await p.commission();
    assert.equal(result.permissionsVerified, true);
    assert.equal(result.camera, 'unknown');
    assert.equal(result.microphone, 'unknown');
    assert.ok(!p.calls().some(call => /CAMERA|RECORD_AUDIO/.test(call)), p.calls().join('\n'));
  } finally { p.cleanup(); }
});

test('a new-classes build replaces the successor service its own update retired, keeping other apps\' services', async () => {
  const [retiredLaunch, launchComponent] = LAUNCH_COMPONENTS[PACKAGE_ID];
  const other = 'com.example.reader/.ReaderService';
  const p = panel({launchComponent});
  writeFileSync(join(p.state, 'enabled_accessibility_services'),
    `${other}:${ACCESSIBILITY_COMPONENTS[retiredLaunch]}\n`);
  try {
    const result = await p.commission();
    assert.equal(result.permissionsVerified, true);
    assert.equal(p.read('enabled_accessibility_services'), `${other}:${ACCESSIBILITY_COMPONENTS[launchComponent]}`);
  } finally { p.cleanup(); }
  // Listed beside the current service, the retired one still goes.
  const both = panel({launchComponent});
  writeFileSync(join(both.state, 'enabled_accessibility_services'),
    `${other}:${ACCESSIBILITY_COMPONENTS[retiredLaunch]}:${ACCESSIBILITY_COMPONENTS[launchComponent]}\n`);
  try {
    await both.commission();
    assert.equal(both.read('enabled_accessibility_services'), `${other}:${ACCESSIBILITY_COMPONENTS[launchComponent]}`);
  } finally { both.cleanup(); }
});

for (const codename of ['omni', 'aloha', 'cipher', 'terry']) {
  test(`a Portal (${codename}) gets Meta setup read back and recorded, and a retry changes nothing more`, async () => {
    const p = panel({portal: codename});
    try {
      const result = await p.commission();
      assert.equal(result.home, true);
      assert.ok(result.vendor, `${codename} got no Meta setup`);
      assert.equal(result.vendor.converged, true);
      assert.deepEqual(result.vendor.record,
        [META_SCREENSAVER_COMPONENTS, META_SCREENSAVER_DEFAULT_COMPONENT, 'default']);
      assert.equal(p.read('screensaver_components'), '');
      assert.equal(p.read('screensaver_default_component'), '');
      assert.equal(p.read(`appop.${META_CONTROL_CENTER}.SYSTEM_ALERT_WINDOW`), 'deny');
      assert.equal(result.vendor.verifierRecord, '1');
      assert.equal(result.vendor.packageVerifierEnable, '0');
      assert.equal(p.read('verifier-record'), 'package_verifier_enable=1');
      const record = p.read('restore-record');
      rmSync(join(p.state, 'calls'));

      const again = await p.commission();

      assert.equal(again.vendor.converged, true);
      assert.equal(p.read('restore-record'), record);
      assert.equal(p.read('verifier-record'), 'package_verifier_enable=1');
      assert.ok(!p.calls().some(call => /set-home-activity|screensaver|alohaapps|verifier/.test(call)), p.calls().join('\n'));
    } finally { p.cleanup(); }
  });
}

// A panel that keeps HOME on Android's chooser after set-home-activity.
function chooserPanel(chooser = CHOOSER) {
  const p = panel({portal: true});
  writeFileSync(join(p.state, 'refuse.home'), '');
  writeFileSync(join(p.state, 'chooser.xml'), chooser);
  writeFileSync(join(p.state, 'chooser.tap'), '817 623\n');
  writeFileSync(join(p.state, 'chooser.home'), `${HOME}\n`);
  return p;
}

test('a chooser offering the app has its Always pressed, once', async () => {
  const p = chooserPanel();
  try {
    const result = await p.commission();
    assert.equal(result.home, true);
    assert.equal(result.homeChooser, 'tapped');
    assert.equal(p.read('home'), HOME);
    const calls = p.calls();
    assert.ok(calls.indexOf('input keyevent 3') < calls.indexOf('input tap 817 623'));
    assert.ok(!calls.includes('input keyevent 4'));
    assert.equal(existsSync(join(p.state, 'chooser-dump.xml')), false);
    rmSync(join(p.state, 'calls'));

    const again = await p.commission();

    assert.equal(again.homeChooser, 'kept');
    assert.ok(!p.calls().some(call => call.startsWith('input')));
  } finally { p.cleanup(); }
});

for (const [name, chooser, outcome] of [
  ['offers another app', CHOOSER.replaceAll('Use ha-paneld as Home', 'Use Portal Launcher as Home'), 'other_app'],
  ['has no Always button', CHOOSER.replaceAll('android:id/button_always', 'android:id/button_other'), 'no_button'],
]) {
  test(`a chooser that ${name} is dismissed and never pressed`, async () => {
    assert.notEqual(chooser, CHOOSER);
    const p = chooserPanel(chooser);
    try {
      const result = await p.commission();
      assert.equal(result.permissionsVerified, true);
      assert.equal(result.home, false);
      assert.equal(result.homeChooser, outcome);
      assert.ok(p.calls().includes('input keyevent 3'));
      assert.ok(!p.calls().some(call => call.startsWith('input tap')));
      assert.ok(p.calls().includes('input keyevent 4'));
      assert.equal(p.read('home'), null);
    } finally { p.cleanup(); }
  });
}

test('a Shelly Wall Display has its launcher overlay denied once, with the mode recorded', async () => {
  const p = panel({shelly: true});
  try {
    const result = await p.commission();
    assert.equal(result.permissionsVerified, true);
    assert.deepEqual(result.vendor,
      {vendor: 'shelly', record: 'allow', launcherOverlay: 'deny', converged: true});
    assert.deepEqual(p.calls().filter(call => call.includes(SHELLY_LAUNCHER)),
      [`appops set ${SHELLY_LAUNCHER} SYSTEM_ALERT_WINDOW deny`]);
    assert.equal(p.read('shelly-record'), 'stargate_overlay=allow');
    assert.ok(!p.calls().some(call => /screensaver|alohaapps/.test(call)));
    // A second install records nothing new and writes nothing more.
    const again = await p.commission();
    assert.equal(again.vendor.record, 'allow');
    assert.equal(p.calls().filter(call => call.includes(SHELLY_LAUNCHER)).length, 1);
  } finally { p.cleanup(); }
});

test('deferred first USB setup on a Shelly Wall Display still denies its overlay and records the old mode without claiming HOME', async () => {
  const shellyHome = `${SHELLY_LAUNCHER}/.activities.MainActivity`;
  const p = panel({shelly: true});
  try {
    writeFileSync(join(p.state, 'home'), `${shellyHome}\n`);
    writeFileSync(join(p.state, 'incomplete.setup'), '');
    const result = await p.commission();
    assert.equal(result.permissionsVerified, true);
    assert.equal(result.homeChooser, 'deferred');
    assert.equal(result.home, false);
    assert.equal(p.read('home'), shellyHome);
    assert.ok(!p.calls().some(call => call.startsWith('cmd package set-home-activity')));
    assert.deepEqual(result.vendor,
      {vendor: 'shelly', record: 'allow', launcherOverlay: 'deny', converged: true});
    assert.equal(p.read(`appop.${SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW`), 'deny');
    assert.equal(p.read('shelly-record'), 'stargate_overlay=allow');
  } finally { p.cleanup(); }
});

test('deferred first USB setup skips vendor setup when device codename is unreadable', async () => {
  const p = panel({portal: true});
  try {
    writeFileSync(join(p.state, 'home'), 'com.vendor.launcher/.Home\n');
    writeFileSync(join(p.state, 'incomplete.setup'), '');
    writeFileSync(join(p.state, 'prop.fail.once.ro.product.device'), '');
    const result = await p.commission();
    assert.equal(result.permissionsVerified, true);
    assert.equal(result.homeChooser, 'deferred');
    assert.equal(result.device, null);
    assert.equal(result.vendor, undefined);
    assert.equal(p.read('screensaver_components'), META_SCREENSAVER_COMPONENTS);
    assert.equal(p.read('restore-record'), null);
  } finally { p.cleanup(); }
});


test('incomplete USB setup keeps the previous HOME and vendor settings until durable completion', async () => {
  for (const refusal of ['incomplete.setup', 'legacy.receiver', 'package.unreadable', 'receiver.query.error', 'receiver.disabled']) {
    const p = panel({portal: true});
    try {
      writeFileSync(join(p.state, 'home'), 'com.vendor.launcher/.Home\n');
      writeFileSync(join(p.state, refusal), '');
      writeFileSync(join(p.state, 'incomplete.setup'), '');
      const initial = await p.commission();
      assert.equal(initial.permissionsVerified, true);
      assert.equal(initial.homeChooser, 'deferred');
      assert.equal(initial.home, false);
      assert.equal(p.read('home'), 'com.vendor.launcher/.Home');
      assert.equal(p.read('screensaver_components'), META_SCREENSAVER_COMPONENTS);
      assert.equal(p.read('restore-record'), null);
      rmSync(join(p.state, refusal), {force: true});
      rmSync(join(p.state, 'incomplete.setup'), {force: true});
      const complete = await p.commission();
      assert.equal(complete.home, true);
      assert.equal(p.read('home'), HOME);
      assert.notEqual(p.read('restore-record'), null);
    } finally { p.cleanup(); }
  }
});

test('USB setup keeps the previous HOME when durable setup refuses a built-in claim', async () => {
  const p = panel({portal: true});
  try {
    writeFileSync(join(p.state, 'home'), 'com.vendor.launcher/.Home\n');
    writeFileSync(join(p.state, 'setup.eligibility.refused'), '');
    const result = await p.commission();
    assert.equal(result.home, false);
    assert.equal(p.read('home'), 'com.vendor.launcher/.Home');
    assert.equal(p.read('restore-record'), null);
  } finally { p.cleanup(); }
});

test('a readable old app without the eligibility receiver retains USB HOME and vendor setup', async () => {
  const p = panel({portal: true});
  try {
    writeFileSync(join(p.state, 'incomplete.setup'), '');
    writeFileSync(join(p.state, 'receiver.absent'), '');
    const result = await p.commission();
    assert.equal(result.home, true);
    assert.notEqual(p.read('restore-record'), null);
  } finally { p.cleanup(); }
});

test('deferred first USB setup on a Shelly panel under a third-party launcher leaves Shelly buttons untouched', async () => {
  const otherHome = 'com.other.launcher/.Home';
  const p = panel({shelly: true});
  try {
    writeFileSync(join(p.state, 'home'), `${otherHome}\n`);
    writeFileSync(join(p.state, 'incomplete.setup'), '');
    const result = await p.commission();
    assert.equal(result.permissionsVerified, true);
    assert.equal(result.homeChooser, 'deferred');
    assert.equal(result.home, false);
    assert.equal(result.homeLauncher, 'com.other.launcher');
    assert.equal(result.vendor, undefined);
    assert.equal(p.read(`appop.${SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW`), 'allow');
    assert.equal(p.read('shelly-record'), null);
  } finally { p.cleanup(); }
});
