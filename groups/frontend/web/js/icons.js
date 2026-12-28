// Minimal, original line icons; all icons inherit currentColor.
const ICONS = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.6"/><rect x="14" y="3" width="7" height="7" rx="1.6"/><rect x="3" y="14" width="7" height="7" rx="1.6"/><rect x="14" y="14" width="7" height="7" rx="1.6"/>',
  chip: '<rect x="6" y="6" width="12" height="12" rx="2.2"/><rect x="10" y="10" width="4" height="4" rx=".7"/><path d="M9 2.5V6M15 2.5V6M9 18v3.5M15 18v3.5M2.5 9H6M2.5 15H6M18 9h3.5M18 15h3.5"/>',
  plug: '<path d="M9 2.5V8M15 2.5V8M6 8h12v3a6 6 0 0 1-12 0V8ZM12 17v4.5"/>',
  chart: '<path d="M3.5 3.5v17h17"/><path d="m7.5 15 3.6-4.7 3 2.9 4.6-6.5"/>',
  activity: '<path d="M2.5 12h4.2l2.6-7 5 14 2.5-7h4.7"/>',
  layers: '<path d="m12 2.5 9 4.8-9 4.8-9-4.8 9-4.8Z"/><path d="m3 12.1 9 4.8 9-4.8M3 16.8l9 4.8 9-4.8"/>',
  logout: '<path d="M9.5 21H5.5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 16.5l4.5-4.5L16 7.5M20.5 12h-11"/>',
  refresh: '<path d="M20.2 11.2A8.2 8.2 0 0 0 5.5 7.6M3.8 3.7v4.5h4.5M3.8 12.8a8.2 8.2 0 0 0 14.7 3.6M20.2 20.3v-4.5h-4.5"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  x: '<path d="m6.5 6.5 11 11M17.5 6.5l-11 11"/>',
  shield: '<path d="M12 21.6s7.8-3.9 7.8-9.8V5.2L12 2.4 4.2 5.2v6.6c0 5.9 7.8 9.8 7.8 9.8Z"/><path d="m8.8 12.1 2.2 2.2 4.2-4.5"/>',
  flask: '<path d="M9 2.8h6M10 2.8v6.1l-5 9.1a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9.1V2.8"/><path d="M7.4 15.2h9.2"/>',
  wrench: '<path d="M14.9 6.1a3.9 3.9 0 0 0-5.3 5.3L3 18l3 3 6.6-6.6a3.9 3.9 0 0 0 5.3-5.3l-2.6 2.6-2.4-.6-.6-2.4 2.6-2.6Z"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4.5 20.5c.8-3.4 3.7-5.5 7.5-5.5s6.7 2.1 7.5 5.5"/>',
  users: '<path d="M16 20v-1.7a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4V20"/><circle cx="9.5" cy="7.3" r="3.6"/><path d="M21 20v-1.7a4 4 0 0 0-3-3.9M16.6 3.9a3.6 3.6 0 0 1 0 7"/>',
  play: '<path d="m8 5 11 7-11 7V5Z"/>',
  pause: '<path d="M8.5 5v14M15.5 5v14"/>',
  zap: '<path d="m13.2 2.5-8.8 11h6.4l-1 8 8.9-11.5h-6.4l.9-7.5Z"/>',
  check: '<path d="m4.5 12.5 4.8 4.8L19.5 6.8"/>',
  checkCircle: '<circle cx="12" cy="12" r="9.2"/><path d="m7.8 12.2 2.8 2.8 5.6-6"/>',
  alert: '<path d="M12 3.2 2.8 19.3a1.2 1.2 0 0 0 1 1.8h16.4a1.2 1.2 0 0 0 1-1.8L12 3.2Z"/><path d="M12 9v4.6M12 17.1v.2"/>',
  info: '<circle cx="12" cy="12" r="9.2"/><path d="M12 11v5.2M12 7.5v.2"/>',
  arrowRight: '<path d="M4 12h16M14 6l6 6-6 6"/>',
  arrowUpRight: '<path d="M7 17 17 7M8 7h9v9"/>',
  chevronRight: '<path d="m9 5 7 7-7 7"/>',
  chevronDown: '<path d="m5 9 7 7 7-7"/>',
  search: '<circle cx="10.8" cy="10.8" r="6.8"/><path d="m16 16 5 5"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.2M7 16.5h.2M11 7.5h5M11 16.5h5"/>',
  clock: '<circle cx="12" cy="12" r="9.2"/><path d="M12 7v5.4l3.5 2.1"/>',
  download: '<path d="M12 3v12M7 10.5l5 5 5-5M4 20.5h16"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  stop: '<rect x="5.5" y="5.5" width="13" height="13" rx="2"/>',
  rotate: '<path d="M20 7v5h-5M4 17v-5h5M18.5 12a7 7 0 0 0-12.2-4.3M5.5 12a7 7 0 0 0 12.2 4.3"/>',
  sliders: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h7M15 18h5"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="13" cy="18" r="2"/>',
  lock: '<rect x="4.5" y="10" width="15" height="11" rx="2.5"/><path d="M8 10V7.2a4 4 0 0 1 8 0V10M12 14.5v2.5"/>',
  eye: '<path d="M2.5 12S6 5.8 12 5.8 21.5 12 21.5 12 18 18.2 12 18.2 2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="2.8"/>',
  power: '<path d="M12 3v9M6.2 6.6a8.2 8.2 0 1 0 11.6 0"/>',
  circleDot: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="2" fill="currentColor" stroke="none"/>',
  folder: '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H10l2 2.4h6.5A2.5 2.5 0 0 1 21 9.9v7.6a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5v-10Z"/>',
  fileText: '<path d="M6 2.8h7l5 5V21H6V2.8Z"/><path d="M13 2.8V8h5M9 12h6M9 16h6"/>',
  bell: '<path d="M18 8.8a6 6 0 0 0-12 0c0 7-2.7 7-2.7 8.7h17.4C20.7 15.8 18 15.8 18 8.8Z"/><path d="M10 21h4"/>',
  hand: '<path d="M8.5 12V5.2a1.7 1.7 0 0 1 3.4 0V11M11.9 11V3.8a1.7 1.7 0 0 1 3.4 0V11M15.3 11V5.1a1.7 1.7 0 0 1 3.4 0V14a7 7 0 0 1-7 7H11a6 6 0 0 1-4.7-2.3L3.6 16a1.8 1.8 0 0 1 2.8-2.2l2.1 2.2"/>',
  circle: '<circle cx="12" cy="12" r="8.5"/>',
};

export function icon(name, { size = 18, stroke = 1.8, className = "" } = {}) {
  const body = ICONS[name] || ICONS.circle;
  return `<svg class="icon ${className}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${stroke}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${body}</svg>`;
}

export function brandMark(size = 38) {
  return `<svg class="brand-mark" width="${size}" height="${size}" viewBox="0 0 40 40" role="img" aria-label="衡析标志">
    <rect width="40" height="40" rx="12" fill="#daf36b"/>
    <path d="M7.5 23.5h4.2l2.8-9.4 4.1 15 4.4-19 2.8 13.4h6.7" fill="none" stroke="#10241e" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
}
