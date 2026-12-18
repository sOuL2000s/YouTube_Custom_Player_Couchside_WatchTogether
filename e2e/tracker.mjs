// A local WebSocket (WebRTC) tracker for the torrent end-to-end test.  Setup once:  cd e2e && npm i bittorrent-tracker
import { Server } from 'bittorrent-tracker';
const s = new Server({ udp: false, http: false, ws: true, stats: false });
s.on('error', (e) => console.error('tracker error', e.message));
s.listen(Number(process.argv[2]), '127.0.0.1', () => console.log('tracker up'));
