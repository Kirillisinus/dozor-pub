import {
  Circle, Diamond, EthernetPort, Monitor, Printer, Server, Square, Triangle, Wifi,
} from 'lucide-static'

// Значки типов узлов, пиктограммы состояний, HTML маркера (таблица 1.1 записки).

export function escapeHtml(s) {
  return String(s)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')
}

export const TYPE_LABELS = {
  switch: 'Коммутатор',
  server: 'Сервер',
  pc: 'ПК',
  printer: 'Принтер',
  ap: 'Точка доступа',
}

export const STATE_LABELS = {
  ok: 'Норма',
  warning: 'Предупреждение',
  alarm: 'Авария',
  no_data: 'Нет данных',
}

export const TYPE_ICONS = {
  switch: EthernetPort,
  server: Server,
  pc: Monitor,
  printer: Printer,
  ap: Wifi,
}

function statusIcon(svg, color) {
  return svg
    .replace('width="24"', 'width="16"')
    .replace('height="24"', 'height="16"')
    .replace('fill="none"', 'fill="' + color + '"')
    .replace('stroke="currentColor"', 'stroke="#fff"')
}

export const STATE_ICONS = {
  ok: statusIcon(Circle, '#2e9e4f'),
  warning: statusIcon(Triangle, '#e6b800'),
  alarm: statusIcon(Diamond, '#d93025'),
  no_data: statusIcon(Square, '#9aa0a6'),
}

// Линии связи: цвет — состояние (записка §6.9), тонкая линия на белой подложке.
// Авария и отсутствие данных различаются толщиной и длиной штрихов.
export const LINK_STYLES = {
  ok: { color: '#2e9e4f', weight: 2 },
  alarm: { color: '#d93025', weight: 3, dashArray: '8 5' },
  no_data: { color: '#7d848c', weight: 2, dashArray: '2 5' },
}

export function linkStyle(state) {
  return LINK_STYLES[state] ?? LINK_STYLES.no_data
}

export function nodeIconHtml(node) {
  const type = TYPE_ICONS[node.type] ?? TYPE_ICONS.pc
  const state = STATE_ICONS[node.state] ?? STATE_ICONS.no_data
  return (
    `<div class="node-marker">` +
    `<div class="node-marker__icon">${type}<span class="node-marker__state">${state}</span></div>` +
    `<div class="node-marker__label">${escapeHtml(node.name)}</div>` +
    `</div>`
  )
}
