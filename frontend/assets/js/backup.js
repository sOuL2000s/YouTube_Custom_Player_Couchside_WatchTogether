// Backup & restore: everything this app keeps in the browser (history, saved, playlists, queue, resume positions, settings)
// can be saved to one small file and loaded back on another device or after the browser data is cleared.
import { $, h, icon } from './util.js';
import { exportData, importData } from './state.js';
import { toast } from './toast.js';

function close() { const m = $('#modal'); m.hidden = true; m.replaceChildren(); }

export function openBackupDialog() {
  const m = $('#modal');
  const file = h('input', { type: 'file', accept: 'application/json,.json', hidden: true });
  file.addEventListener('change', async () => {
    const f = file.files?.[0];
    if (!f) return;
    try {
      const n = importData(JSON.parse(await f.text()));
      toast(`Restored ${n} items. Reloading…`, { timeout: 2500 });
      setTimeout(() => location.reload(), 900);
    } catch (e) { toast(e.message || 'Could not read that file.', { timeout: 4000 }); }
  });
  const save = () => {
    const blob = new Blob([JSON.stringify(exportData(), null, 1)], { type: 'application/json' });
    const a = h('a', { href: URL.createObjectURL(blob), download: `couchside-backup-${new Date().toISOString().slice(0, 10)}.json` });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  };
  m.replaceChildren(h('div', { class: 'modal-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Backup and restore' },
    h('div', { class: 'page-head' }, h('h2', null, 'Backup & restore'), h('button', { class: 'icon-btn', 'aria-label': 'Close', onClick: close }, icon('x', 20))),
    h('p', { class: 'muted' }, 'Your history, saved videos, playlists, queue, "continue watching" positions and settings live in this browser. Save them to a file to keep a copy or move to another device.'),
    h('div', { class: 'data-card' },
      h('button', { class: 'btn primary', type: 'button', onClick: save }, icon('download', 18), ' Save a backup file'),
      h('button', { class: 'btn', type: 'button', onClick: () => file.click() }, 'Restore from a backup file…'),
      file,
      h('p', { class: 'data-note' }, 'Restoring replaces matching items on this device. Your private torrent key is never included.'))));
  m.hidden = false;
  m.onclick = (e) => { if (e.target === m) close(); };
  m.querySelector('button')?.focus();
}
