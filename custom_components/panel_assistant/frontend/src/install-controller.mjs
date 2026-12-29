import { deviceKeyForIdentity } from './job-store.mjs';
import { advanceTransaction, TransactionError } from './transaction.mjs';
import { recoverTransaction } from './recovery-transaction.mjs';

const fail = code => { throw new TransactionError(code); };
const RECOVERING = ['recovery_required', 'cleanup_pending'];
// A fresh install is three steps (copy, install, start); resuming adds one
// reconciliation and each recovery a cleanup before starting again. The bound
// ends a job that can never settle in an error instead of spinning forever.
const MAX_STEPS = 12;
const canonical = value => JSON.stringify(value, Object.keys(value).sort());

// UI controller for an already authenticated, identity-checked connection.
// The caller supplies actual usb-transaction-ports, storage, and a session guard.
// The preview changes nothing, in this browser or on the panel: a saved job it
// sets aside is let go, and its staged copy removed, only by the Install press.
export function createInstallController({ store, ports, locks = globalThis.navigator?.locks,
  ensureCurrent = () => {}, onReceipt = () => {}, onSetAside = () => {},
  onStagedCopy = () => {} }) {
  let preview, expectedJobId, busy = false, installed = false;
  const guard = () => { ensureCurrent(); };
  // Grant the app its permissions under the device lock, from a healthy job
  // for exactly this release, with the release bytes checked again first.
  const grantPermissions = () => locks.request(`ha-paneld-usb:${preview.deviceKey}`,
    {mode: 'exclusive', ifAvailable: true}, async lock => {
      if (!lock) fail('transaction_busy');
      guard();
      const receipt = await store.load(preview.deviceKey);
      if (!receipt || receipt.phase !== 'healthy' ||
          canonical(receipt.artifact) !== canonical(preview.descriptor)) fail('transaction_invalid');
      if (receipt.id !== expectedJobId) fail('job_conflict');
      const release = await ports.authenticate();
      guard();
      if (release?.kind !== 'authenticated-apk-bytes' ||
          canonical(release.descriptor) !== canonical(receipt.artifact)) fail('artifact_changed');
      // The app is healthy, so this job's staged copy has done its work. Only
      // its own path is asked about; an adopted or resumed job answers absent.
      const outcome = await ports.removeSetAside(receipt.id, receipt.target, release);
      guard();
      onStagedCopy(Object.freeze({ jobId: receipt.id, outcome }));
      const granted = await ports.commissionPermissions(receipt, release);
      guard();
      return granted;
    });
  return Object.freeze({
    async preview(target) {
      if (busy) fail('transaction_busy');
      busy = true;
      preview = undefined;
      installed = false;
      try {
        guard();
        const snapshot = Object.freeze({ ...target });
        const deviceKey = await deviceKeyForIdentity(snapshot);
        const release = await ports.authenticate();
        guard();
        if (release?.kind !== 'authenticated-apk-bytes') fail('artifact_changed');
        let receipt = await store.load(deviceKey);
        let discarded = null;
        // The job the preview sets aside. Its record stays saved until the
        // Install press lets it go and removes its staged copy, so a preview
        // abandoned before then leaves the job, and the only name for its
        // file, for the next preview to set aside again.
        let setAside = null;
        const aside = saved => Object.freeze({ jobId: saved.id, phase: saved.phase,
          revision: saved.revision });
        if (receipt?.phase === 'healthy') {
          // A finished job only resumes (permissions, then setup) while the
          // panel still runs exactly its app. If another release was chosen,
          // or the app has changed since, the job is history: the Install
          // press retires it so it can never lock the panel out of a new install.
          const current = canonical(receipt.artifact) === canonical(release.descriptor) &&
            (await ports.inspect(receipt, release))?.installed === true;
          guard();
          if (!current) {
            setAside = aside(receipt);
            receipt = null;
          }
        }
        // A job that ended in recovery, on a panel that already runs exactly
        // that job's own release, has nothing left to recover: the app is
        // installed. Its recovery observation would demand a clean panel and
        // refuse this one as unclean, from an error screen whose only button
        // reproduces it. Set the record aside and adopt the panel below instead,
        // so the retry converges on the install the person asked for.
        if (receipt && RECOVERING.includes(receipt.phase) &&
            canonical(receipt.artifact) === canonical(release.descriptor)) {
          const running = await ports.inspect(
            { phase: 'installed', target: snapshot, artifact: release.descriptor }, release);
          guard();
          if (running?.installed === true) {
            setAside = aside(receipt);
            receipt = null;
          }
        }
        // An unfinished job for a different release used to refuse here, and
        // the only button on that error reloads into the same refusal. The
        // person has since chosen another version in Home Assistant, so set
        // the old job aside and install what they chose. The Install press
        // discards that one saved record under the device lock; a job whose
        // release is unchanged still resumes exactly as before, and every
        // later guard still refuses an artifact that changes under a job
        // already running.
        if (receipt && canonical(receipt.artifact) !== canonical(release.descriptor)) {
          discarded = Object.freeze({ versionName: receipt.artifact.versionName,
            versionCode: receipt.artifact.versionCode, releaseTag: receipt.artifact.releaseTag });
          setAside = aside(receipt);
          receipt = null;
        }
        // Actual ports validate the live target and installed/clean state. A
        // not-yet-created job may use the target only for read-only inspection.
        // A panel already running exactly this signed build is adopted, not
        // refused: installing it again must converge. This read comes first
        // because a refused clean check closes the session.
        let adopt = false;
        if (!receipt) {
          const existing = await ports.inspect(
            { phase: 'installed', target: snapshot, artifact: release.descriptor }, release);
          guard();
          adopt = existing?.installed === true;
        }
        const proposed = receipt ?? { phase: adopt ? 'installed' : 'prepared', target: snapshot,
          artifact: release.descriptor };
        if (RECOVERING.includes(proposed.phase)) await ports.inspectRecovery(proposed, release);
        else if (!adopt) await ports.inspect(proposed, release);
        guard();
        preview = Object.freeze({ target: snapshot, descriptor: release.descriptor, deviceKey,
          receipt, adopt, discarded, setAside });
        expectedJobId = receipt?.id;
        return preview;
      } finally { busy = false; }
    },
    // The one Install press: run the saved job to a healthy app, recovering
    // on the way when an observation says a step did not take, then grant the
    // app its permissions. Every step is its own locked, durable transaction
    // that observes the panel before it acts; nothing is replayed.
    async install(confirmed = false) {
      if (busy) fail('transaction_busy');
      if (!preview || confirmed !== true) fail('confirmation_required');
      busy = true;
      try {
        guard();
        const selected = preview;
        // Verify selection again before first durable job creation; changed
        // release selection requires a new preview and confirmation.
        const release = await ports.authenticate();
        guard();
        if (release?.kind !== 'authenticated-apk-bytes' ||
            canonical(release.descriptor) !== canonical(selected.descriptor)) fail('artifact_changed');
        let receipt = await store.load(selected.deviceKey);
        // The job the preview set aside is let go under the lock below.
        if (receipt && selected.setAside && receipt.id === selected.setAside.jobId) receipt = null;
        if (receipt && (!selected.receipt || receipt.id !== selected.receipt.id)) fail('job_conflict');
        if (!receipt) {
          if (selected.receipt) fail('transaction_missing');
          // Up to 256 MiB of a set-aside job can sit in /data/local/tmp, and
          // its record holds the only name of that file. The file goes first
          // and the record after it, under one lock and at the exact revision
          // the preview saw, so a removal cut short is tried again by the next
          // Install press. A file the panel refuses to remove is reported and
          // never stands in the way of the install.
          if (selected.setAside) {
            const { jobId, phase, revision } = selected.setAside;
            const outcome = await locks.request(`ha-paneld-usb:${selected.deviceKey}`,
              {mode: 'exclusive', ifAvailable: true}, async lock => {
                if (!lock) fail('transaction_busy');
                guard();
                const saved = await store.load(selected.deviceKey);
                if (saved && (saved.id !== jobId || saved.revision !== revision)) fail('job_conflict');
                const answer = await ports.removeSetAside(jobId, selected.target, release);
                guard();
                if (saved && phase === 'healthy') await store.retire(selected.deviceKey, revision);
                else if (saved) await store.discard(selected.deviceKey, revision);
                return answer;
              });
            guard();
            onSetAside(Object.freeze({ jobId, phase, outcome }));
          }
          receipt = selected.adopt ? await store.adopt(selected.target, release.descriptor)
            : await store.create(selected.target, release.descriptor);
        }
        // From here on this operation owns exactly this job, including one it
        // has just created.
        expectedJobId = receipt.id;
        onReceipt(receipt);
        for (let step = 0; step < MAX_STEPS && receipt.phase !== 'healthy'; step++) {
          guard();
          const transaction = { store, ports, locks, deviceKey: selected.deviceKey, ensureCurrent: guard };
          receipt = RECOVERING.includes(receipt.phase)
            ? await recoverTransaction({ ...transaction, confirmed: true, expectedJobId })
            : await advanceTransaction(transaction);
          guard();
          onReceipt(receipt);
        }
        if (receipt.phase !== 'healthy') fail('install_incomplete');
        const granted = await grantPermissions();
        if (granted?.permissionsVerified !== true) fail('permissions_unverified');
        installed = true;
        return Object.freeze({ receipt, permissions: granted,
          // An already installed app keeps its local security choices, including ADB off.
          adopted: selected.adopt || ['installed', 'launching', 'healthy'].includes(selected.receipt?.phase) });
      } finally { busy = false; }
    },
    // Sizing health is provisional on vendors whose next native resume stops
    // the app. Keep the owned job and device lock until that resume has settled
    // and the exact installed app has been launched and observed afresh.
    async completeSetup(display = null) {
      if (busy) fail('transaction_busy');
      if (!preview || !installed) fail('transaction_invalid');
      busy = true;
      try {
        return await locks.request(`ha-paneld-usb:${preview.deviceKey}`,
          {mode: 'exclusive', ifAvailable: true}, async lock => {
            if (!lock) fail('transaction_busy');
            guard();
            const receipt = await store.load(preview.deviceKey);
            if (!receipt || receipt.phase !== 'healthy' ||
                canonical(receipt.artifact) !== canonical(preview.descriptor)) fail('transaction_invalid');
            if (receipt.id !== expectedJobId) fail('job_conflict');
            const release = await ports.authenticate();
            guard();
            if (release?.kind !== 'authenticated-apk-bytes' ||
                canonical(release.descriptor) !== canonical(receipt.artifact)) fail('artifact_changed');
            const result = await ports.completeSetup(receipt, release, display);
            guard();
            return result;
          });
      } finally { busy = false; }
    },
    // Cancellation of active I/O belongs to the owning session's guard/close.
    invalidate() { if (busy) fail('transaction_busy'); preview = undefined; },
  });
}
