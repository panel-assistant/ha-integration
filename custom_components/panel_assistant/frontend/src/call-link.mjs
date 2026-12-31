// The browser's side of a call: its microphone to a panel's Intercom camera and that panel's sound back, over
// Home Assistant's own WebRTC. A panel's own dashboard never uses this: there the app carries the sound.
const CONNECT_MS = 12000;
// A drop on the network that mends itself is not the end.
const DROPPED_MS = 5000;

// Mu-law before A-law: go2rtc repacks A-law into pieces of 128 ms on its way to a panel, and passes mu-law on.
function preferMuLaw(transceiver) {
  const codecs = globalThis.RTCRtpSender?.getCapabilities?.('audio')?.codecs;
  if (!codecs || !transceiver.setCodecPreferences) return;
  const rank = ({ mimeType }) => ['audio/PCMU', 'audio/PCMA'].indexOf(mimeType) >>> 0;
  transceiver.setCodecPreferences([...codecs].sort((a, b) => rank(a) - rank(b)));
}

// Opens the link and returns what closes it. `connected` is called once the voices run, `ended` once if the link
// fails or is lost; neither is called after the close.
export function openLink(connection, entity_id, stream, player, { connected, ended }) {
  let peer, subscription, session, dropped, kept = false, closed = false;
  // Home Assistant names the session before it keeps it, and drops a candidate that comes in between.
  const early = [];
  const close = () => {
    if (closed) return;
    closed = true;
    clearTimeout(patience);
    clearTimeout(dropped);
    peer?.close();
    player.srcObject = null;
    subscription?.then(unsubscribe => unsubscribe()).catch(() => {});
  };
  const lost = () => {
    if (closed) return;
    close();
    ended();
  };
  const patience = setTimeout(lost, CONNECT_MS);
  const tell = candidate => {
    connection.sendMessagePromise({ type: 'camera/webrtc/candidate', entity_id, session_id: session, candidate: candidate.toJSON() }).catch(() => {});
  };
  let answer;
  const answered = new Promise(resolve => { answer = resolve; });
  const hear = event => {
    if (closed) return;
    if (event.type === 'session') session = event.session_id;
    else if (event.type === 'answer') {
      kept = true;
      early.splice(0).forEach(tell);
      peer.setRemoteDescription({ type: 'answer', sdp: event.answer }).then(answer, lost);
    }
    // One that arrives before the answer waits for it.
    else if (event.type === 'candidate') answered.then(() => peer.addIceCandidate(event.candidate)).catch(() => {});
    else if (event.type === 'error') lost();
  };
  (async () => {
    const { configuration } = await connection.sendMessagePromise({ type: 'camera/webrtc/get_client_config', entity_id });
    if (closed) return;
    peer = new RTCPeerConnection(configuration);
    peer.ontrack = ({ track }) => {
      player.srcObject = new MediaStream([track]);
      // Nobody may be heard who cannot hear.
      player.play().catch(lost);
    };
    peer.onicecandidate = ({ candidate }) => {
      if (!candidate?.candidate) return;
      if (kept) tell(candidate); else early.push(candidate);
    };
    peer.onconnectionstatechange = () => {
      clearTimeout(dropped);
      if (closed) return;
      if (peer.connectionState === 'connected') { clearTimeout(patience); connected(); }
      else if (peer.connectionState === 'disconnected') dropped = setTimeout(lost, DROPPED_MS);
      else if (peer.connectionState === 'failed') lost();
    };
    preferMuLaw(peer.addTransceiver(stream.getAudioTracks()[0], { direction: 'sendrecv', streams: [stream] }));
    await peer.setLocalDescription();
    if (closed) return;
    // Never repeated after a reconnect: the panel would hear the caller twice.
    subscription = connection.subscribeMessage(hear, { type: 'camera/webrtc/offer', entity_id, offer: peer.localDescription.sdp }, { resubscribe: false });
    await subscription;
  })().catch(lost);
  return close;
}
