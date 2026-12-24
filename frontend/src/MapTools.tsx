import { type PointerEvent, type RefObject, useEffect, useRef, useState } from 'react'

export interface Rect {
  x: number
  y: number
  width: number
  height: number
}

export interface Compare {
  left: number
  right: number
}

const STEP_MS = 700
const MIN_RECT = 40

const at = (e: PointerEvent, element: Element) => {
  const box = element.getBoundingClientRect()
  return {
    x: Math.min(Math.max(e.clientX - box.left, 0), box.width),
    y: Math.min(Math.max(e.clientY - box.top, 0), box.height),
    width: box.width,
  }
}

interface TimeProps {
  years: number[]
  year: number
  shown: boolean
  compare: Compare | null
  onYear: (year: number) => void
  onCompare: (compare: Compare | null) => void
}

export function TimeControls({ years, year, shown, compare, onYear, onCompare }: TimeProps) {
  const [playing, setPlaying] = useState(false)
  const index = Math.max(0, years.indexOf(year))
  const last = years.length - 1

  // Wait for each map to appear before moving on, so a slow connection never skips a year.
  useEffect(() => {
    if (!playing || !shown) return
    const timer = setTimeout(() => {
      if (index < last) onYear(years[index + 1])
      if (index >= last - 1) setPlaying(false)
    }, STEP_MS)
    return () => clearTimeout(timer)
  }, [playing, shown, index, last, years, onYear])

  if (compare) {
    const choose = (side: keyof Compare, label: string) => (
      <label className="inline">
        {label}
        <select
          value={compare[side]}
          onChange={(e) => onCompare({ ...compare, [side]: Number(e.target.value) })}
        >
          {years.map((y) => <option key={y}>{y}</option>)}
        </select>
      </label>
    )
    return (
      <div className="time">
        {choose('left', 'Left')}
        {choose('right', 'Right')}
        <button type="button" className="secondary" onClick={() => onCompare(null)}>
          Exit compare
        </button>
      </div>
    )
  }
  return (
    <div className="time">
      <button
        type="button"
        className="secondary play"
        onClick={() => {
          if (!playing && index === last) onYear(years[0])
          setPlaying(!playing)
        }}
      >
        {playing ? 'Pause' : 'Play'}
      </button>
      <input
        type="range"
        aria-label="Land cover year on map"
        aria-valuetext={String(year)}
        min={0}
        max={last}
        value={index}
        onChange={(e) => {
          setPlaying(false)
          onYear(years[Number(e.target.value)])
        }}
      />
      <output aria-live="off" className={shown ? '' : 'pending'}>{year}</output>
      <button
        type="button"
        className="secondary"
        onClick={() => {
          setPlaying(false)
          onCompare({ left: years[0], right: years[last] })
        }}
      >
        Compare years
      </button>
    </div>
  )
}

interface SwipeProps {
  compare: Compare
  position: number
  onPosition: (position: number) => void
}

export function SwipeBar({ compare, position, onPosition }: SwipeProps) {
  const root = useRef<HTMLDivElement>(null)
  const move = (e: PointerEvent) => {
    if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
    const point = at(e, root.current!)
    onPosition(point.x / point.width)
  }
  return (
    <div ref={root} className="swipe">
      <span className="tag" style={{ right: `calc(${(1 - position) * 100}% + 1.75rem)` }}>
        {compare.left}
      </span>
      <span className="tag" style={{ left: `calc(${position * 100}% + 1.75rem)` }}>
        {compare.right}
      </span>
      <div
        role="slider"
        tabIndex={0}
        aria-label={`Divider between ${compare.left} and ${compare.right}`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(position * 100)}
        className="divider"
        style={{ left: `${position * 100}%` }}
        onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
        onPointerMove={move}
        onKeyDown={(e) => {
          const step = { ArrowLeft: -0.02, ArrowRight: 0.02 }[e.key]
          if (!step) return
          e.preventDefault()
          onPosition(Math.min(1, Math.max(0, position + step)))
        }}
      >
        <i aria-hidden="true">&#8596;</i>
      </div>
    </div>
  )
}

interface CropProps {
  onCrop: (rect: Rect) => void
  onCancel: () => void
}

export function CropOverlay({ onCrop, onCancel }: CropProps) {
  const start = useRef<{ x: number; y: number } | null>(null)
  const [rect, setRect] = useState<Rect | null>(null)

  useEffect(() => {
    const cancel = (e: KeyboardEvent) => e.key === 'Escape' && onCancel()
    addEventListener('keydown', cancel)
    return () => removeEventListener('keydown', cancel)
  }, [onCancel])

  return (
    <div
      className="crop"
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId)
        start.current = at(e, e.currentTarget)
        setRect(null)
      }}
      onPointerMove={(e) => {
        if (!start.current) return
        const { x, y } = at(e, e.currentTarget)
        const from = start.current
        setRect({
          x: Math.min(x, from.x),
          y: Math.min(y, from.y),
          width: Math.abs(x - from.x),
          height: Math.abs(y - from.y),
        })
      }}
      onPointerUp={() => {
        start.current = null
        if (rect && rect.width >= MIN_RECT && rect.height >= MIN_RECT) onCrop(rect)
        else setRect(null)
      }}
      onPointerCancel={() => {
        start.current = null
        setRect(null)
      }}
    >
      {rect && (
        <div
          className="crop-rect"
          style={{ left: rect.x, top: rect.y, width: rect.width, height: rect.height }}
        />
      )}
      {!rect && (
        <p>
          Drag a rectangle around the part to save.{' '}
          <button
            type="button"
            className="link"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={onCancel}
          >
            Cancel
          </button>
        </p>
      )}
    </div>
  )
}

interface SaveProps {
  saving: boolean
  ready: boolean
  onView: () => void
  onRectangle: () => void
}

export function SaveMenu({ saving, ready, onView, onRectangle }: SaveProps) {
  const menu: RefObject<HTMLDetailsElement | null> = useRef(null)
  const pick = (action: () => void) => () => {
    menu.current!.open = false
    action()
  }
  return (
    <details ref={menu} className="menu">
      <summary>{saving ? 'Saving\u2026' : 'Save image'}</summary>
      <div>
        <button type="button" disabled={saving || !ready} onClick={pick(onView)}>Current view</button>
        <button type="button" disabled={saving || !ready} onClick={pick(onRectangle)}>
          Drag a rectangle
        </button>
      </div>
    </details>
  )
}
