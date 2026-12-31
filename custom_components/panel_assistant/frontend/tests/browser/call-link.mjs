import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { chromium } from 'playwright-core';

// The caller's browser with its own microphone, and the panel at the other end: a second connection that speaks as
// go2rtc does, through a Home Assistant connection the test holds. Run: node tests/browser/call-link.mjs (CHROME may
// name the Chromium binary).
/* global openLink */
const link = (await readFile(new URL('../../src/call-link.mjs', import.meta.url), 'utf8')).replaceAll('export ', '');
const browser = await chromium.launch({
  executablePath: process.env.CHROME || '/usr/bin/chromium',
  args: ['--no-sandbox', '--autoplay-policy=no-user-gesture-required', '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream', '--disable-features=WebRtcHideLocalIpsWithMdns'],
});
test.after(() => browser.close());

function panel() {
  const seen = window.seen = { sent: [], dropped: 0, caller: 0, far: 0, unsubscribed: 0, connected: 0, ended: 0 };
  const level = (track, key, context) => {
    const sound = new Audio(); sound.muted = true; sound.srcObject = new MediaStream([track]); sound.play();
    const meter = context.createAnalyser(), samples = new Float32Array(meter.fftSize);
    context.createMediaStreamSource(sound.srcObject).connect(meter);
    setInterval(() => { meter.getFloatTimeDomainData(samples); for (const v of samples) seen[key] = Math.max(seen[key], Math.abs(v)); }, 50);
  };
  let far, kept = false;
  window.connection = {
    async sendMessagePromise(message) {
      seen.sent.push(message);
      if (message.type === 'camera/webrtc/get_client_config') return { configuration: {} };
      // As Home Assistant does with one for a session it has named and not kept yet.
      if (kept) await far.addIceCandidate(message.candidate); else seen.dropped++;
    },
    async subscribeMessage(callback, message, options) {
      seen.sent.push(message); seen.options = options; kept = false;
      if (window.refuse) { callback({ type: 'error', code: 'webrtc_offer_failed', message: 'codecs not matched' }); return () => {}; }
      callback({ type: 'session', session_id: 'one' });
      far = window.far = new RTCPeerConnection();
      far.onicecandidate = e => e.candidate && callback({ type: 'candidate', candidate: e.candidate.toJSON() });
      const context = new AudioContext(), room = context.createMediaStreamDestination(), tone = context.createOscillator();
      tone.connect(room); tone.start();
      far.ontrack = e => level(e.track, 'caller', context);
      await far.setRemoteDescription({ type: 'offer', sdp: message.offer });
      far.getTransceivers()[0].direction = 'sendrecv';
      far.getTransceivers()[0].sender.replaceTrack(room.stream.getAudioTracks()[0]);
      await far.setLocalDescription();
      kept = true;
      callback({ type: 'answer', answer: far.localDescription.sdp });
      return () => { seen.unsubscribed++; };
    },
  };
  window.dial = async () => {
    window.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    window.player = new Audio();
    if (window.silent) window.player.play = () => Promise.reject(new DOMException('', 'NotAllowedError'));
    const context = new AudioContext();
    window.close_ = openLink(window.connection, 'camera.hall_intercom', window.stream, window.player, {
      connected: () => { seen.connected++; level(window.player.srcObject.getAudioTracks()[0], 'far', context); }, ended: () => { seen.ended++; },
    });
  };
}

async function open() {
  const page = await browser.newPage();
  await page.route('https://call.test/', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html>' }));
  await page.goto('https://call.test/');
  await page.addScriptTag({ content: link });
  await page.evaluate(panel);
  return page;
}

test('both voices run once the panel answers, in mu-law first, and the close is silent', async () => {
  const page = await open();
  await page.evaluate(() => window.dial());
  await page.waitForFunction(() => window.seen.connected && window.seen.caller > 0.1 && window.seen.far > 0.1, null, { timeout: 15000 });
  const { sent, options, dropped } = await page.evaluate(() => window.seen);
  assert.equal(dropped, 0, 'the caller\'s addresses all reach the panel');
  assert.deepEqual(sent.slice(0, 2).map(message => [message.type, message.entity_id]), [
    ['camera/webrtc/get_client_config', 'camera.hall_intercom'], ['camera/webrtc/offer', 'camera.hall_intercom']]);
  assert.deepEqual(options, { resubscribe: false });
  assert.deepEqual(sent[1].offer.match(/m=audio \d+ \S+ (\d+) (\d+)/).slice(1), ['0', '8'], 'mu-law, then A-law');
  assert.ok(sent.slice(2).every(message => message.type === 'camera/webrtc/candidate' && message.session_id === 'one'));
  await page.evaluate(() => { window.close_(); window.close_(); });
  await page.waitForTimeout(300);
  assert.deepEqual(await page.evaluate(() => [window.seen.unsubscribed, window.seen.ended, window.player.srcObject]), [1, 0, null]);
  await page.close();
});

test('a panel that takes no sound, and one that goes away, each end it once', async () => {
  const page = await open();
  await page.evaluate(() => { window.refuse = true; return window.dial(); });
  await page.waitForFunction(() => window.seen.ended === 1);
  await page.evaluate(() => { window.refuse = false; return window.dial(); });
  await page.waitForFunction(() => window.seen.connected === 1, null, { timeout: 15000 });
  await page.evaluate(() => window.far.close());
  await page.waitForFunction(() => window.seen.ended === 2, null, { timeout: 25000 });
  assert.equal(await page.evaluate(() => window.seen.connected), 1);
  await page.close();
});

test('a browser that will not play the other end ends it, and takes the microphone off the line', async () => {
  const page = await open();
  await page.evaluate(() => { window.silent = true; return window.dial(); });
  await page.waitForFunction(() => window.seen.ended && window.seen.unsubscribed, null, { timeout: 8000 });
  await page.waitForTimeout(1000);
  assert.deepEqual(await page.evaluate(() => [window.seen.ended, window.seen.unsubscribed, window.seen.caller, window.player.srcObject]), [1, 1, 0, null]);
  await page.close();
});
