import { MAX_RENDERER_BYTES, MAX_GECKO_APK, apkLimit, isRendererAbi, geckoName,
  MAX_FEED_BYTES, buildTagPackageId, buildTagVersionCode, descriptorIdentityValid,
  isBuildTag, isBuildVersionName, isGithubTag, isStableTag } from './release-identity.mjs';
import { exactKeys, fullMatch } from './shared.mjs';

/** Byte-only metadata authentication. This does not validate an APK signing block. */
const KEY = `MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA3LH+db6kzNld/ERP612x
UOOG6TINFvuKJKinQAWi6Gfm2jCmW4plhw+w4vXgP8B8FpY0SLatUVo3EeAi+f1K
EHj0syPi7Sx781o1oc9LicQG4LjWVZPe+m4AkPl9ByopobQwYTXOjaq6ZFpFgAZe
NwQ44hg5o9iVKtxpnnjHEc/m6o9TBySQvxDWF3RxCDyPLNBqhrsgKsDlAyh+dtA8
aJpQsDUJoX42xsRvA1hkRCpnWdEs1Bwfyv0ztlOxj7MxeFrFxWc3mnUyGhsn6rCT
O+ygQ2m7FHp3D5t1+wFIendluEzUC+y9MpUHmoyq/lFrVuA8EOiy1U+z7Lr1vBWf
LQIDAQAB`;
import {
  BUILD_FEED_SCHEMAS, INSTALL_DESCRIPTOR_SCHEMAS, LEGACY_LAUNCH_COMPONENT, LEGACY_PACKAGE_ID,
  PACKAGE_ID, isLaunchComponent,
} from './app-identity.mjs';

const SIGNER = 'ac6193307fb0b70113aae205d7549406f96e063bc5491b67b1d5694a34b0e339';
const FIELDS = ['schema', 'releaseTag', 'versionName', 'versionCode', 'apkName',
  'apkSize', 'apkSha256', 'packageId', 'signerCertificateSha256', 'minSdk',
  'supportedAbis', 'databaseCompatibility', 'launchComponent'].sort();
// The build feed mirrors build_feed.parse_build_feed and _parse_build exactly.
const FEED_CHANNELS = ['maintainer', 'beta'];
const FEED_FIELDS = ['builds', 'channel', 'schema'];
const BUILD_FIELDS = ['apkPath', 'apkSha256', 'apkSize', 'commit', 'databaseCompatibility',
  'launchComponent', 'minSdk', 'packageId', 'published', 'signerCertificateSha256',
  'supportedAbis', 'versionCode', 'versionName'];
const MAX_FEED_BUILDS = 500;
const COMMIT = /^[0-9a-f]{40}$/;
const PUBLISHED = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/;
// The feed's own bound; the descriptor built from the chosen build is then held
// to the stricter install descriptor rule below.
const FEED_DATABASE = /^hapaneld-db:v1:ha-paneld\.db:([1-9][0-9]*):([1-9][0-9]*)$/;
const HASH = /^[0-9a-f]{64}$/;
const ALGORITHM = 'RSASSA-PKCS1-v1_5';
const encoder = new TextEncoder();

export class ReleaseVerificationError extends Error {
  constructor() { super('Release metadata could not be authenticated'); }
}
function requireValid(condition) { if (!condition) throw new ReleaseVerificationError(); }
function bytes(value, maximum, exact = false) {
  requireValid(value instanceof Uint8Array && value.length > 0 &&
    (exact ? value.length === maximum : value.length <= maximum));
  // Snapshot before async work: callers cannot change authenticated input mid-flight.
  return Uint8Array.from(value);
}
function ascii(value) {
  requireValid(value.every((byte) => byte < 128));
  return new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(value);
}
function integer(value, maximum) {
  return Number.isSafeInteger(value) && value >= 1 && value <= maximum;
}
function record(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}
function supportedAbis(value) {
  return Array.isArray(value) && value.length === 2 &&
    value[0] === 'arm64-v8a' && value[1] === 'armeabi-v7a';
}
// Python's json.dumps(sort_keys=True, separators=(",", ":")). Every value a
// valid feed can hold is an ASCII string, a safe integer, a list or an object,
// where both encodings coincide; anything else fails validation regardless.
function canonicalJson(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(',')}]`;
  if (record(value)) {
    return `{${Object.keys(value).sort()
      .map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`).join(',')}}`;
  }
  return JSON.stringify(value);
}
// Test seam only: production callers never pass a key, so neither a URL nor a
// posted message can choose the key that authenticates a release.
async function releaseKey(injected) {
  if (injected === undefined) {
    return crypto.subtle.importKey('spki',
      Uint8Array.from(atob(KEY.replace(/\s/g, '')), (c) => c.charCodeAt(0)),
      { name: ALGORITHM, hash: 'SHA-256' }, false, ['verify']);
  }
  requireValid(injected instanceof CryptoKey && injected.type === 'public' &&
    injected.algorithm.name === ALGORITHM && injected.algorithm.hash.name === 'SHA-256' &&
    injected.usages.includes('verify'));
  return injected;
}

/** Strict parsing only: returned data is NOT authenticated. For format conformance.
 * `allowOldApp` also reads the old app's descriptor, for saved jobs only. */
export function parseUnauthenticatedDescriptor(body, { tag, apkSha256, allowRenderer = false,
  allowOldApp = false }) {
  try {
    requireValid((isGithubTag(tag) || isBuildTag(tag)) && fullMatch(HASH, apkSha256));
    const text = ascii(bytes(body, 4096));
    const d = JSON.parse(text);
    requireValid(record(d));
    const variant = allowRenderer && d.renderer === 'gecko';
    const fields = variant ? [...FIELDS, 'renderer'].sort() : FIELDS;
    requireValid(exactKeys(d, fields));
    requireValid(INSTALL_DESCRIPTOR_SCHEMAS.includes(d.schema) && descriptorIdentityValid(d, tag, apkSha256) &&
      d.apkSha256 === apkSha256 && d.signerCertificateSha256 === SIGNER &&
      (isLaunchComponent(d.packageId, d.launchComponent) || (allowOldApp &&
        d.packageId === LEGACY_PACKAGE_ID && d.launchComponent === LEGACY_LAUNCH_COMPONENT)));
    requireValid(integer(d.apkSize, apkLimit(d)) &&
      integer(d.versionCode, 2147483647) && integer(d.minSdk, 100));
    requireValid(variant ? Array.isArray(d.supportedAbis) && d.supportedAbis.length === 1 &&
      isRendererAbi(d.supportedAbis[0]) : supportedAbis(d.supportedAbis));
    const dbPattern = /^hapaneld-db:v1:ha-paneld\.db:([1-9][0-9]{0,9}):([1-9][0-9]{0,9})$/;
    requireValid(fullMatch(dbPattern, d.databaseCompatibility));
    const db = dbPattern.exec(d.databaseCompatibility);
    requireValid(integer(Number(db[1]), 2147483647) &&
      integer(Number(db[2]), 2147483647) && Number(db[1]) <= Number(db[2]));
    // All accepted strings are ASCII, integers bounded: JS and Python canonical
    // encodings coincide here. Exact comparison also rejects duplicate keys,
    // escaped spellings, floats/exponents, extra whitespace and missing newline.
    const canonical = JSON.stringify(Object.fromEntries(fields.map((k) => [k, d[k]]))) + '\n';
    requireValid(text === canonical);
    Object.freeze(d.supportedAbis);
    return Object.freeze(d);
  } catch { throw new ReleaseVerificationError(); }
}

function feedBuild(entry) {
  requireValid(exactKeys(entry, BUILD_FIELDS));
  requireValid(integer(entry.versionCode, 2147483647) &&
    integer(entry.apkSize, 64 * 1024 * 1024) && integer(entry.minSdk, 100));
  requireValid(fullMatch(HASH, entry.apkSha256) &&
    // Content-addressed: the path can only ever name the bytes the feed signs.
    entry.apkPath === `apks/${entry.apkSha256}.apk` &&
    isBuildVersionName(entry.versionName) && fullMatch(COMMIT, entry.commit) &&
    fullMatch(PUBLISHED, entry.published) &&
    fullMatch(FEED_DATABASE, entry.databaseCompatibility) &&
    typeof entry.packageId === 'string' && typeof entry.launchComponent === 'string' &&
    entry.signerCertificateSha256 === SIGNER &&
    supportedAbis(entry.supportedAbis));
  // Authentic metadata can describe a build this reader cannot install.
  if (entry.packageId !== PACKAGE_ID ||
      !isLaunchComponent(entry.packageId, entry.launchComponent)) return null;
  return entry;
}

// Keep the default metadata independently verifiable. Only the signed companion
// can substitute a single-ABI APK for that exact default release.
async function rendererDescriptor(companion, descriptor, channel, commit, key) {
  if (!companion) return descriptor;
  const { manifest, signature, abi } = companion;
  requireValid(await crypto.subtle.verify(ALGORITHM, key, signature, manifest));
  const text = ascii(manifest);
  const doc = JSON.parse(text);
  requireValid(exactKeys(doc, FEED_FIELDS) && doc.schema === 'panel-assistant-renderers-v1' &&
    doc.channel === channel && Array.isArray(doc.builds) && doc.builds.length <= MAX_FEED_BUILDS &&
    text === `${canonicalJson(doc)}\n`);
  const seen = new Set();
  let selected;
  for (const group of doc.builds) {
    requireValid(exactKeys(group, ['defaultSha256', 'packageId', 'versionCode', 'versionName', 'commit', 'variants']) &&
      fullMatch(HASH, group.defaultSha256) && !seen.has(group.defaultSha256) && fullMatch(COMMIT, group.commit) &&
      group.packageId === PACKAGE_ID && integer(group.versionCode, 2147483647) && isBuildVersionName(group.versionName) &&
      Array.isArray(group.variants) && group.variants.length === 2);
    seen.add(group.defaultSha256);
    const abis = new Set();
    for (const v of group.variants) {
      requireValid(exactKeys(v, ['renderer', 'abi', 'apkPath', 'apkSize', 'apkSha256', 'signerCertificateSha256',
        'minSdk', 'protocolMin', 'protocolMax']) &&
        v.renderer === 'gecko' && isRendererAbi(v.abi) && !abis.has(v.abi) && integer(v.apkSize, MAX_GECKO_APK) &&
        fullMatch(HASH, v.apkSha256) && !seen.has(v.apkSha256) && v.signerCertificateSha256 === SIGNER &&
        integer(v.minSdk, 100) && integer(v.protocolMin, v.protocolMax) && integer(v.protocolMax, 2147483647) &&
        v.apkPath === (channel === 'release' ? geckoName(descriptor.releaseTag, v.abi) : `apks/${v.apkSha256}.apk`));
      abis.add(v.abi);
      seen.add(v.apkSha256);
      if (group.defaultSha256 !== descriptor.apkSha256 || v.abi !== abi) continue;
      requireValid(group.packageId === descriptor.packageId && group.versionName === descriptor.versionName &&
        group.versionCode === descriptor.versionCode && (!commit || group.commit === commit));
      selected = { ...descriptor, renderer: 'gecko', supportedAbis: [abi], apkSize: v.apkSize,
        minSdk: v.minSdk, apkSha256: v.apkSha256, apkName: v.apkPath.split('/').pop() };
    }
  }
  requireValid(selected);
  return parseUnauthenticatedDescriptor(encoder.encode(`${canonicalJson(selected)}\n`),
    { tag: descriptor.releaseTag, apkSha256: selected.apkSha256, allowRenderer: true });
}

// The feed is authenticated as exact bytes, then held to its closed canonical
// shape. The chosen build becomes the same v1 descriptor a GitHub release
// carries, so everything after this point handles both alike.
async function verifyFeedBundle(bundle, expectedTag, verificationKey, companion) {
  requireValid(exactKeys(bundle, ['feed', 'feedSignature', 'tag']) && bundle.tag === expectedTag);
  const code = buildTagVersionCode(expectedTag);
  requireValid(code !== null);
  const feed = bytes(bundle.feed, MAX_FEED_BYTES);
  const signature = bytes(bundle.feedSignature, 256, true);
  const key = await releaseKey(verificationKey);
  requireValid(await crypto.subtle.verify(ALGORITHM, key, signature, feed));
  const text = ascii(feed);
  const document = JSON.parse(text);
  requireValid(exactKeys(document, FEED_FIELDS) && BUILD_FEED_SCHEMAS.includes(document.schema) &&
    FEED_CHANNELS.includes(document.channel) && Array.isArray(document.builds) &&
    document.builds.length <= MAX_FEED_BUILDS);
  requireValid(text === `${canonicalJson(document)}\n`);
  const builds = document.builds.map(feedBuild).filter((build) => build !== null);
  requireValid(new Set(builds.map((build) => `${build.versionCode}:${build.packageId}`)).size === builds.length);
  const packageId = buildTagPackageId(expectedTag);
  const build = builds.find((candidate) => candidate.versionCode === code && candidate.packageId === packageId);
  requireValid(build);
  const descriptor = {
    apkName: `${build.apkSha256}.apk`, apkSha256: build.apkSha256, apkSize: build.apkSize,
    databaseCompatibility: build.databaseCompatibility, launchComponent: build.launchComponent,
    minSdk: build.minSdk, packageId: build.packageId, releaseTag: expectedTag,
    schema: INSTALL_DESCRIPTOR_SCHEMAS[0], signerCertificateSha256: build.signerCertificateSha256,
    supportedAbis: build.supportedAbis, versionCode: build.versionCode, versionName: build.versionName,
  };
  // The job store re-reads this exact descriptor later: prove now that it will.
  const canonical = `${JSON.stringify(Object.fromEntries(FIELDS.map((k) => [k, descriptor[k]])))}\n`;
  const base = parseUnauthenticatedDescriptor(encoder.encode(canonical), { tag: expectedTag, apkSha256: build.apkSha256 });
  return rendererDescriptor(companion, base, document.channel, build.commit, key);
}

async function verifyGithubBundle(bundle, expectedRcTag, verificationKey, companion) {
  const { tag } = bundle;
  requireValid(isGithubTag(tag) && (expectedRcTag === null ? isStableTag(tag) :
    isGithubTag(expectedRcTag) && tag === expectedRcTag));
  const checksum = bytes(bundle.checksum, 512);
  const checksumSignature = bytes(bundle.checksumSignature, 256, true);
  const descriptor = bytes(bundle.descriptor, 4096);
  const descriptorSignature = bytes(bundle.descriptorSignature, 256, true);
  const key = await releaseKey(verificationKey);
  requireValid(await crypto.subtle.verify(ALGORITHM, key, checksumSignature, checksum));
  requireValid(await crypto.subtle.verify(ALGORITHM, key, descriptorSignature, descriptor));
  const line = ascii(checksum);
  const hash = line.slice(0, 64);
  requireValid(fullMatch(HASH, hash));
  // The signed checksum names the one APK the signed descriptor names: its
  // apkName is already bound to this tag, this app's asset name.
  const authenticated = parseUnauthenticatedDescriptor(descriptor, { tag, apkSha256: hash });
  requireValid(line === `${hash}  ${authenticated.apkName}\n`);
  return rendererDescriptor(companion, authenticated, 'release', null, key);
}

/** Authenticate the signed metadata and cross-bind exact tag, checksum and descriptor.
 * Stable releases are default; an RC or a feed build requires its explicit
 * expectedRcTag, and a build tag accepts only a signed feed bundle.
 * The caller supplies bytes, not URLs. No release discovery or network trust is implied.
 * `verificationKey` replaces the embedded release key in tests only.
 */
export async function verifyReleaseBundle(bundle, { expectedRcTag = null } = {}, verificationKey = undefined) {
  try {
    const { rendererManifest, rendererSignature, rendererAbi, ...base } = bundle;
    const companion = rendererManifest === undefined && rendererSignature === undefined && rendererAbi === undefined
      ? null : { manifest: bytes(rendererManifest, MAX_RENDERER_BYTES),
        signature: bytes(rendererSignature, 256, true), abi: rendererAbi };
    const authenticated = expectedRcTag !== null && isBuildTag(expectedRcTag)
      ? await verifyFeedBundle(base, expectedRcTag, verificationKey, companion)
      : await verifyGithubBundle(base, expectedRcTag, verificationKey, companion);
    return Object.freeze({ kind: 'authenticated-release-metadata', descriptor: authenticated });
  } catch { throw new ReleaseVerificationError(); }
}
