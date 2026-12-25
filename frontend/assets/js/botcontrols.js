// Bot controls for the game screens: while nobody is playing, anyone at the table can fill an empty seat with a
// computer player of a chosen level, or remove a bot that is sitting. The server decides every bot move
// (backend/bots.py), so this file only sends the choice.
import { h, icon } from './util.js';
import { sendGame } from './room.js';
import { toast } from './toast.js';

const LEVELS = [['easy', 'Easy'], ['medium', 'Medium'], ['hard', 'Hard']];
export const isBot = (m) => typeof m === 'string' && m.startsWith('bot:');

/** "Add a computer player: Easy | Medium | Hard", or nothing when every seat is taken. */
export function botControls(g, title = 'Play the computer') {
  if (!g.seats.some((m) => !m)) return '';
  return h('div', { class: 'gm-bots', role: 'group', 'aria-label': title },
    h('span', { class: 'gm-botstitle' }, title),
    h('div', { class: 'gm-levels' }, ...LEVELS.map(([level, label]) => h('button', { type: 'button', 'aria-label': `${label} computer player`, onClick: () => sendGame('bot_add', { level })
      .then((r) => r && r.ok === false && toast(r.message || 'Could not add a computer player.')) }, label))));
}

/** The small x on a seat a bot is sitting in (only while nobody is playing). */
export function botRemove(g, seat) {
  const mid = g.seats[seat];
  if (g.status === 'playing' || !isBot(mid)) return '';
  const label = `Remove ${(g.names && g.names[seat]) || 'computer player'}`;
  return h('button', { type: 'button', class: 'gm-kick', title: label, 'aria-label': label, onClick: () => sendGame('bot_remove', { mid })
    .then((r) => r && r.ok === false && toast(r.message || 'Could not remove the computer player.')) }, icon('x', 16));
}
