// Drawings and small motion helpers shared by all games: chess pieces, dice, lobby pictures, move animations.
// Everything is inline SVG, so the games look the same on every phone and computer (chess characters from a system font
// turn into emoji on some phones) and nothing extra has to be downloaded.
import { h } from './util.js';

export const NS = 'http://www.w3.org/2000/svg';
export const svg = (tag, attrs = {}, ...kids) => {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null && v !== false) n.setAttribute(k, v);
  kids.flat().forEach((k) => k != null && k !== false && n.append(k));
  return n;
};
/** Static markup written in this file only (never text that came from other people). */
const draw = (viewBox, body, cls = '', extra = '') => {
  const t = document.createElement('span');
  t.innerHTML = `<svg viewBox="${viewBox}" class="${cls}" aria-hidden="true" focusable="false" ${extra}>${body}</svg>`;
  return t.firstElementChild;
};

// ---------------------------------------------------------------- chess men --
const BASE = '<path d="M10.5 39v-2.6c0-1.9 1.5-3.4 3.4-3.4h17.2c1.9 0 3.4 1.5 3.4 3.4V39z"/>';
const MEN = {
  p: `<path d="M19 19.500c-.3 5.6-1.9 9.6-5 13.500h17c-3.1-3.9-4.7-7.9-5-13.500z"/><rect x="16" y="17.5" width="13" height="3.4" rx="1.7"/><circle cx="22.5" cy="12.5" r="5.7"/>${BASE}`,
  r: `<path d="M15.5 18.5 14.3 33h16.400l-1.2-14.500z"/><path d="M12 8h4.700v3.300h3.400V8h4.800v3.300h3.400V8H33v8.300l-3 3H15l-3-3z"/>${BASE}`,
  n: `<path d="M14.5 33c-.2-7 6.8-8.3 6.9-14.2-2.3 2.4-5 2.5-7 4.5-1.1 1.1-2.2 1.8-3.5 1-1.6-.9-2-2.8-1.1-4.4 1.9-3.3 3.5-5.2 4.6-8.2.6-1.6 1.8-2.9 3.3-3.600L17 4.800l5 2.500C29.6 8 34 14.4 34 23c0 3.9-.8 7-1.9 10z"/><path class="ln" d="M25.5 11.500c3.3 2.7 4.6 6.7 4.5 11.5"/><circle class="dt" cx="17.7" cy="14" r="1.4"/>${BASE}`,
  b: `<path d="M18.6 26.500h7.800c.4 2.7 1.7 4.9 3.6 6.500H15c1.9-1.6 3.2-3.8 3.6-6.500z"/><path d="M22.5 8.500c5.4 3.9 8.1 7.8 8.1 11.7 0 3.1-1.7 5.3-4.1 6.500h-8c-2.4-1.2-4.1-3.4-4.1-6.5 0-3.9 2.7-7.8 8.1-11.700z"/><circle cx="22.5" cy="6.7" r="2.5"/><path class="ln" d="M22.5 14.500v7.500M18.9 18h7.2"/>${BASE}`,
  q: `<path d="M9 13.5 14 33h17l5-19.5-7 8.3-2.3-12.3-4.2 11-4.2-11L16 21.800z"/><circle cx="9" cy="12" r="2.3"/><circle cx="18.3" cy="8" r="2.3"/><circle cx="26.7" cy="8" r="2.3"/><circle cx="36" cy="12" r="2.3"/><path class="ln" d="M14.8 29c5-1.5 10.4-1.5 15.4 0"/>${BASE}`,
  k: `<path class="cr" d="M22.5 3.500v9M18.7 7h7.6"/><path d="M22.5 15c2.3-3.4 11.3-4.2 12.7 1.900C36.3 21.7 31.9 25.5 31 33H14c-.9-7.5-5.3-11.3-4.2-16.100C11.2 10.8 20.2 11.6 22.5 15z"/><path class="ln" d="M22.5 16v12.5"/>${BASE}`,
};
/** One chess man; the colours come from CSS (.pc.w / .pc.b). */
export const man = (letter, cls = '') => draw('0 0 45 45', MEN[letter.toLowerCase()], `man ${cls}`);
export const crown = () => draw('6 5 33 35', MEN.q, 'crown');

// -------------------------------------------------------------------- dice --
const PIPS = { 1: [[1, 1]], 2: [[0, 0], [2, 2]], 3: [[0, 0], [1, 1], [2, 2]], 4: [[0, 0], [0, 2], [2, 0], [2, 2]], 5: [[0, 0], [0, 2], [1, 1], [2, 0], [2, 2]], 6: [[0, 0], [1, 0], [2, 0], [0, 2], [1, 2], [2, 2]] };
export function die(value, { color = '#e53935', rolled = false, small = false } = {}) {
  const n = PIPS[value] ? value : 5;
  const s = svg('svg', { viewBox: '0 0 48 48', 'aria-hidden': 'true' }, svg('rect', { x: 2, y: 2, width: 44, height: 44, rx: 11, class: 'face' }),
    PIPS[n].map(([r, c]) => svg('circle', { cx: 13 + c * 11, cy: 13 + r * 11, r: 4.3, fill: color })));
  return h('span', { class: `pg-die${rolled ? ' roll' : ''}${small ? ' sm' : ''}${value ? '' : ' idle'}`, role: 'img', 'aria-label': value ? `Dice: ${value}` : 'Dice not rolled yet' }, s);
}

// ----------------------------------------------------------- square symbols --
const SYM = {
  station: '<rect x="6" y="3" width="12" height="14" rx="3"/><path d="M6 11h12M9 21l1.5-4M15 21l-1.5-4M9 14h.01M15 14h.01"/>',
  utility: '<path d="M13 2 5 13.500h6L10 22l9-12h-6z"/>',
  luck: '<path d="M8.5 9a3.5 3.5 0 1 1 5 3.200c-1 .5-1.5 1.2-1.5 2.300M12 18.500h.01"/>',
  tax: '<path d="M7 4h10M7 8.500h10M7 4h3.500a4.5 4.5 0 0 1 0 9H7l7 7"/>',
  go: '<path d="M4 12h15M13 6l6 6-6 6"/>',
  jail: '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M9 4v16M15 4v16"/>',
  free: '<path d="M5 9h11v6a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4zM16 10.500h1.500a2.5 2.5 0 0 1 0 5H16M8.5 3v2.500M12.5 3v2.5"/>',
  gojail: '<path d="M4 12h9M9.5 8.5 13 12l-3.5 3.5"/><path d="M16 4v16M20 4v16"/>',
};
export const symbol = (type) => draw('0 0 24 24', SYM[type] || '', 'sym', 'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"');

// ---------------------------------------------------------- lobby pictures --
const at = (letter, x, y, size, side) => `<svg x="${x}" y="${y}" width="${size}" height="${size}" viewBox="0 0 45 45" class="man ${side}">${MEN[letter]}</svg>`;
const range = (n) => Array.from({ length: n }, (_, i) => i);
const checker = (a, b, s) => range(6).flatMap((r) => range(8).map((c) => `<rect x="${c * s}" y="${r * s}" width="${s + 0.3}" height="${s + 0.3}" fill="${(r + c) % 2 ? b : a}"/>`)).join('');
const disc = (x, y, r, a, b) => `<circle cx="${x}" cy="${y + r * 0.14}" r="${r}" fill="rgba(0,0,0,.3)"/><circle cx="${x}" cy="${y}" r="${r}" fill="${a}"/><circle cx="${x}" cy="${y}" r="${r * 0.66}" fill="none" stroke="${b}" stroke-width="${r * 0.13}"/>`;
const ART = {
  chess: () => checker('#ece6d8', '#6f83a8', 30) + at('n', 27, 24, 42, 'w') + at('p', 90, 18, 30, 'b') + at('q', 118, 41, 38, 'b') + at('p', 3, 62, 30, 'w'),
  checkers: () => checker('#f3dfc1', '#9a5a41', 30) + disc(45, 74, 11.5, '#f7efe0', '#cbb99a') + disc(75, 45, 11.5, '#2f2a33', '#6b6273') + disc(105, 15, 11.5, '#2f2a33', '#6b6273') + disc(135, 45, 11.5, '#2f2a33', '#6b6273') + disc(105, 74, 11.5, '#f7efe0', '#cbb99a'),
  connect4: () => `<rect width="160" height="100" fill="#2b62d9"/>${range(4).flatMap((r) => range(6).map((c) => {
    const v = { 30: 'r', 31: 'y', 32: 'y', 33: 'r', 34: 'y', 21: 'r', 22: 'r', 23: 'y', 12: 'y', 13: 'r', 24: 'r' }[r * 10 + c];
    return v ? disc(15 + c * 26, 11 + r * 26, 10, v === 'r' ? '#f0474f' : '#ffd23f', v === 'r' ? '#c22c3a' : '#dca90f') : `<circle cx="${15 + c * 26}" cy="${11 + r * 26}" r="10" fill="#173b8c"/>`;
  })).join('')}`,
  tictactoe: () => `<rect width="160" height="100" fill="#312a4a"/><path d="M62 12v76M98 12v76M30 34h100M30 66h100" stroke="#5a4f80" stroke-width="4" stroke-linecap="round"/><path d="m73 43 14 14m0-14L73 57M37 15l14 14m0-14L37 29M109 74l14 14m0-14-14 14" stroke="#ff5e85" stroke-width="6" stroke-linecap="round"/><g fill="none" stroke="#55d6e8" stroke-width="6"><circle cx="80" cy="21" r="7.5"/><circle cx="116" cy="50" r="7.5"/></g>`,
  reversi: () => `<rect width="160" height="100" fill="#1f7a4d"/><path d="M20 0v100M50 0v100M80 0v100M110 0v100M140 0v100M0 20h160M0 50h160M0 80h160" stroke="#15593a" stroke-width="2"/>${disc(65, 35, 11.5, '#f7f7f2', '#e2e2d8')}${disc(95, 65, 11.5, '#f7f7f2', '#e2e2d8')}${disc(95, 35, 11.5, '#23232b', '#34343f')}${disc(65, 65, 11.5, '#23232b', '#34343f')}${disc(35, 65, 11.5, '#23232b', '#34343f')}${disc(125, 35, 11.5, '#f7f7f2', '#e2e2d8')}`,
  dots: () => `<rect width="160" height="100" fill="#fbf6ea"/><rect x="50" y="20" width="30" height="30" fill="#ffb3c5"/><rect x="80" y="50" width="30" height="30" fill="#a9d8f5"/><path d="M50 20h30v30H50zM80 50h30v30H80zM20 50h30M110 20v30M80 20h30" fill="none" stroke="#3c3a4e" stroke-width="4" stroke-linecap="round"/>${range(5).flatMap((c) => range(3).map((r) => `<circle cx="${20 + c * 30}" cy="${20 + r * 30}" r="4.2" fill="#3c3a4e"/>`)).join('')}`,
  ludo: () => `<rect width="160" height="100" fill="#fff"/><g stroke="#c9c4d4">${range(12).map((c) => `<path d="M${5 + c * 14} 34v32M59 ${-8 + c * 11}h42"/>`).join('')}<path d="M0 34h160M0 45h160M0 55h160M0 66h160M73 0v100M87 0v100"/></g><rect x="0" y="45" width="60" height="10" fill="#f0565b"/><rect x="100" y="45" width="60" height="10" fill="#fbbf2d"/><rect x="73" y="0" width="14" height="34" fill="#3fb268"/><rect x="73" y="66" width="14" height="34" fill="#3d8fe8"/><rect x="-6" y="-6" width="65" height="40" fill="#f0565b"/><rect x="101" y="-6" width="65" height="40" fill="#3fb268"/><rect x="101" y="66" width="65" height="40" fill="#fbbf2d"/><rect x="-6" y="66" width="65" height="40" fill="#3d8fe8"/><path d="M59 34h42L80 50z" fill="#3fb268"/><path d="M101 34v32L80 50z" fill="#fbbf2d"/><path d="M101 66H59l21-16z" fill="#3d8fe8"/><path d="M59 66V34l21 16z" fill="#f0565b"/>${disc(26, 15, 9, '#fff', '#f0565b')}${disc(134, 15, 9, '#fff', '#3fb268')}${disc(134, 85, 9, '#fff', '#fbbf2d')}${disc(26, 85, 9, '#fff', '#3d8fe8')}`,
  business: () => `<rect width="160" height="100" fill="#256b50"/>${['#8d6e63', '#4fc3f7', '#f06292', '#ff9800', '#e53935'].map((c, i) => `<g transform="translate(${2 + i * 32} 58)"><rect width="30" height="46" rx="2" fill="#fffaf0"/><rect width="30" height="11" fill="${c}"/><path d="M6 20h18M9 26h12" stroke="#8b8577" stroke-width="2.5" stroke-linecap="round"/></g>`).join('')}<g transform="translate(66 60) scale(.8)"><path d="M4 12 16 2l12 10v14H4z" fill="#3fb268" stroke="#1d5c43" stroke-width="2"/></g><g transform="translate(56 12) rotate(-12 14 14)"><rect width="28" height="28" rx="7" fill="#fff"/><g fill="#e53935"><circle cx="8" cy="8" r="2.8"/><circle cx="20" cy="8" r="2.8"/><circle cx="14" cy="14" r="2.8"/><circle cx="8" cy="20" r="2.8"/><circle cx="20" cy="20" r="2.8"/></g></g><g transform="translate(90 18) rotate(10 14 14)"><rect width="28" height="28" rx="7" fill="#fff"/><g fill="#e53935"><circle cx="8" cy="8" r="2.8"/><circle cx="14" cy="14" r="2.8"/><circle cx="20" cy="20" r="2.8"/></g></g>`,
  snakes: () => `${checker('#ffe9c4', '#f7cf95', 26)}<g stroke="#a5673f" stroke-width="4" stroke-linecap="round"><path d="M28 92 52 8M44 96 68 12"/><path d="m32 78 16 4M37 61l16 4M42 44l16 4M47 27l16 4"/></g><path d="M92 90c-14-14 26-20 14-36s10-28 28-34" fill="none" stroke="#2f8f57" stroke-width="10" stroke-linecap="round"/><path d="M92 90c-14-14 26-20 14-36s10-28 28-34" fill="none" stroke="#7fd29b" stroke-width="3" stroke-dasharray="1 9" stroke-linecap="round"/><ellipse cx="136" cy="19" rx="10" ry="7.5" fill="#2f8f57"/><circle cx="138" cy="16" r="2.2" fill="#fff"/><circle cx="138.5" cy="16" r="1.1" fill="#111"/>`,
  draw: () => `<rect width="160" height="100" fill="#fdf8ec"/><circle cx="122" cy="26" r="13" fill="#ffc400"/><path d="M122 5v-4M143 26h5M101 26h-5M137 11l4-4M107 11l-4-4M137 41l4 4" stroke="#ffc400" stroke-width="4" stroke-linecap="round"/><path d="M34 82V52l25-22 25 22v30z" fill="#ff8f7d" stroke="#2b2733" stroke-width="4" stroke-linejoin="round"/><path d="M27 57 59 28l32 29" fill="none" stroke="#2b2733" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/><path d="M52 82V64h14v18" fill="#7a4a2b" stroke="#2b2733" stroke-width="4"/><path d="M8 84c30-5 90 4 118-1" fill="none" stroke="#1f9d55" stroke-width="6" stroke-linecap="round"/><g transform="rotate(38 128 72)"><rect x="121" y="38" width="14" height="38" fill="#2f6fed"/><path d="m121 76 7 15 7-15z" fill="#f5c9a6"/><path d="m126 87 2 4 2-4z" fill="#2b2733"/><rect x="121" y="32" width="14" height="8" rx="3" fill="#ff5fa2"/></g>`,
  charades: () => `<rect width="160" height="100" fill="#8c1f3f"/><path d="M0 0h26c0 34-8 60-26 76zM160 0h-26c0 34 8 60 26 76z" fill="#d23a5e"/><path d="M26 0h108v9H26z" fill="#d23a5e"/><ellipse cx="80" cy="92" rx="66" ry="14" fill="#ffd98a"/><g stroke="#241a2e" stroke-width="7" stroke-linecap="round" stroke-linejoin="round" fill="none"><path d="M80 44v22M80 66l-13 23M80 66l15 21M80 48 58 34M80 48l22-14 8-14"/></g><circle cx="80" cy="30" r="11" fill="#fff4e2" stroke="#241a2e" stroke-width="4"/><path d="M75 33c3 4 8 4 10 0M76 27h.01M84 27h.01" stroke="#241a2e" stroke-width="3" stroke-linecap="round" fill="none"/><path d="M116 14c-3-7 7-10 9-4s-6 6-6 11M119 27h.01" stroke="#ffd98a" stroke-width="4" stroke-linecap="round" fill="none"/>`,
  lastcard: () => `<rect width="160" height="100" fill="#233a5e"/>${[['#e5383b', -24, 40, '7'], ['#f4b400', -8, 62, '+2'], ['#1f9d55', 8, 86, '3'], ['#2f6fed', 24, 108, '9']].map(([c, r, x, t]) => `<g transform="translate(${x} ${34 + Math.abs(r) * 0.5}) rotate(${r})"><rect x="-20" y="-28" width="40" height="60" rx="7" fill="#fff"/><rect x="-16" y="-24" width="32" height="52" rx="4" fill="${c}"/><text x="0" y="11" text-anchor="middle" font-size="${t.length > 1 ? 20 : 27}" font-weight="800" fill="#fff" font-family="system-ui,sans-serif">${t}</text></g>`).join('')}`,
  agents: () => `<rect width="160" height="100" fill="#e9dfcc"/>${range(4).flatMap((r) => range(4).map((c) => { const k = ['#f6efdf', '#e5484d', '#f6efdf', '#2f7fdb', '#2f7fdb', '#f6efdf', '#e5484d', '#f6efdf', '#f6efdf', '#e5484d', '#25222c', '#2f7fdb', '#e5484d', '#f6efdf', '#2f7fdb', '#f6efdf'][r * 4 + c]; return `<rect x="${6 + c * 38}" y="${5 + r * 24}" width="34" height="19" rx="3" fill="${k}" stroke="#c9b995" stroke-width="1"/><path d="M${13 + c * 38} ${15 + r * 24}h${[20, 14, 18, 16][(r + c) % 4]}" stroke="${k === '#f6efdf' ? '#6d6350' : '#fff'}" stroke-width="3.5" stroke-linecap="round"/>`; })).join('')}`,
  phone: () => `<rect width="160" height="100" fill="#4b3a8f"/><g transform="translate(14 16) rotate(-5)"><rect width="60" height="28" rx="8" fill="#fff"/><path d="m14 28 0 10 11-10z" fill="#fff"/><path d="M10 11h38M10 19h26" stroke="#8d82bd" stroke-width="4" stroke-linecap="round"/></g><g transform="translate(82 10) rotate(4)"><rect width="64" height="48" rx="6" fill="#fff"/><path d="M18 36c-6-18 26-24 28-6 6-2 8 6 2 7z" fill="#ff9db5" stroke="#2b2733" stroke-width="2.5"/><circle cx="39" cy="25" r="1.8" fill="#2b2733"/><path d="M22 37v5M34 37v5M17 30c-5-2-5-7-2-8" stroke="#2b2733" stroke-width="2.5" stroke-linecap="round" fill="none"/></g><g transform="translate(26 62) rotate(3)"><rect width="78" height="26" rx="8" fill="#ffd23f"/><path d="M11 9h52M11 17h34" stroke="#a37b00" stroke-width="4" stroke-linecap="round"/></g><path d="M118 66c10 2 12 10 6 18m0 0 1-8m-1 8 8-3" stroke="#fff" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>`,
  imposter: () => `<rect width="160" height="100" fill="#1d5560"/>${[[30, '#f4b400'], [63, '#f4b400'], [130, '#f4b400']].map(([x, c]) => `<g transform="translate(${x} 52)"><path d="M-17 40c0-26 34-26 34 0z" fill="${c}"/><circle r="13" cy="-2" fill="#ffe3b8"/><path d="M-5-3h.01M5-3h.01M-4 4c2 2 6 2 8 0" stroke="#2b2733" stroke-width="3" stroke-linecap="round" fill="none"/></g>`).join('')}<g transform="translate(97 52)"><path d="M-17 40c0-26 34-26 34 0z" fill="#e5484d"/><circle r="13" cy="-2" fill="#ffe3b8"/><path d="M-14-7h28v7c-5 5-10 3-14-1-4 4-9 6-14 1z" fill="#25222c"/><path d="M-6-3h.01M6-3h.01" stroke="#fff" stroke-width="3.5" stroke-linecap="round"/><path d="M-4 7c2-2 5-2 8-1" stroke="#2b2733" stroke-width="2.5" stroke-linecap="round" fill="none"/></g><path d="M89 19c0-9 15-9 15 0 0 6-7 5-7 11M97 36h.01" stroke="#fff" stroke-width="4.5" stroke-linecap="round" fill="none"/>`,
};
export const picture = (kind) => draw('0 0 160 100', (ART[kind] || (() => ''))(), 'gm-art', 'preserveAspectRatio="xMidYMid slice"');

// ------------------------------------------------------------------ motion --
const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
/**
 * Play keyframes on a freshly drawn element. `elapsed` is how long ago the change happened: the boards are redrawn on
 * every update, so a redraw in the middle of a movement picks it up where it was instead of starting over.
 */
export function play(el, frames, { duration, delay = 0, elapsed = 0, easing = 'ease-out' }) {
  if (!el || !el.animate || calm() || elapsed >= duration + delay) return;
  const a = el.animate(frames, { duration, delay, easing, fill: 'backwards' });
  a.currentTime = elapsed;
}
/** Slide `piece` into its square from the square it came from. */
export function slideFrom(piece, fromEl, toEl, opts) {
  if (!piece || !fromEl || !toEl) return;
  const a = fromEl.getBoundingClientRect(), b = toEl.getBoundingClientRect();
  play(piece, [{ transform: `translate(${a.left - b.left}px, ${a.top - b.top}px)`, zIndex: 5 }, { transform: 'none', zIndex: 5 }], { duration: 220, ...opts });
}
export const confetti = (colors) => h('div', { class: 'pg-confetti', 'aria-hidden': 'true' },
  ...Array.from({ length: 28 }, (_, k) => h('i', { style: `left:${(k * 37) % 100}%;animation-delay:${(k % 7) * 0.12}s;background:${colors[k % colors.length]}` })));
