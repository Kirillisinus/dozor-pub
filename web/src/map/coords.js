// Перевод долей плана (0…1, начало — левый верхний угол) в координаты Leaflet CRS.Simple.

export function clamp01(v) {
  return Math.min(1, Math.max(0, v))
}

// Формула 4.4: широта растёт вверх, поэтому y инвертируется
export function toMap(x, y, w, h) {
  return [h * (1 - y), w * x]
}

export function fromMap(lat, lng, w, h) {
  return { x: clamp01(lng / w), y: clamp01(1 - lat / h) }
}
