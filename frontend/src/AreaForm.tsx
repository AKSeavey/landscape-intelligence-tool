import type { Geometry } from 'geojson'
import { type FormEvent, useState } from 'react'
import type { DemoArea } from './api'
import type { DrawMode } from './MapView'

interface Props {
  demoAreas: DemoArea[]
  drawMode: DrawMode | null
  onDrawMode: (mode: DrawMode | null) => void
  onGeometry: (geometry: Geometry, name: string) => void
  onFile: (file: File) => void
}

function square(lat: number, lon: number, km: number): Geometry {
  const dLat = km / 2 / 110.95
  const dLon = km / 2 / (111.32 * Math.cos((lat * Math.PI) / 180))
  const [w, e, s, n] = [lon - dLon, lon + dLon, lat - dLat, lat + dLat]
  return { type: 'Polygon', coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] }
}

const HELP: Record<DrawMode, string> = {
  rectangle: 'Tap one corner on the map, then the opposite corner.',
  polygon: 'Tap to add points. Tap the last point again to finish.',
}

export function AreaForm({ demoAreas, drawMode, onDrawMode, onGeometry, onFile }: Props) {
  const [coordinates, setCoordinates] = useState('')
  const [size, setSize] = useState('5')
  const [error, setError] = useState('')

  function submit(event: FormEvent) {
    event.preventDefault()
    const parts = coordinates.split(/[\s,]+/).filter(Boolean).map(Number)
    const [lat, lon] = parts
    const km = Number(size)
    if (parts.length !== 2 || !(Math.abs(lat) <= 85) || !(Math.abs(lon) <= 180)) {
      return setError('Enter latitude, then longitude, such as 35.19, -106.64.')
    }
    if (!(km > 0 && km <= 50)) return setError('Enter a width from 0.1 to 50 km.')
    setError('')
    onGeometry(square(lat, lon, km), `${lat.toFixed(4)}, ${lon.toFixed(4)}`)
  }

  return (
    <>
      <section>
        <h2>Example areas</h2>
        <ul className="demos">
          {demoAreas.map((demo) => (
            <li key={demo.id}>
              <button type="button" onClick={() => onGeometry(demo.geometry, demo.name)}>
                <strong>{demo.name}</strong>
                <span>{demo.description}</span>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h2>Draw on the map</h2>
        <div className="row">
          {(['rectangle', 'polygon'] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              className="secondary"
              aria-pressed={drawMode === mode}
              onClick={() => onDrawMode(drawMode === mode ? null : mode)}
            >
              {mode === 'rectangle' ? 'Rectangle' : 'Polygon'}
            </button>
          ))}
        </div>
        {drawMode && <p className="hint" role="status">{HELP[drawMode]}</p>}
      </section>
      <section>
        <h2>Enter coordinates</h2>
        <form className="coordinates" onSubmit={submit} noValidate>
          <label>
            Latitude, longitude
            <input
              value={coordinates}
              onChange={(e) => setCoordinates(e.target.value)}
              placeholder="35.19, -106.64"
              autoComplete="off"
            />
          </label>
          <label>
            Width (km)
            <input value={size} onChange={(e) => setSize(e.target.value)} inputMode="decimal" />
          </label>
          <button type="submit" className="secondary">Set area</button>
        </form>
        {error && <p className="error" role="alert">{error}</p>}
      </section>
      <section>
        <h2>Upload a boundary</h2>
        <label className="upload">
          GeoJSON or KML, up to 2 MB
          <input
            type="file"
            accept=".geojson,.json,.kml"
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) onFile(file)
            }}
          />
        </label>
      </section>
    </>
  )
}
