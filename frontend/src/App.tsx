import type { Geometry } from 'geojson'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  type AOI,
  createProfile,
  type DemoArea,
  getDemoAreas,
  getYears,
  type Profile,
  type ProfileOptions,
  type Scene,
  uploadArea,
  validateArea,
} from './api'
import { AreaForm } from './AreaForm'
import { area } from './format'
import { type DrawMode, type Layer, MapView } from './MapView'
import { ProfilePanel } from './ProfilePanel'

const isoDay = (daysAgo: number) =>
  new Date(Date.now() - daysAgo * 86_400_000).toISOString().slice(0, 10)

const LAYERS: [Layer, string][] = [
  ['land_cover', 'Land cover'],
  ['land_cover_change', 'Land cover change'],
  ['biomes', 'Biomes and ecoregions'],
  ['ecoregions', 'EPA ecoregions'],
  ['none', 'No layer'],
]

export function App() {
  const [demoAreas, setDemoAreas] = useState<DemoArea[]>([])
  const [years, setYears] = useState<number[]>([])
  const [options, setOptions] = useState<ProfileOptions>(() => ({
    land_cover_year: null,
    compare_year: null,
    imagery_start: isoDay(90),
    imagery_end: isoDay(0),
    max_cloud_percent: 20,
  }))
  const [drawMode, setDrawMode] = useState<DrawMode | null>(null)
  const [aoi, setAoi] = useState<AOI | null>(null)
  const [profile, setProfile] = useState<Profile | null>(null)
  const [scene, setScene] = useState<Scene | null>(null)
  const [layer, setLayer] = useState<Layer>('land_cover')
  const [opacity, setOpacity] = useState(0.8)
  const [satellite, setSatellite] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const running = useRef<AbortController | null>(null)
  const mapPane = useRef<HTMLElement>(null)
  const panel = useRef<HTMLElement>(null)

  useEffect(() => {
    getDemoAreas().then(setDemoAreas, (e: Error) => setError(e.message))
    getYears().then((list) => setYears([...list].reverse()), () => setYears([]))
  }, [])

  const reset = useCallback(() => {
    running.current?.abort()
    setAoi(null)
    setProfile(null)
    setScene(null)
    setBusy(false)
    setError('')
  }, [])

  const accept = useCallback(
    async (pending: Promise<AOI>) => {
      reset()
      setDrawMode(null)
      try {
        setAoi(await pending)
        panel.current?.scrollTo({ top: 0 })
      } catch (e) {
        setError((e as Error).message)
      }
    },
    [reset],
  )

  const onDrawn = useCallback(
    (geometry: Geometry) => void accept(validateArea(geometry, 'Drawn area')),
    [accept],
  )

  function startDrawing(mode: DrawMode | null) {
    setDrawMode(mode)
    setError('')
    if (mode) mapPane.current?.scrollIntoView({ block: 'nearest' })
  }

  async function analyze(target: AOI) {
    const controller = new AbortController()
    running.current?.abort()
    running.current = controller
    setBusy(true)
    setError('')
    setScene(null)
    try {
      const result = await createProfile(target, options, controller.signal)
      if (!controller.signal.aborted) setProfile(result)
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message)
    } finally {
      if (running.current === controller) setBusy(false)
    }
  }

  const latest = options.land_cover_year ?? years[0]
  const earlier = years.filter((year) => year < latest)

  function chooseYear(value: string) {
    const year = value ? Number(value) : null
    const compare = options.compare_year
    const keep = compare !== null && (year === null || compare < year)
    update({ land_cover_year: year, compare_year: keep ? compare : null })
  }

  const update = (change: Partial<ProfileOptions>) => setOptions({ ...options, ...change })

  return (
    <div className="app">
      <main ref={mapPane} className="map-pane">
        <MapView
          aoi={aoi}
          profile={profile}
          drawMode={drawMode}
          onDrawn={onDrawn}
          layer={layer}
          opacity={opacity}
          satellite={satellite}
          footprint={scene?.footprint ?? null}
          onError={setError}
        />
        <div className="map-controls">
          <label className="check">
            <input
              type="checkbox"
              checked={satellite}
              onChange={(e) => setSatellite(e.target.checked)}
            />
            Aerial photo
          </label>
          {profile && (
            <>
              <select
                aria-label="Map layer"
                value={layer}
                onChange={(e) => setLayer(e.target.value as Layer)}
              >
                {LAYERS.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
              </select>
              <input
                type="range"
                aria-label="Layer opacity"
                min="0.1"
                max="1"
                step="0.05"
                value={opacity}
                disabled={layer === 'none'}
                onChange={(e) => setOpacity(Number(e.target.value))}
              />
            </>
          )}
        </div>
      </main>
      <aside ref={panel} className="panel">
        <header>
          <h1>Landscape Intelligence Tool</h1>
          {!aoi && <p>Choose an area to see its land cover, ecoregions and satellite imagery.</p>}
        </header>
        {error && <p className="error" role="alert">{error}</p>}
        {!aoi && (
          <AreaForm
            demoAreas={demoAreas}
            drawMode={drawMode}
            onDrawMode={startDrawing}
            onGeometry={(geometry, name) => void accept(validateArea(geometry, name))}
            onFile={(file) => void accept(uploadArea(file))}
          />
        )}
        {aoi && (
          <section className="area">
            <div>
              <h2>{aoi.name}</h2>
              <p>{area(aoi.area_ha)} ha ({area(aoi.area_acres)} acres)</p>
            </div>
            <button type="button" className="link" onClick={reset}>Change area</button>
            {aoi.warnings.map((text) => <p key={text} className="warning">{text}</p>)}
          </section>
        )}
        {aoi && (
          <form
            className="options"
            onSubmit={(e) => {
              e.preventDefault()
              void analyze(aoi)
            }}
          >
            <label>
              Land cover year
              <select
                value={options.land_cover_year ?? ''}
                onChange={(e) => chooseYear(e.target.value)}
              >
                <option value="">Latest{years[0] ? ` (${years[0]})` : ''}</option>
                {years.slice(1).map((year) => <option key={year}>{year}</option>)}
              </select>
            </label>
            <label>
              Compare with
              <select
                value={options.compare_year ?? ''}
                disabled={!earlier.length}
                onChange={(e) =>
                  update({ compare_year: e.target.value ? Number(e.target.value) : null })
                }
              >
                <option value="">
                  {earlier.length ? `Earliest (${earlier.at(-1)})` : 'No earlier year'}
                </option>
                {earlier.slice(0, -1).map((year) => <option key={year}>{year}</option>)}
              </select>
            </label>
            <label className="wide">
              Maximum cloud (%)
              <input
                type="number"
                min="0"
                max="100"
                required
                value={Number.isNaN(options.max_cloud_percent) ? '' : options.max_cloud_percent}
                onChange={(e) => update({ max_cloud_percent: e.target.valueAsNumber })}
              />
            </label>
            <label>
              Imagery from
              <input
                type="date"
                required
                max={options.imagery_end}
                value={options.imagery_start}
                onChange={(e) => update({ imagery_start: e.target.value })}
              />
            </label>
            <label>
              Imagery to
              <input
                type="date"
                required
                min={options.imagery_start}
                value={options.imagery_end}
                onChange={(e) => update({ imagery_end: e.target.value })}
              />
            </label>
            <button type="submit" className="primary" disabled={busy}>
              {busy ? 'Retrieving public data…' : profile ? 'Update profile' : 'Analyze area'}
            </button>
          </form>
        )}
        {profile && (
          <ProfilePanel
            key={profile.id}
            profile={profile}
            scene={scene?.id ?? null}
            onScene={setScene}
            onShowChange={() => {
              setLayer('land_cover_change')
              mapPane.current?.scrollIntoView({ block: 'nearest' })
            }}
          />
        )}
      </aside>
    </div>
  )
}
