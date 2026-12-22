// Bot controls for the game screens: while nobody is playing, anyone at the table can fill an empty seat with a
// computer player of a chosen level, or remove a bot that is sitting. The server decides every bot move
// (backend/bots.py), so this file only sends the choice.
import { h } from './util.js';
import { sendGame } from './room.js';
import { toast } from './toast.js';

const LEVELS = [['easy', 'Easy bot'], ['medium', 'Medium bot'], ['hard', 'Hard bot']];
const isBot = (m) => typeof m === 'string' && m.startsWith('bot:');

export function botControls(g) {
  const wrap = h('div', { class: 'gm-bots' });
  if (g.seats.some((m) => !m)) {
    wrap.append(h('span', { class: 'muted small' }, 'Fill an empty seat with a computer player:'));
    for (const [level, label] of LEVELS) {
      wrap.append(h('button', { type: 'button', class: 'btn', onClick: () => sendGame('bot_add', { level })
        .then((r) => r && r.ok === false && toast(r.message || 'Could not add a bot.')) }, label));
    }
  }
  g.seats.forEach((m, s) => {
    if (!isBot(m)) return;
    const name = (g.names && g.names[s]) || 'bot';
    wrap.append(h('button', { type: 'button', class: 'btn', onClick: () => sendGame('bot_remove', { mid: m })
      .then((r) => r && r.ok === false && toast(r.message || 'Could not remove the bot.')) }, `Remove ${name}`));
  });
  return wrap;
}
