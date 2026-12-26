import { ackUsbWebViewOwnership, readUsbPanelIdentity, readUsbWebView } from './usb-health.mjs';

const ACTIVE = new Set(['downloading', 'verified', 'installing']);
const SHA256 = /^[0-9a-f]{64}$/;

// The app owns every binary and the durable receipt. A receipt found on a
// resumed installation is only observed; a fresh retry belongs to HA Repairs.
export async function provisionUsbWebView(adb, requestId, options, {
  read = readUsbWebView, readIdentity = readUsbPanelIdentity,
  ack = ackUsbWebViewOwnership,
  pause = ms => new Promise(resolve => setTimeout(resolve, ms)),
  attempts = 120, admit = async () => ({ admitted: false, reason: 'policy_unavailable' }),
  mirror = null,
} = {}) {
  let cachedIdentity = null;
  let lastMirroredRevision = 0;
  const mirrorFn = options?.mirror ?? mirror;
  async function mirrorAndAck(observation) {
    const ownership = observation?.ownership;
    if (typeof mirrorFn !== 'function' || !ownership || typeof ownership !== 'object') return;
    const rev = ownership.revision;
    if (!Number.isSafeInteger(rev) || rev < 1) return;
    if (rev <= lastMirroredRevision && ownership.mirror_pending !== true) return;
    try {
      const identity = cachedIdentity ?? await readIdentity(adb, options);
      if (!identity || typeof identity !== 'object' || Array.isArray(identity) ||
          typeof identity.discovery_id !== 'string' || !SHA256.test(identity.discovery_id)) return;
      cachedIdentity = identity;
      const result = await mirrorFn(observation, identity);
      if (result?.mirrored === true &&
          Number.isSafeInteger(result.revision) && result.revision >= 1 &&
          typeof result.panel_id === 'string' && SHA256.test(result.panel_id)) {
        lastMirroredRevision = Math.max(lastMirroredRevision, result.revision);
        if (ownership.mirror_pending === true) {
          await ack(adb, result.revision, result.panel_id, options);
        }
      }
    } catch {
      // Best-effort mirror/ack: never fail USB install; HA reconciles on reconnect.
    }
  }
  try {
    const deadline = performance.now() + 120000;
    let status = await read(adb, options);
    if (status?.schema !== 1 || status.supported !== true) return 'unsupported';
    if (status.transaction == null && status.eligible === true &&
        SHA256.test(status.candidate?.sha256 ?? '')) {
      const identity = await readIdentity(adb, options);
      if (!identity || typeof identity !== 'object' || Array.isArray(identity)) {
        return 'policy_unavailable';
      }
      cachedIdentity = identity;
      const check = options?.admit ?? admit;
      const verdict = await check(status, identity);
      if (verdict?.admitted !== true) {
        return typeof verdict?.reason === 'string' && /^[a-z0-9_]{1,48}$/.test(verdict.reason)
          ? verdict.reason : 'policy_unavailable';
      }
      status = await read(adb, { ...options, request: {
        request_id: requestId, artifact_sha256: status.candidate.sha256,
      } });
      await mirrorAndAck(status);
    }
    for (let attempt = 0; ACTIVE.has(status?.transaction?.state) && attempt < attempts && performance.now() < deadline; attempt++) {
      options.ensureCurrent?.();
      await pause(1000);
      options.ensureCurrent?.();
      try {
        status = await read(adb, options);
      } catch {
        // A known active provider can restart native HTTP. Open a fresh read
        // socket on the same authenticated USB transport, without another POST.
        options.ensureCurrent?.();
      }
    }
    await mirrorAndAck(status);
    if (ACTIVE.has(status?.transaction?.state)) return 'unknown';
    return status?.transaction?.state ?? status?.reason ?? 'deferred';
  } catch {
    // The reply may have been lost after admission. Never submit it twice.
    return 'unknown';
  }
}
