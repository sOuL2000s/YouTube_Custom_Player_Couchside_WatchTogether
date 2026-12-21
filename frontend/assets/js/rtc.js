// Voice, camera and screen sharing for rooms (WebRTC, peer to peer).
//
// Everybody who publishes something connects directly to everybody else in the room ("mesh"): audio and video
// never pass through our server, which only relays the small signalling messages (offers / answers / ICE
// candidates) over the room channel. That keeps it free for everybody and private by design.
//
// * Connections are created lazily: nobody is connected until somebody turns a microphone, camera or screen on.
// * Negotiation uses the "perfect negotiation" pattern so that two people starting at the same moment, or
//   changing devices while the other one does too, never deadlock. The member with the smaller id is "polite".
// * Microphone and camera are fully released when switched off (the browser's recording light goes out).
// * No DOM rendering in here except the hidden <audio> elements that actually play what others say; callui.js
//   draws everything people see.
import { emit, on } from './state.js';
import { R, sendRtc, sendMedia, iceServers, iceHasRelay, iceInfo, memberName, voiceEngine, voiceProblem } from './room.js';
import { createSfu } from './sfu.js';
import { store } from './util.js';
import { toast } from './toast.js';

// ------------------------------------------------------------------ state --
export const C = {
  mic: false, cam: false, screen: false,
  speaking: new Set(),          // member ids currently talking (including me)
  level: 0,                     // my own input level 0..1 (for the little meter)
  needsGesture: false,          // the browser blocked audio playback until a click
  micId: store.get('ytp.micId') || '',
  camId: store.get('ytp.camId') || '',
  speakerId: store.get('ytp.speakerId') || '',
  volume: Math.max(0, Math.min(1, Number(store.get('ytp.callVolume', 1)))),
};

const local = { mic: null, cam: null, screenV: null, screenA: null, camStream: null, screenStream: null };
const peers = new Map();        // mid -> Peer
const audioEls = new Map();     // stream id -> <audio>
const polls = { timer: null };
const relayOnly = new Set();     // members I connect to through the TURN relay only (direct attempts kept failing)
const warned = new Set();        // members I have already explained a failed connection for
let audioCtx = null;

// ---- LiveKit engine (see sfu.js): chosen by the server for the whole room, never per person
let sfuEngine = null;
const useSfu = () => voiceEngine() === 'livekit';
function sfu() {
  if (!sfuEngine) {
    sfuEngine = createSfu({
      changed: () => changed(),
      audioIn: (mid, stream, screen) => { attachAudio(mid, stream); watchLevel(mid, stream, { screen }); },
      audioOut: (mid) => { for (const [key, el] of [...audioEls]) if (key.startsWith(`${mid}|`)) { el.srcObject = null; el.remove(); audioEls.delete(key); } unwatchLevel(`${mid}|`); C.speaking.delete(mid); },
      notify: (text) => toast(text, { timeout: 4500 }),
    });
  }
  return sfuEngine;
}

export const supports = {
  media: () => !!navigator.mediaDevices?.getUserMedia,
  screen: () => !!navigator.mediaDevices?.getDisplayMedia && !/Android|iPhone|iPad/i.test(navigator.userAgent),
  sinkId: () => typeof HTMLMediaElement !== 'undefined' && 'setSinkId' in HTMLMediaElement.prototype,
};

const changed = () => emit('call:update');
const myMedia = () => ({
  mic: C.mic, cam: C.cam, screen: C.screen,
  camSid: local.camStream && (C.mic || C.cam) ? local.camStream.id : null,
  screenSid: local.screenStream && C.screen ? local.screenStream.id : null,
});
const announce = () => sendMedia(myMedia());

/** Every remote member's streams, newest information first: { camStream, screenStream } by member id. */
export function remoteStreams(mid) {
  if (useSfu()) return sfu().remote(mid);
  const p = peers.get(mid);
  const media = R.members.find((x) => x.mid === mid)?.media || {};
  const out = { camStream: null, screenStream: null };
  if (!p) return out;
  const rest = [];
  for (const [sid, stream] of p.streams) {
    if (media.screenSid && sid === media.screenSid) out.screenStream = stream;
    else if (media.camSid && sid === media.camSid) out.camStream = stream;
    else rest.push(stream);
  }
  // announcements can arrive a moment after the media itself: until then the first stream is the voice/camera one
  if (!out.camStream) out.camStream = rest.shift() || null;
  if (!out.screenStream && media.screen) out.screenStream = rest.shift() || null;
  return out;
}
export const localStreams = () => ({ camStream: local.camStream, screenStream: local.screenStream });
export const peerState = (mid) => (useSfu() ? sfu().info(mid).state : peers.get(mid)?.pc.connectionState || 'none');

// -------------------------------------------------------------- errors ------
function explain(err, what) {
  const n = err?.name || '';
  if (!supports.media() && what !== 'screen') return 'Voice and video need a secure connection (https) and a modern browser.';
  if (n === 'NotAllowedError' || n === 'SecurityError') {
    return what === 'screen' ? 'Screen sharing was cancelled or blocked.' : `Allow ${what === 'cam' ? 'camera' : 'microphone'} access in your browser's address bar, then try again.`;
  }
  if (n === 'NotFoundError' || n === 'OverconstrainedError') return what === 'cam' ? 'No camera was found.' : 'No microphone was found.';
  if (n === 'NotReadableError' || n === 'AbortError') return `Your ${what === 'cam' ? 'camera' : 'microphone'} is being used by another app.`;
  return 'Could not start that. Please try again.';
}

// --------------------------------------------------------------- devices ----
const AUDIO = () => ({ echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: { ideal: 1 }, ...(C.micId ? { deviceId: { ideal: C.micId } } : {}) });

/** getUserMedia that does not give up on the first refusal: a missing saved device or an unsupported constraint falls back to plain defaults. */
async function getMedia(kind) {
  const attempts = kind === 'audio'
    ? [{ audio: AUDIO() }, { audio: { echoCancellation: true, noiseSuppression: true } }, { audio: true }]
    : [{ video: VIDEO() }, { video: { width: { ideal: 480 }, frameRate: { ideal: 15 } } }, { video: true }];
  let last;
  for (const constraints of attempts) {
    try { return await navigator.mediaDevices.getUserMedia(constraints); }
    catch (err) {
      last = err;
      if (!['OverconstrainedError', 'NotFoundError', 'NotReadableError', 'AbortError', 'TypeError'].includes(err?.name)) throw err;   // permission problems will not get better with other constraints
      if (err.name === 'NotFoundError' && C[kind === 'audio' ? 'micId' : 'camId']) { C[kind === 'audio' ? 'micId' : 'camId'] = ''; }   // the saved device is gone
    }
  }
  throw last;
}
const VIDEO = () => ({ width: { ideal: 640 }, height: { ideal: 360 }, frameRate: { ideal: 24, max: 30 }, ...(C.camId ? { deviceId: { ideal: C.camId } } : {}) });

export async function listDevices() {
  try {
    const all = await navigator.mediaDevices.enumerateDevices();
    return {
      mics: all.filter((d) => d.kind === 'audioinput'),
      cams: all.filter((d) => d.kind === 'videoinput'),
      speakers: all.filter((d) => d.kind === 'audiooutput'),
    };
  } catch { return { mics: [], cams: [], speakers: [] }; }
}

export async function chooseMic(id) {
  C.micId = id; store.set('ytp.micId', id);
  if (C.mic) { await stopMic(); await startMic(); }
}
export async function chooseCam(id) {
  C.camId = id; store.set('ytp.camId', id);
  if (C.cam) { await stopCam(); await startCam(); }
}
export function chooseSpeaker(id) {
  C.speakerId = id; store.set('ytp.speakerId', id);
  audioEls.forEach((el) => { try { el.setSinkId?.(id); } catch { /* unsupported */ } });
}
export function setCallVolume(v) {
  C.volume = Math.max(0, Math.min(1, v)); store.set('ytp.callVolume', C.volume);
  audioEls.forEach((el) => { el.volume = C.volume; });
}

// ---------------------------------------------------- local media on/off ----
function ensureCamStream() {
  if (!local.camStream) local.camStream = new MediaStream();
  return local.camStream;
}

export async function startMic() {
  if (C.mic) return true;
  if (!R.code) return false;
  await iceServers();
  if (!supports.media()) { toast(explain(null, 'mic'), { timeout: 6000 }); return false; }
  try {
    resumeAudio();
    const s = await getMedia('audio');
    const track = s.getAudioTracks()[0];
    track.onended = () => { if (local.mic === track) { stopMic().then(() => { toast('Your microphone was disconnected. Trying another one…', { timeout: 3000 }); C.micId = ''; return startMic(); }); } };
    local.mic = track;
    ensureCamStream().addTrack(track);
    C.mic = true;
    watchLevel('me', ensureCamStream());
    publish('mic', track, local.camStream);
    announce(); changed();
    return true;
  } catch (err) {
    toast(explain(err, 'mic'), { timeout: 7000 });
    return false;
  }
}

export async function stopMic() {
  if (!local.mic) { C.mic = false; return; }
  const track = local.mic;
  local.mic = null; C.mic = false;
  track.onended = null;
  try { local.camStream?.removeTrack(track); } catch { /* ignore */ }
  track.stop();
  unpublish('mic');
  unwatchLevel('me');
  C.speaking.delete(R.mid); C.level = 0;
  announce(); changed();
}

export async function startCam() {
  if (C.cam) return true;
  if (!R.code) return false;
  await iceServers();
  if (!supports.media()) { toast(explain(null, 'cam'), { timeout: 6000 }); return false; }
  try {
    const s = await getMedia('video');
    const track = s.getVideoTracks()[0];
    track.onended = () => { if (local.cam === track) { stopCam(); toast('Your camera was disconnected.'); } };
    try { track.contentHint = 'motion'; } catch { /* optional */ }
    local.cam = track;
    ensureCamStream().addTrack(track);
    C.cam = true;
    publish('cam', track, local.camStream);
    announce(); changed();
    return true;
  } catch (err) {
    toast(explain(err, 'cam'), { timeout: 7000 });
    return false;
  }
}

export async function stopCam() {
  if (!local.cam) { C.cam = false; return; }
  const track = local.cam;
  local.cam = null; C.cam = false;
  track.onended = null;
  try { local.camStream?.removeTrack(track); } catch { /* ignore */ }
  track.stop();
  unpublish('cam');
  announce(); changed();
}

export async function startScreen() {
  if (C.screen) return true;
  if (!R.code) return false;
  await iceServers();
  if (!supports.screen()) { toast('Screen sharing is not available in this browser. Try Chrome, Edge or Firefox on a computer.', { timeout: 6000 }); return false; }
  try {
    const s = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: { ideal: 15, max: 30 }, width: { ideal: 1920 }, height: { ideal: 1080 }, cursor: 'always' }, audio: true });
    const v = s.getVideoTracks()[0];
    const a = s.getAudioTracks()[0] || null;
    if (!v) { s.getTracks().forEach((t) => t.stop()); return false; }
    v.onended = () => stopScreen();               // the browser's own "Stop sharing" button
    try { v.contentHint = a ? 'motion' : 'detail'; } catch { /* optional */ }
    local.screenV = v; local.screenA = a;
    local.screenStream = new MediaStream([v, ...(a ? [a] : [])]);
    C.screen = true;
    publish('screenV', v, local.screenStream);
    if (a) publish('screenA', a, local.screenStream);
    announce(); changed();
    return true;
  } catch (err) {
    if (err?.name !== 'NotAllowedError') toast(explain(err, 'screen'), { timeout: 6000 });
    return false;
  }
}

export async function stopScreen() {
  if (!C.screen) return;
  C.screen = false;
  for (const t of [local.screenV, local.screenA]) { if (t) { t.onended = null; t.stop(); } }
  unpublish('screenV', true); unpublish('screenA', true);
  local.screenV = local.screenA = local.screenStream = null;
  announce(); changed();
}

export const toggleMic = () => (C.mic ? stopMic() : startMic());
export const toggleCam = () => (C.cam ? stopCam() : startCam());
export const toggleScreen = () => (C.screen ? stopScreen() : startScreen());

// --------------------------------------------------------------- peers ------
class Peer {
  constructor(mid, pc) {
    this.mid = mid;
    this.pc = pc;
    this.polite = R.mid < mid;
    this.makingOffer = false;
    this.ignoreOffer = false;
    this.senders = {};           // 'mic' | 'cam' | 'screenV' | 'screenA' -> RTCRtpSender
    this.streams = new Map();    // remote stream id -> MediaStream
    this.pendingIce = [];
    this.chain = Promise.resolve();
    this.quality = 1;            // 0.12..1: share of the nominal video bitrate this link can carry right now
    this.good = 0;               // consecutive clean measurements (to climb back up)
    this.bad = 0;                // consecutive bad measurements (to drop video entirely when audio is at risk)
    this.videoOff = false;
    this.recoveries = 0;
    this.stats = { loss: 0, rtt: 0 };
    this.timers = {};
    this.startedAt = Date.now();
    this.remoteFp = null;        // DTLS fingerprint of the other browser's current session (a reload changes it)
    this.path = null;            // 'direct' | 'relay' once connected
    this.rx = { bytes: 0, stale: 0 };   // audio bytes received so far / measurements in a row without any new audio
    this.hearing = null;         // true: their voice is arriving; false: they say they talk but nothing arrives; null: n/a
  }
}

function publish(kind, track, stream) {
  if (useSfu()) { sfu().publish(kind, track); return; }
  for (const p of peers.values()) addTrackTo(p, kind, track, stream);
  connectEveryone();                       // idempotent: reaches the members I am not connected to yet
  tune();
}

function addTrackTo(p, kind, track, stream) {
  const existing = p.senders[kind];
  try {
    if (existing && p.pc.getSenders().includes(existing)) existing.replaceTrack(track).catch(() => {});
    else p.senders[kind] = p.pc.addTrack(track, stream);
  } catch (err) { console.warn('addTrack', err); }
}

function unpublish(kind, remove = false) {
  if (useSfu()) { sfu().unpublish(kind); return; }
  for (const p of peers.values()) {
    const s = p.senders[kind];
    if (!s) continue;
    try {
      if (remove) { p.pc.removeTrack(s); delete p.senders[kind]; }
      else s.replaceTrack(null).catch(() => {});
    } catch { /* connection already closed */ }
  }
  tune();
}

/** Start connections to everyone in the room (only called once somebody has something to send). */
function connectEveryone() {
  if (useSfu()) return;
  for (const m of R.members) if (m.mid !== R.mid && m.online) ensurePeer(m.mid);
}

async function ensurePeer(mid, { recv = false } = {}) {
  let p = peers.get(mid);
  if (p) return p;
  const servers = await iceServers();
  p = peers.get(mid);                                  // another call may have created it while we waited
  if (p) return p;
  const pc = new RTCPeerConnection({ iceServers: servers, bundlePolicy: 'max-bundle', iceCandidatePoolSize: 4, iceTransportPolicy: relayOnly.has(mid) && iceHasRelay() ? 'relay' : 'all' });
  p = new Peer(mid, pc);
  peers.set(mid, p);

  pc.onicecandidate = ({ candidate }) => { sendRtc(mid, 'ice', candidate ? candidate.toJSON() : null); };
  pc.onnegotiationneeded = async () => {
    try {
      p.makingOffer = true;
      const offer = await pc.createOffer();
      if (pc.signalingState !== 'stable') return;                           // an answer / offer arrived meanwhile: perfect negotiation will retry
      await pc.setLocalDescription({ type: offer.type, sdp: tuneSdp(offer.sdp) });
      sendRtc(mid, 'offer', pc.localDescription.toJSON());
    } catch (err) {
      console.warn('negotiation', err);
      try { await pc.setLocalDescription(); sendRtc(mid, 'offer', pc.localDescription.toJSON()); } catch { /* the next change retries */ }
    } finally { p.makingOffer = false; }
  };
  pc.ontrack = (ev) => {
    const stream = ev.streams[0] || new MediaStream([ev.track]);
    p.streams.set(stream.id, stream);
    if (ev.track.kind === 'audio') { attachAudio(mid, stream); watchLevel(mid, stream); }
    stream.onremovetrack = () => { if (!stream.getTracks().length) dropStream(p, stream); changed(); };
    ev.track.onunmute = changed;
    changed();
  };
  pc.onconnectionstatechange = () => {
    const st = pc.connectionState;
    clearTimeout(p.timers.recover);
    if (st === 'connected') { p.recoveries = 0; warned.delete(mid); }
    else if (st === 'disconnected') p.timers.recover = setTimeout(() => recover(p), 2500);       // a short blip often heals by itself
    else if (st === 'failed') recover(p);
    changed();
  };
  pc.oniceconnectionstatechange = () => {
    if (pc.iceConnectionState === 'failed') recover(p);
  };

  // give the new peer everything I am publishing
  if (local.mic) addTrackTo(p, 'mic', local.mic, local.camStream);
  if (local.cam) addTrackTo(p, 'cam', local.cam, local.camStream);
  if (local.screenV) addTrackTo(p, 'screenV', local.screenV, local.screenStream);
  if (local.screenA) addTrackTo(p, 'screenA', local.screenA, local.screenStream);
  // nothing of mine to send but I want to hear them (after "Reconnect audio"): ask for their voice and video
  if (recv && !p.pc.getTransceivers().length) {
    try { p.pc.addTransceiver('audio', { direction: 'recvonly' }); p.pc.addTransceiver('video', { direction: 'recvonly' }); } catch { /* old browser */ }
  }
  tune();
  return p;
}

function dropStream(p, stream) {
  p.streams.delete(stream.id);
  const key = `${p.mid}|${stream.id}`;
  const el = audioEls.get(key);
  if (el) { el.srcObject = null; el.remove(); audioEls.delete(key); }
  unwatchLevel(`${p.mid}|${stream.id}`);
}

function closePeer(mid) {
  const p = peers.get(mid);
  if (!p) return;
  peers.delete(mid);
  Object.values(p.timers).forEach(clearTimeout);
  for (const stream of [...p.streams.values()]) dropStream(p, stream);
  unwatchLevel(`${mid}|`);
  C.speaking.delete(mid);
  try { p.pc.onicecandidate = p.pc.onnegotiationneeded = p.pc.ontrack = p.pc.onconnectionstatechange = null; p.pc.close(); } catch { /* ignore */ }
  changed();
}

// ----------------------------------------------------------- signalling -----
/** An offer / answer / candidate from another member. Handled strictly one after the other per peer. */
const fingerprintOf = (sdp) => /a=fingerprint:(\S+ \S+)/i.exec(sdp || '')?.[1] || null;

async function onSignal({ from, kind, data }) {
  if (!R.code || !from || from === R.mid) return;
  const old = peers.get(from);
  if (old && kind === 'offer') {
    // The other side reloaded, rejoined or crashed: its old connection can never recover. A brand-new browser session
    // has a different DTLS fingerprint, and applying its offer to our old connection would fail silently (video
    // plays, voice never arrives), so start clean. (A plain ICE restart keeps the fingerprint and is left alone.)
    const fp = fingerprintOf(data?.sdp);
    const sameSession = !old.remoteFp || !fp || old.remoteFp === fp;
    if (['failed', 'closed'].includes(old.pc.connectionState) || !sameSession) closePeer(from);
  }
  const p = await ensurePeer(from);
  p.chain = p.chain.then(() => handleSignal(p, kind, data)).catch((err) => console.warn('signal', err));
}

async function handleSignal(p, kind, data) {
  const { pc } = p;
  if (kind === 'ice') {
    if (!data) return;                                          // end-of-candidates
    if (!pc.remoteDescription) { p.pendingIce.push(data); return; }
    try { await pc.addIceCandidate(data); } catch (err) { if (!p.ignoreOffer) console.warn('ice', err); }
    return;
  }
  const collision = kind === 'offer' && (p.makingOffer || pc.signalingState !== 'stable');
  p.ignoreOffer = !p.polite && collision;
  if (p.ignoreOffer) return;
  await pc.setRemoteDescription(data);
  p.remoteFp = fingerprintOf(data.sdp) || p.remoteFp;
  for (const c of p.pendingIce.splice(0)) { try { await pc.addIceCandidate(c); } catch { /* stale */ } }
  if (kind === 'offer') {
    try {
      const answer = await pc.createAnswer();
      await pc.setLocalDescription({ type: answer.type, sdp: tuneSdp(answer.sdp) });
    } catch { await pc.setLocalDescription(); }
    sendRtc(p.mid, 'answer', pc.localDescription.toJSON());
  }
}

// ------------------------------------------------- recovery on bad networks -----
/**
 * A call has to survive Wi-Fi hand-overs, sleeping laptops and flaky mobile data. Escalation:
 *   1. ICE restart (new candidates, same connection)  2. a few seconds later, if still down: a brand-new connection.
 * Both sides may do it at the same time; perfect negotiation sorts that out.
 */
function recover(p) {
  if (peers.get(p.mid) !== p) return;
  const st = p.pc.connectionState;
  if (st === 'connected' || st === 'closed') return;
  p.recoveries++;
  if (p.recoveries <= 2) {
    try { p.pc.restartIce(); } catch { /* closed */ }
    p.timers.rebuild = setTimeout(() => { if (peers.get(p.mid) === p && !['connected', 'connecting'].includes(p.pc.connectionState)) recover(p); }, 6000);
    return;
  }
  if (p.recoveries === 3 || p.recoveries % 4 === 0) {
    explainBlocked(p.mid);
    rebuildPeer(p, p.recoveries);
  } else {
    p.timers.rebuild = setTimeout(() => recover(p), 5000);
  }
}
/** Throw the connection away and start a new one (through the relay if the server has one and direct paths keep failing). */
function rebuildPeer(p, carry) {
  const mid = p.mid;
  if (peers.get(mid) !== p) return;
  closePeer(mid);
  if (iceHasRelay() && carry >= 3) relayOnly.add(mid);
  const m = R.members.find((x) => x.mid === mid);
  if (R.code && m?.online && (C.mic || C.cam || C.screen || m.media?.mic || m.media?.cam || m.media?.screen)) {
    ensurePeer(mid, { recv: true }).then((np) => { np.recoveries = carry; });
  }
}

/** Say it out loud, once: a silent call is the worst failure there is. */
function explainBlocked(mid) {
  if (warned.has(mid)) return;
  warned.add(mid);
  const who = memberName(mid);
  toast(iceHasRelay()
    ? `Having trouble connecting your audio with ${who}. Trying through a relay…`
    : `Can't connect audio with ${who}: one of your networks blocks direct connections (common on mobile data and some Wi-Fi). The site needs a TURN relay to fix this: see "Optional: TURN relay" in the README.`,
  { timeout: 14000 });
}

function nudgeAllIfBroken() {
  for (const p of peers.values()) if (!['connected', 'connecting', 'new'].includes(p.pc.connectionState)) { p.recoveries = Math.min(p.recoveries, 1); recover(p); }
}

/** Network came back / changed: nudge every connection that is not healthy. */
function nudgeAll() {
  for (const p of peers.values()) {
    if (p.pc.connectionState !== 'connected') { p.recoveries = Math.min(p.recoveries, 1); recover(p); }
    else { try { p.pc.restartIce(); } catch { /* closed */ } }
  }
}

/**
 * Opus tuned for bad links: in-band FEC (survives packet loss), DTX (silence costs nothing), mono and a modest bitrate.
 * Plain SDP text edit; if anything looks unfamiliar the original is returned unchanged.
 */
function tuneSdp(sdp) {
  try {
    const m = /a=rtpmap:(\d+) opus\/48000\/2/.exec(sdp);
    if (!m) return sdp;
    const pt = m[1];
    const want = { useinbandfec: 1, usedtx: 1, stereo: 0, 'sprop-stereo': 0, maxaveragebitrate: 40000, minptime: 10 };
    const re = new RegExp(`a=fmtp:${pt} ([^\\r\\n]*)`);
    const f = re.exec(sdp);
    if (f) {
      const cur = Object.fromEntries(f[1].split(';').filter(Boolean).map((kv) => { const [k, ...v] = kv.split('='); return [k.trim(), v.join('=')]; }));
      const merged = { ...cur, ...want };
      return sdp.replace(re, `a=fmtp:${pt} ${Object.entries(merged).map(([k, v]) => `${k}=${v}`).join(';')}`);
    }
    return sdp.replace(m[0], `${m[0]}\r\na=fmtp:${pt} ${Object.entries(want).map(([k, v]) => `${k}=${v}`).join(';')}`);
  } catch { return sdp; }
}

/** Every few seconds: how much of my video is being lost on the way to each person? Shrink video before audio suffers. */
async function measure() {
  let dirty = false;
  audioEls.forEach((el) => { if (el.paused && el.srcObject) playAudio(el); });        // an output device change or a phone call can pause it
  for (const p of peers.values()) {
    const st = p.pc.connectionState;
    // stuck "connecting" for a long time: do not wait for the browser's own (slow) timeout
    if (['new', 'connecting'].includes(st) && Date.now() - p.startedAt > 12000 && !p.timers.rebuild) { recover(p); continue; }
    if (st !== 'connected') continue;
    let loss = 0, rtt = 0, n = 0, rxAudio = 0, selected = null;
    const pairs = new Map(), cands = new Map();
    try {
      const report = await p.pc.getStats();
      report.forEach((r) => {
        if (r.type === 'remote-inbound-rtp') {
          if (typeof r.fractionLost === 'number') loss = Math.max(loss, r.fractionLost);
          if (typeof r.roundTripTime === 'number') rtt = Math.max(rtt, r.roundTripTime * 1000);
          n++;
        } else if (r.type === 'inbound-rtp' && (r.kind || r.mediaType) === 'audio') rxAudio += r.bytesReceived || 0;
        else if (r.type === 'transport' && r.selectedCandidatePairId) selected = r.selectedCandidatePairId;
        else if (r.type === 'candidate-pair') pairs.set(r.id, r);
        else if (r.type === 'local-candidate' || r.type === 'remote-candidate') cands.set(r.id, r);
      });
    } catch { continue; }
    // direct or relayed?
    const pair = (selected && pairs.get(selected)) || [...pairs.values()].find((x) => x.nominated && x.state === 'succeeded');
    if (pair) {
      const via = [cands.get(pair.localCandidateId), cands.get(pair.remoteCandidateId)].some((c) => c?.candidateType === 'relay') ? 'relay' : 'direct';
      if (via !== p.path) { p.path = via; dirty = true; }
    }
    // They say their microphone is on: their voice must be arriving. If not, the connection is dead in one direction.
    const theyTalk = !!R.members.find((x) => x.mid === p.mid)?.media?.mic;
    if (theyTalk) {
      if (rxAudio > p.rx.bytes) { if (p.hearing !== true) { p.hearing = true; dirty = true; } p.rx.stale = 0; }
      else {
        p.rx.stale++;
        if (p.hearing !== false && p.rx.stale >= 2) { p.hearing = false; dirty = true; }
        if (p.rx.stale === 4) { try { p.pc.restartIce(); } catch { /* closed */ } }         // ~12 s of silence: new network path
        if (p.rx.stale === 8) rebuildPeer(p, Math.max(p.recoveries, 2));                    // ~24 s: build the connection again
      }
    } else if (p.hearing !== null) { p.hearing = null; p.rx.stale = 0; dirty = true; }
    p.rx.bytes = rxAudio;
    if (!n) continue;
    p.stats = { loss, rtt };
    const before = p.quality, beforeOff = p.videoOff;
    if (loss > 0.08 || rtt > 700) {
      p.bad++; p.good = 0;
      p.quality = Math.max(0.12, p.quality * (loss > 0.2 ? 0.5 : 0.7));
      if (p.bad >= 3 && p.quality <= 0.13 && (loss > 0.15 || rtt > 1200)) p.videoOff = true;      // protect the voice: stop the video until the link recovers
    } else if (loss < 0.02 && rtt < 350) {
      p.good++; p.bad = 0;
      if (p.good >= 2) p.quality = Math.min(1, p.quality * 1.25);
      if (p.videoOff && p.good >= 4) p.videoOff = false;
    }
    if (p.quality !== before || p.videoOff !== beforeOff) { dirty = true; applyQuality(p); }
  }
  if (dirty) changed();
}

export const peerQuality = (mid) => { const p = peers.get(mid); return p ? { quality: p.quality, videoOff: p.videoOff, ...p.stats } : null; };

// ----------------------------------------------------- bitrate per peer -----
/** More people means more copies of my video leave my computer: share the budget so everyone's connection survives. */
function tune() {
  for (const p of peers.values()) applyQuality(p);
}

function applyQuality(p) {
  const n = Math.max(1, peers.size);
  const camBps = Math.round(Math.max(60e3, (900e3 / Math.sqrt(n)) * p.quality));
  const screenBps = Math.round(Math.max(200e3, (3200e3 / Math.pow(n, 0.75)) * p.quality));   // text must stay readable: a screen gets the biggest share
  const scale = p.quality < 0.25 ? 4 : p.quality < 0.5 ? 2 : p.quality < 0.8 ? 1.5 : 1;
  for (const [kind, bps] of [['cam', camBps], ['screenV', screenBps]]) {
    const s = p.senders[kind];
    if (!s?.track) continue;
    try {
      const params = s.getParameters();
      if (!params.encodings?.length) params.encodings = [{}];
      const enc = params.encodings[0];
      enc.maxBitrate = bps;
      enc.scaleResolutionDownBy = scale;
      enc.maxFramerate = p.quality < 0.3 ? 10 : p.quality < 0.6 ? 15 : (kind === 'cam' ? 24 : 30);
      enc.active = !p.videoOff;
      if (kind === 'screenV') params.degradationPreference = s.track.contentHint === 'detail' ? 'maintain-resolution' : 'balanced';    // slides and code: drop frames, never sharpness
      s.setParameters(params).catch(() => {});
    } catch { /* not negotiated yet; tuned again on the next change */ }
  }
  const a = p.senders.mic;                                              // the voice always wins
  if (a?.track) {
    try {
      const params = a.getParameters();
      if (!params.encodings?.length) params.encodings = [{}];
      params.encodings[0].priority = 'high';
      params.encodings[0].networkPriority = 'high';
      params.encodings[0].maxBitrate = 40000;
      a.setParameters(params).catch(() => {});
    } catch { /* optional */ }
  }
}

// ------------------------------------------------------- audio playback -----
function attachAudio(mid, stream) {
  const key = `${mid}|${stream.id}`;
  if (!stream.getAudioTracks().length || audioEls.has(key)) return;
  const el = document.createElement('audio');
  el.autoplay = true;
  el.playsInline = true;
  el.muted = false;
  el.srcObject = stream;
  el.volume = C.volume;
  if (C.speakerId && el.setSinkId) el.setSinkId(C.speakerId).catch(() => {});
  el.addEventListener('pause', () => { if (el.isConnected && el.srcObject) setTimeout(() => { if (el.isConnected && el.paused) playAudio(el); }, 250); });
  el.addEventListener('loadedmetadata', () => playAudio(el));
  host().append(el);
  audioEls.set(key, el);
  playAudio(el);
}

function playAudio(el) {
  el.muted = false;
  el.play().then(() => { if (C.needsGesture) { C.needsGesture = false; changed(); } }).catch(() => {
    C.needsGesture = true; changed();
  });
}

/** Called from a click: start everything the browser held back until the person interacted. */
export function enableSound() {
  resumeAudio();
  audioEls.forEach(playAudio);
}

/** "Reconnect audio": throw away every call connection and build them again, then start all sound. */
export async function reconnectAudio() {
  if (!R.code) return;
  enableSound();
  if (useSfu()) { await sfu().restart(); toast('Reconnecting audio…', { timeout: 2500 }); return; }
  warned.clear();
  const mids = new Set([...peers.keys()]);
  for (const m of R.members) if (m.mid !== R.mid && m.online && (m.media?.mic || m.media?.cam || m.media?.screen)) mids.add(m.mid);
  for (const mid of mids) closePeer(mid);
  await Promise.all([...mids].map((mid) => (R.members.find((m) => m.mid === mid)?.online ? ensurePeer(mid, { recv: true }) : null)));
  toast('Reconnecting audio…', { timeout: 2500 });
}

// ---------------------------------------------------------- connection test --
function gather(config, want, ms = 6500) {
  return new Promise((resolve) => {
    const types = new Set();
    const errors = [];
    let pc, done = false, timer;
    const finish = () => { if (done) return; done = true; clearTimeout(timer); try { pc.close(); } catch { /* ignore */ } resolve({ types, errors }); };
    try { pc = new RTCPeerConnection(config); } catch (err) { resolve({ types, errors: [err.message] }); return; }
    pc.createDataChannel('t');
    pc.onicecandidate = (e) => {
      if (!e.candidate) return finish();
      const m = / typ (\w+)/.exec(e.candidate.candidate);
      if (m) { types.add(m[1]); if (m[1] === want) finish(); }
    };
    pc.onicecandidateerror = (e) => { errors.push(`${e.errorCode || ''} ${e.errorText || ''}`.trim()); };
    timer = setTimeout(finish, ms);
    pc.createOffer().then((o) => pc.setLocalDescription(o)).catch(finish);
  });
}

/**
 * "Test my connection": finds out, in a few seconds, whether THIS network can make calls work. Returns lines of
 * { ok, text }. With LiveKit it checks that the call server is reachable; with peer-to-peer calls it checks that the
 * network can find its public address (STUN) and, for every relay address the server hands out, that a relay really
 * answers (TURN over UDP, TCP and TLS on 443).
 */
export async function connectionTest() {
  const out = [];
  await iceServers();
  const info = iceInfo();
  if (useSfu()) {
    try {
      const r = await sfu().test();
      out.push({ ok: true, text: r.already ? 'Connected to the call server. Voice goes through a relay, so strict networks are fine.' : `The call server answered in ${r.ms} ms. Voice goes through a relay, so strict networks are fine.` });
    } catch (err) {
      out.push({ ok: false, text: `Could not reach the call server: ${err?.message || 'unknown error'}. If this keeps happening, the site owner should check LIVEKIT_URL / key / secret.` });
    }
    return out;
  }
  if (voiceProblem()) out.push({ ok: false, text: voiceProblem() });
  if (!window.RTCPeerConnection) return [{ ok: false, text: 'This browser cannot make calls (no WebRTC).' }];
  const stunUrls = info.servers.filter((s) => !s.username).flatMap((s) => [].concat(s.urls));
  const direct = await gather({ iceServers: [{ urls: stunUrls }] }, 'srflx', 5000);
  out.push(direct.types.has('srflx')
    ? { ok: true, text: 'Your network can find its public address (STUN works). Direct calls are possible between many networks.' }
    : { ok: false, text: 'STUN is blocked or unreachable on this network, so direct calls will not work here. A relay is needed.' });
  const relays = info.servers.filter((s) => s.username);
  if (!relays.length) {
    out.push({ ok: false, text: 'The server has no TURN relay or LiveKit set up. People on strict networks (school, office, many mobile carriers) will see each other but not hear each other. Fix: add LiveKit or a TURN relay (see the README).' });
    return out;
  }
  let anyRelay = false;
  for (const srv of relays) {
    for (const url of [].concat(srv.urls)) {
      const label = url.startsWith('turns:') ? 'TLS' : /transport=tcp/.test(url) ? 'TCP' : 'UDP';
      const port = /:(\d+)/.exec(url)?.[1] || '';
      const r = await gather({ iceServers: [{ urls: [url], username: srv.username, credential: srv.credential }], iceTransportPolicy: 'relay' }, 'relay', 6500);
      const ok = r.types.has('relay');
      anyRelay = anyRelay || ok;
      out.push({ ok, text: `Relay ${label}${port ? ` :${port}` : ''}: ${ok ? 'works' : `no answer${r.errors[0] ? ` (${r.errors[0]})` : ''}`}` });
    }
  }
  out.push(anyRelay
    ? { ok: true, text: 'A relay answered, so calls will work on this network even when a direct path is blocked.' }
    : { ok: false, text: 'None of the relay addresses answered from this network. The relay login may be wrong or expired, or this network blocks relays. Try LiveKit (see the README).' });
  return out;
}

/** What the call UI shows about one person: connection, path, and whether their voice is really arriving. */
export function peerInfo(mid) {
  if (useSfu()) return sfu().info(mid);
  const p = peers.get(mid);
  return p ? { state: p.pc.connectionState, path: p.path, hearing: p.hearing, relayOnly: relayOnly.has(mid) } : null;
}

function host() {
  let h = document.getElementById('callAudio');
  if (!h) { h = document.createElement('div'); h.id = 'callAudio'; h.hidden = true; document.body.append(h); }
  return h;
}

// ---------------------------------------------------- who is speaking -------
const watchers = new Map();     // key -> { analyser, buf, mid, on }
function resumeAudio() {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume();
  } catch { /* no WebAudio: no speaking indicators, everything else works */ }
}

function watchLevel(key, stream, opts = {}) {
  resumeAudio();
  const mid = key === 'me' ? R.mid : key;
  const id = key === 'me' ? 'me' : `${key}|${stream.id}`;
  if (!audioCtx || watchers.has(id) || !stream.getAudioTracks().length) return;
  try {
    const src = audioCtx.createMediaStreamSource(stream);
    const analyser = audioCtx.createAnalyser();
    analyser.fftSize = 512;
    src.connect(analyser);
    watchers.set(id, { analyser, src, buf: new Uint8Array(analyser.fftSize), mid, sid: stream.id, on: false, hold: 0, self: key === 'me', screen: !!opts.screen });
    if (!polls.timer) polls.timer = setInterval(pollLevels, 140);
  } catch { /* ignore */ }
}

function unwatchLevel(id) {
  for (const k of [...watchers.keys()]) {
    if (k === id || (id.endsWith('|') && k.startsWith(id))) {
      const w = watchers.get(k);
      try { w.src.disconnect(); } catch { /* ignore */ }
      watchers.delete(k);
    }
  }
  if (!watchers.size && polls.timer) { clearInterval(polls.timer); polls.timer = null; }
}

function pollLevels() {
  let dirty = false;
  const now = Date.now();
  for (const w of watchers.values()) {
    w.analyser.getByteTimeDomainData(w.buf);
    let sum = 0;
    for (let i = 0; i < w.buf.length; i++) { const v = (w.buf[i] - 128) / 128; sum += v * v; }
    const rms = Math.sqrt(sum / w.buf.length);
    if (w.self) C.level = Math.min(1, rms * 4);
    if (rms > 0.025) w.hold = now + 450;
    // sound that comes from a shared screen (a movie, a video call...) is not "somebody talking"
    const shared = !w.self && (w.screen || R.members.find((x) => x.mid === w.mid)?.media?.screenSid === w.sid);
    const talking = !shared && now < w.hold;
    if (talking !== w.on) {
      w.on = talking;
      if (talking) C.speaking.add(w.mid); else C.speaking.delete(w.mid);
      dirty = true;
    }
  }
  if (dirty) emit('call:speaking');
  emit('call:level');
}

// ------------------------------------------------------------- lifecycle ----
function syncRoster() {
  if (useSfu()) {
    sfu().ensureListening();
    const mine = R.members.find((m) => m.mid === R.mid)?.media;
    if (mine && (!!mine.mic !== C.mic || !!mine.cam !== C.cam || !!mine.screen !== C.screen)) announce();
    changed();
    return;
  }
  const here = new Set(R.members.map((m) => m.mid));
  for (const mid of [...peers.keys()]) if (!here.has(mid)) closePeer(mid);
  // somebody new arrived while I am publishing: connect to them
  if (C.mic || C.cam || C.screen) for (const m of R.members) if (m.mid !== R.mid && m.online && !peers.has(m.mid)) ensurePeer(m.mid);
  // after a page reload the server may still list me as talking / sharing: correct it
  const mine = R.members.find((m) => m.mid === R.mid)?.media;
  if (mine && (!!mine.mic !== C.mic || !!mine.cam !== C.cam || !!mine.screen !== C.screen)) announce();
  changed();
}

function teardown() {
  for (const t of [local.mic, local.cam, local.screenV, local.screenA]) { if (t) { t.onended = null; t.stop(); } }
  local.mic = local.cam = local.screenV = local.screenA = local.camStream = local.screenStream = null;
  C.mic = C.cam = C.screen = false;
  C.speaking.clear(); C.level = 0; C.needsGesture = false;
  for (const mid of [...peers.keys()]) closePeer(mid);
  for (const id of [...watchers.keys()]) unwatchLevel(id);
  audioEls.forEach((el) => { el.srcObject = null; el.remove(); });
  audioEls.clear();
  relayOnly.clear(); warned.clear();
  if (sfuEngine) sfuEngine.close();
  changed();
}

let wired = false;
export function initRtc() {
  if (wired) return;
  wired = true;
  on('room:rtc', onSignal);
  on('room:joined', () => { iceServers().then(() => { if (useSfu()) sfu().ensureListening(); }); });
  on('room:members', syncRoster);
  on('room:left', teardown);
  setInterval(measure, 3000);
  // browsers only start sound after a click: any click, tap or key press anywhere on the page is enough to release it
  const unlock = () => { if (C.needsGesture || audioCtx?.state === 'suspended') enableSound(); };
  for (const ev of ['pointerdown', 'keydown', 'touchend']) document.addEventListener(ev, unlock, { capture: true, passive: true });
  window.addEventListener('online', () => { if (peers.size) setTimeout(nudgeAll, 800); });
  navigator.connection?.addEventListener?.('change', () => { if (peers.size) setTimeout(nudgeAll, 1200); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && peers.size) { audioEls.forEach(playAudio); setTimeout(nudgeAllIfBroken, 500); } });
  navigator.mediaDevices?.addEventListener?.('devicechange', () => emit('call:devices'));
  // the server forgets what I publish when it restarts or I reconnect: tell it again
  on('room:status', (st) => { if (st === 'live' && (C.mic || C.cam || C.screen)) announce(); });
  window.addEventListener('pagehide', () => { for (const t of [local.mic, local.cam, local.screenV, local.screenA]) t?.stop(); });
}
