// LiveKit engine for calls (voice, camera, screen share).
//
// In "mesh" mode (rtc.js) every browser connects straight to every other browser, which fails between some networks
// unless a TURN relay is available. In this mode all of that is replaced by ONE connection per person to a LiveKit
// server over wss:// (port 443, which nearly every network allows) - LiveKit brings its own TURN relay, and each
// person uploads a single copy of their audio / video however big the room is.
//
// This file only moves tracks. Everything people see or hear is still handled by rtc.js (audio elements, volume,
// speaking lights) and callui.js (tiles), which ask `remote(mid)` for a member's two MediaStreams:
//     camStream    - the member's microphone + camera
//     screenStream - the member's shared screen (+ its sound)
// A LiveKit participant's identity IS the Couchside member id, so nothing has to be mapped.
//
// The LiveKit client library is a vendored file that is only downloaded when a call is really used.
import { R, voiceToken } from './room.js';

let libPromise = null;
function loadLib() {
  if (window.LivekitClient) return Promise.resolve(window.LivekitClient);
  if (libPromise) return libPromise;
  libPromise = new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = new URL('../vendor/livekit-client.umd.js', import.meta.url).href;
    s.async = true;
    s.onload = () => (window.LivekitClient ? resolve(window.LivekitClient) : reject(new Error('The call library did not start.')));
    s.onerror = () => { libPromise = null; reject(new Error('The call library could not be loaded.')); };
    document.head.append(s);
  });
  return libPromise;
}

const KINDS = ['mic', 'cam', 'screenV', 'screenA'];

/**
 * hooks: { changed(), audioIn(mid, stream), audioOut(mid, stream), notify(text) } - supplied by rtc.js
 */
export function createSfu(hooks) {
  let lk = null;                 // window.LivekitClient
  let room = null;
  let connecting = null;
  let state = 'idle';            // idle | connecting | connected | reconnecting | failed
  let lastError = '';
  let chain = Promise.resolve(); // all publish / unpublish work runs one after the other
  let epoch = 0;                 // changes on every disconnect so old async work can tell it is stale
  const want = { mic: null, cam: null, screenV: null, screenA: null };   // what I currently want to publish (MediaStreamTracks)
  const live = {};                                                         // kind -> track that is published right now
  const remote = new Map();      // mid -> { cam: MediaStream, screen: MediaStream, tracks: Map(trackSid -> {kind, mst}) }

  const set = (st, err = '') => { state = st; lastError = err; hooks.changed(); };
  const entry = (mid) => {
    let e = remote.get(mid);
    if (!e) { e = { cam: new MediaStream(), screen: new MediaStream(), tracks: new Map() }; remote.set(mid, e); }
    return e;
  };

  function publishOptions(kind) {
    const S = lk.Track.Source;
    switch (kind) {
      case 'mic': return { source: S.Microphone, name: 'mic', dtx: true, red: true, audioPreset: { maxBitrate: 40000 } };
      case 'cam': return { source: S.Camera, name: 'cam', simulcast: true, videoEncoding: { maxBitrate: 600_000, maxFramerate: 24 } };
      case 'screenV': return { source: S.ScreenShare, name: 'screen', simulcast: false, videoEncoding: { maxBitrate: 3_000_000, maxFramerate: 20 }, degradationPreference: 'maintain-resolution' };
      default: return { source: S.ScreenShareAudio, name: 'screen-audio', dtx: false, audioPreset: { maxBitrate: 64000 } };
    }
  }

  function wire(r) {
    const E = lk.RoomEvent;
    r.on(E.TrackSubscribed, (track, pub, participant) => {
      const mid = participant.identity;
      const e = entry(mid);
      const screen = pub.source === lk.Track.Source.ScreenShare || pub.source === lk.Track.Source.ScreenShareAudio;
      const stream = screen ? e.screen : e.cam;
      const mst = track.mediaStreamTrack;
      if (!mst) return;
      stream.addTrack(mst);
      e.tracks.set(pub.trackSid, { stream, mst });
      if (track.kind === 'audio') hooks.audioIn(mid, stream, screen);
      hooks.changed();
    });
    r.on(E.TrackUnsubscribed, (track, pub, participant) => {
      const e = remote.get(participant.identity);
      const t = e?.tracks.get(pub.trackSid);
      if (t) { try { t.stream.removeTrack(t.mst); } catch { /* gone already */ } e.tracks.delete(pub.trackSid); }
      hooks.changed();
    });
    r.on(E.ParticipantDisconnected, (p) => {
      const e = remote.get(p.identity);
      if (e) { hooks.audioOut(p.identity); remote.delete(p.identity); }
      hooks.changed();
    });
    r.on(E.ParticipantConnected, () => hooks.changed());
    r.on(E.Reconnecting, () => set('reconnecting'));
    r.on(E.Reconnected, () => { set('connected'); reconcile(); });
    r.on(E.Disconnected, () => {
      if (room !== r) return;
      room = null;
      for (const mid of [...remote.keys()]) hooks.audioOut(mid);
      remote.clear();
      for (const k of KINDS) delete live[k];
      if (state !== 'idle') { set('failed', 'The call connection was closed.'); hooks.notify('The call connection dropped. Reconnecting…'); setTimeout(() => { if (needed()) connect().catch(() => {}); }, 1500); }
    });
    r.on(E.MediaDevicesError, (err) => console.warn('livekit devices', err));
  }

  const needed = () => !!R.code && (KINDS.some((k) => want[k]) || R.members.some((m) => m.mid !== R.mid && m.online && (m.media?.mic || m.media?.cam || m.media?.screen)));

  async function connect() {
    if (room && state === 'connected') return room;
    if (connecting) return connecting;
    const my = epoch;
    connecting = (async () => {
      set('connecting');
      try {
        const [lib, tok] = await Promise.all([loadLib(), voiceToken()]);
        if (my !== epoch) throw new Error('left');
        if (!tok) throw new Error('The server does not use LiveKit.');
        lk = lib;
        const r = new lk.Room({ adaptiveStream: false, dynacast: true, stopLocalTrackOnUnpublish: false, disconnectOnPageLeave: true });
        wire(r);
        room = r;
        await r.connect(tok.url, tok.token, { autoSubscribe: true });
        if (my !== epoch) { try { r.disconnect(); } catch { /* ignore */ } throw new Error('left'); }
        // people who were already talking
        for (const p of r.remoteParticipants.values()) {
          for (const pub of p.trackPublications.values()) if (pub.track) r.emit(lk.RoomEvent.TrackSubscribed, pub.track, pub, p);
        }
        set('connected');
        return r;
      } catch (err) {
        const msg = err?.message === 'left' ? '' : (err?.message || 'Could not connect to the call server.');
        room = null;
        if (msg) { set('failed', msg); hooks.notify(`Voice server: ${msg}`); } else set('idle');
        throw err;
      } finally { connecting = null; }
    })();
    return connecting;
  }

  /** Make what is published match what I want. Safe to call at any time, as often as needed. */
  function reconcile() {
    const my = epoch;
    chain = chain.then(async () => {
      if (my !== epoch || !R.code) return;
      const need = KINDS.some((k) => want[k]);
      if (!need && !room) return;
      let r;
      try { r = await connect(); } catch { return; }
      if (my !== epoch) return;
      for (const k of KINDS) {
        const w = want[k], cur = live[k];
        if (cur && cur !== w) {
          try { await r.localParticipant.unpublishTrack(cur, false); } catch { /* not published any more */ }
          delete live[k];
        }
        if (w && live[k] !== w && w.readyState === 'live') {
          try { await r.localParticipant.publishTrack(w, publishOptions(k)); live[k] = w; }
          catch (err) { console.warn('publish', k, err); hooks.notify(`Could not send your ${k === 'mic' ? 'microphone' : k === 'cam' ? 'camera' : 'screen'}: ${err?.message || 'error'}`); }
        }
      }
    }).catch(() => {});
    return chain;
  }

  return {
    get state() { return state; },
    get error() { return lastError; },
    publish(kind, track) { want[kind] = track; return reconcile(); },
    unpublish(kind) { want[kind] = null; return reconcile(); },
    /** Join the call as a listener when somebody else is talking / sharing (nothing is connected while the room is silent). */
    ensureListening() { if (!room && !connecting && needed()) connect().catch(() => {}); },
    remote(mid) {
      const e = remote.get(mid);
      if (!e) return { camStream: null, screenStream: null };
      return { camStream: e.cam.getTracks().length ? e.cam : null, screenStream: e.screen.getTracks().length ? e.screen : null };
    },
    /** For the settings panel. */
    info(mid) {
      const present = !!room?.remoteParticipants?.get?.(mid);
      const stateName = state === 'connected' ? (present ? 'connected' : 'new') : state === 'reconnecting' ? 'disconnected' : state === 'failed' ? 'failed' : state === 'connecting' ? 'connecting' : 'new';
      const e = remote.get(mid);
      const hasAudio = !!e && [...e.tracks.values()].some((t) => t.mst.kind === 'audio' && t.mst.readyState === 'live' && !t.mst.muted);
      return { state: stateName, path: 'relay', hearing: present && R.members.find((m) => m.mid === mid)?.media?.mic ? hasAudio : null, relayOnly: false, sfu: true };
    },
    async restart() {
      epoch++;
      const r = room; room = null; connecting = null;
      for (const mid of [...remote.keys()]) hooks.audioOut(mid);
      remote.clear();
      for (const k of KINDS) delete live[k];
      try { await r?.disconnect(); } catch { /* ignore */ }
      state = 'idle';
      chain = Promise.resolve();
      if (needed()) reconcile();
      hooks.changed();
    },
    /** Leaving the room: nothing may stay connected. */
    async close() {
      epoch++;
      const r = room; room = null; connecting = null;
      remote.clear();
      for (const k of KINDS) { want[k] = null; delete live[k]; }
      state = 'idle';
      chain = Promise.resolve();
      try { await r?.disconnect(); } catch { /* ignore */ }
      hooks.changed();
    },
    /** Quick check for the "Test my connection" button. */
    async test() {
      if (room || connecting) return { ms: 0, already: true };       // a second connection with my identity would kick the real one out
      const t0 = performance.now();
      const [lib, tok] = await Promise.all([loadLib(), voiceToken()]);
      if (!tok) throw new Error('The server does not use LiveKit.');
      const r = new lib.Room();
      await r.connect(tok.url, `${tok.token}`, { autoSubscribe: false });
      const ms = Math.round(performance.now() - t0);
      try { r.disconnect(); } catch { /* ignore */ }
      return { ms };
    },
  };
}
