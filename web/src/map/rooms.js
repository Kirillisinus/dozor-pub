// Помещения уровня: прямоугольники в долях плана. Та же логика, что backend/dozor/rooms.py.

// Помещение, в которое попадает точка; при вложенных — наименьшее по площади
export function roomAt(rooms, x, y) {
  let best = null
  let bestArea = Infinity
  for (const r of rooms) {
    if (x < r.x1 || x > r.x2 || y < r.y1 || y > r.y2) continue
    const area = (r.x2 - r.x1) * (r.y2 - r.y1)
    if (area < bestArea) {
      best = r
      bestArea = area
    }
  }
  return best
}

// Место установки: «Уровень, помещение», иначе введённое вручную, иначе null
export function placeText(levelName, roomName, location) {
  if (levelName && roomName) return `${levelName}, ${roomName}`
  return location || null
}
