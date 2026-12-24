import type { Map as MapLibre } from 'maplibre-gl'
import type { Compare, Rect } from './MapTools'

export interface ImageDetails {
  title: string
  lines: string[]
  legend: { color: string; label: string }[]
  credits: string
  compare: Compare | null
  position: number
}

const FONT = "'Libre Franklin Variable', system-ui, sans-serif"
const INK = '#17211b'
const MUTED = '#55605a'
const IDLE_TIMEOUT_MS = 15_000

const settled = (map: MapLibre) =>
  new Promise<void>((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new Error('The map is still loading. Try saving the image again.')),
      IDLE_TIMEOUT_MS,
    )
    map.once('idle', () => {
      clearTimeout(timer)
      resolve()
    })
    map.triggerRepaint()
  })

/** Copy the map while its drawing buffer is still valid, which is only during a render. */
const capture = (map: MapLibre) =>
  new Promise<HTMLCanvasElement>((resolve) => {
    map.once('render', () => {
      const source = map.getCanvas()
      const copy = document.createElement('canvas')
      copy.width = source.width
      copy.height = source.height
      copy.getContext('2d')!.drawImage(source, 0, 0)
      resolve(copy)
    })
    map.triggerRepaint()
  })

function wrap(ctx: CanvasRenderingContext2D, text: string, width: number): string[] {
  const lines: string[] = []
  let line = ''
  for (const word of text.split(' ')) {
    const next = line ? `${line} ${word}` : word
    if (line && ctx.measureText(next).width > width) {
      lines.push(line)
      line = word
    } else line = next
  }
  return line ? [...lines, line] : lines
}

function drawScale(ctx: CanvasRenderingContext2D, map: MapLibre, crop: Rect) {
  const y = crop.y + crop.height / 2
  const x = crop.x + crop.width / 2
  // Measure a short span: the shortest route between far edges can cross the other way.
  const perPixel = map.unproject([x - 5, y]).distanceTo(map.unproject([x + 5, y])) / 10
  const target = Math.min(140, crop.width / 3) * perPixel
  const power = 10 ** Math.floor(Math.log10(target))
  const length = [5, 2, 1].map((n) => n * power).find((n) => n <= target)!
  const label = length >= 1000 ? `${length / 1000} km` : `${length} m`
  const width = length / perPixel
  const top = crop.height - 34
  ctx.fillStyle = '#ffffffe6'
  ctx.fillRect(8, top, Math.max(width, 34) + 16, 26)
  ctx.fillStyle = INK
  ctx.font = `500 11px ${FONT}`
  ctx.fillText(label, 16, top + 12)
  ctx.fillRect(16, top + 17, width, 3)
}

function drawNorth(ctx: CanvasRenderingContext2D, crop: Rect) {
  const x = crop.width - 22
  const y = crop.height - 42
  ctx.fillStyle = '#ffffffe6'
  ctx.fillRect(x - 14, y - 4, 28, 38)
  ctx.fillStyle = INK
  ctx.beginPath()
  ctx.moveTo(x, y)
  ctx.lineTo(x + 7, y + 16)
  ctx.lineTo(x, y + 12)
  ctx.lineTo(x - 7, y + 16)
  ctx.fill()
  ctx.font = `650 11px ${FONT}`
  ctx.textAlign = 'center'
  ctx.fillText('N', x, y + 29)
  ctx.textAlign = 'left'
}

function drawCompare(
  ctx: CanvasRenderingContext2D,
  crop: Rect,
  compare: Compare,
  divider: number,
) {
  const x = divider - crop.x
  const tag = (text: string, left: number) => {
    ctx.fillStyle = INK
    ctx.fillRect(left, 8, 46, 24)
    ctx.fillStyle = '#ffffff'
    ctx.font = `650 13px ${FONT}`
    ctx.fillText(text, left + 7, 25)
  }
  if (x > 0 && x < crop.width) {
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(x - 2, 0, 4, crop.height)
  }
  const room = 62
  if (x >= room) tag(String(compare.left), Math.max(8, Math.min(x, crop.width) - 54))
  if (crop.width - x >= room) tag(String(compare.right), Math.min(crop.width - 54, Math.max(x, 0) + 8))
}

export async function saveMapImage(map: MapLibre, area: Rect | null, details: ImageDetails) {
  const element = map.getCanvas()
  const view = { x: 0, y: 0, width: element.clientWidth, height: element.clientHeight }
  const crop = area ?? view
  const ratio = map.getPixelRatio()
  let source: HTMLCanvasElement
  try {
    map.setPixelRatio(Math.max(2, ratio))
    await settled(map)
    source = await capture(map)
  } finally {
    map.setPixelRatio(ratio)
  }
  const scale = source.width / view.width

  const width = Math.max(crop.width, 540)
  const inner = width - 32
  const output = document.createElement('canvas')
  const ctx = output.getContext('2d')!
  ctx.font = `400 11px ${FONT}`
  const credits = wrap(ctx, details.credits, inner)
  ctx.font = `400 13px ${FONT}`
  const lines = details.lines.flatMap((text) => wrap(ctx, text, inner))
  const widest = Math.max(0, ...details.legend.map((i) => ctx.measureText(i.label).width))
  const columns = Math.max(1, Math.floor(inner / (widest + 40)))
  const rows = Math.ceil(details.legend.length / columns)
  ctx.font = `700 17px ${FONT}`
  const titles = wrap(ctx, details.title, inner)
  const footer =
    20 + titles.length * 22 + lines.length * 18 + rows * 20 + (rows ? 12 : 0) + credits.length * 15 + 14

  output.width = Math.round(width * scale)
  output.height = Math.round((crop.height + footer) * scale)
  ctx.scale(scale, scale)
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, width, crop.height + footer)

  ctx.save()
  ctx.translate((width - crop.width) / 2, 0)
  ctx.beginPath()
  ctx.rect(0, 0, crop.width, crop.height)
  ctx.clip()
  ctx.drawImage(
    source,
    crop.x * scale,
    crop.y * scale,
    crop.width * scale,
    crop.height * scale,
    0,
    0,
    crop.width,
    crop.height,
  )
  if (details.compare) drawCompare(ctx, crop, details.compare, details.position * view.width)
  drawScale(ctx, map, crop)
  drawNorth(ctx, crop)
  ctx.restore()

  let y = crop.height + 26
  const write = (texts: string[], font: string, color: string, step: number) => {
    ctx.font = `${font} ${FONT}`
    ctx.fillStyle = color
    for (const text of texts) {
      ctx.fillText(text, 16, y)
      y += step
    }
  }
  write(titles, '700 17px', INK, 22)
  write(lines, '400 13px', INK, 18)
  if (rows) y += 4
  ctx.font = `400 13px ${FONT}`
  details.legend.forEach((item, i) => {
    const left = 16 + (i % columns) * (inner / columns)
    const top = y + Math.floor(i / columns) * 20
    ctx.fillStyle = item.color
    ctx.fillRect(left, top - 11, 13, 13)
    ctx.strokeStyle = '#0003'
    ctx.strokeRect(left, top - 11, 13, 13)
    ctx.fillStyle = INK
    ctx.fillText(item.label, left + 21, top)
  })
  y += rows * 20 + (rows ? 4 : 0)
  write(credits, '400 11px', MUTED, 15)

  const blob = await new Promise<Blob | null>((resolve) => output.toBlob(resolve, 'image/png'))
  if (!blob) throw new Error('The image could not be created. Try a smaller area.')
  const link = document.createElement('a')
  const slug = details.title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
  link.href = URL.createObjectURL(blob)
  link.download = `lit-${slug || 'map'}.png`
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000)
}
