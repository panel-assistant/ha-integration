import { readUsbPanelIdentity, readUsbWebView } from './usb-health.mjs';

const ACTIVE = new Set(['downloading', 'verified', 'installing']);

// The app owns every binary and the durable receipt. A receipt found on a
// resumed installation is only observed; a fresh retry belongs to HA Repairs.
export async function provisionUsbWebView(adb, requestId, options, {
  read = readUsbWebView, readIdentity = readUsbPanelIdentity,
  pause = ms => new Promise(resolve => setTimeout(resolve, ms)),
  attempts = 120, admit = async () => ({ admitted: false, reason: 'policy_unavailable' }),
} = {}) {
  try {
    const deadline = performance.now() + 120000;
    let status = await read(adb, options);
    if (status?.schema !== 1 || status.supported !== true) return 'unsupported';
    if (status.transaction == null && status.eligible === true &&
        /^[0-9a-f]{64}$/.test(status.candidate?.sha256 ?? '')) {
      const identity = await readIdentity(adb, options);
      if (!identity || typeof identity !== 'object' || Array.isArray(identity)) {
        return 'policy_unavailable';
      }
      const check = options?.admit ?? admit;
      const verdict = await check(status, identity);
      if (verdict?.admitted !== true) {
        return typeof verdict?.reason === 'string' && /^[a-z0-9_]{1,48}$/.test(verdict.reason)
          ? verdict.reason : 'policy_unavailable';
      }
      status = await read(adb, { ...options, request: {
        request_id: requestId, artifact_sha256: status.candidate.sha256,
      } });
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
    if (ACTIVE.has(status?.transaction?.state)) return 'unknown';
    return status?.transaction?.state ?? status?.reason ?? 'deferred';
  } catch {
    // The reply may have been lost after admission. Never submit it twice.
    return 'unknown';
  }
}
