import type { Geometry } from 'geojson'
import type { Map as MapLibre } from 'maplibre-gl'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  type AnnualLayer,
  type AOI,
  createProfile,
  type DemoArea,
  forgetMapImages,
  getDemoAreas,
  getYears,
  isAnnual,
  isTerrain,
  isVegetation,
  layerImages,
  type Profile,
  type ProfileOptions,
  type Scene,
  type TerrainClass,
  uploadArea,
  validateArea,
} from './api'
import { AreaForm } from './AreaForm'
import { area, day, regionColor } from './format'
import { type ImageDetails, saveMapImage } from './mapImage'
import { type Compare, CropOverlay, type Rect, SaveMenu, SwipeBar, TimeControls } from './MapTools'
import { type DrawMode, type Layer, MapView } from './MapView'
import { ProfilePanel } from './ProfilePanel'

const isoDay = (daysAgo: number) =>
  new Date(Date.now() - daysAgo * 86_400_000).toISOString().slice(0, 10)

const LAYERS: [Layer, string][] = [
  ['land_cover', 'Land cover'],
  ['land_cover_change', 'Land cover change'],
  ['impervious', 'Impervious surface'],
  ['built_type', 'Roads and other built surfaces'],
  ['elevation', 'Elevation'],
  ['slope', 'Slope'],
  ['aspect', 'Slope direction (aspect)'],
  ['hillshade', 'Hillshade'],
  ['low_slope', 'Low-slope land'],
  ['ndvi', 'Greenness (NDVI)'],
  ['ndmi', 'Moisture (NDMI)'],
  ['ndwi', 'Likely open water (NDWI)'],
  ['true_color', 'Satellite, true color'],
  ['false_color', 'Satellite, false color'],
  ['biomes', 'Biomes and ecoregions'],
  ['ecoregions', 'EPA ecoregions'],
  ['none', 'No layer'],
]

const list = (classes: TerrainClass[]) =>
  classes.filter((c) => c.percent > 0).map((c) => ({ color: c.color, label: c.name }))

function legendFor(profile: Profile, layer: Layer, years: number[]): ImageDetails['legend'] {
  const cover = profile.land_cover.result
  const change = profile.land_cover_change.result
  const series = profile.land_cover_series.result
  if (layer === 'land_cover' && cover) {
    const inSeries = series && years.every((year) => series.years.includes(year))
    const classes = inSeries
      ? series.classes.filter((c) => years.some((y) => c.area_ha[series.years.indexOf(y)] > 0))
      : cover.classes
    return classes.map((c) => ({ color: c.color, label: c.name }))
  }
  if (layer === 'impervious' && profile.impervious.result) {
    const bands = profile.impervious.result.bands.slice(1)
    return bands.map((b) => ({ color: b.color, label: b.name }))
  }
  if (layer === 'built_type' && profile.built_type.result) {
    return profile.built_type.result.types.map((t) => ({ color: t.color, label: t.name }))
  }
  if (isVegetation(layer) && profile.vegetation.result) {
    const plants = profile.vegetation.result
    return {
      ndvi: list(plants.ndvi_classes),
      ndmi: list(plants.ndmi_classes),
      ndwi: [{ color: '#1f6fc0', label: 'Likely open water' }],
      true_color: [],
      false_color: [{ color: '#d23c3c', label: 'Red tones: growing plants' }],
    }[layer]
  }
  if (isTerrain(layer) && profile.terrain.result) {
    const terrain = profile.terrain.result
    const { max_percent, min_patch_ha } = terrain.low_slope
    return {
      elevation: list(terrain.elevation_bands),
      slope: list(terrain.slope_classes),
      aspect: list(terrain.aspect_classes),
      hillshade: [],
      low_slope: [
        { color: '#1a7f5a', label: `${max_percent}% or less, ${min_patch_ha} ha or larger` },
        { color: '#a8d5a2', label: `${max_percent}% or less, smaller` },
      ],
    }[layer]
  }
  if (layer === 'land_cover_change' && change) {
    return change.classes.items
      .filter((c) => c.gain_ha > 0)
      .map((c) => ({ color: c.color!, label: `Changed to ${c.name}` }))
  }
  if (layer === 'biomes' || layer === 'ecoregions') {
    const regions = profile[layer].result?.regions ?? []
    return regions.map((r, i) => ({ color: regionColor(i), label: r.name }))
  }
  return []
}

export function App() {
  const [demoAreas, setDemoAreas] = useState<DemoArea[]>([])
  const [years, setYears] = useState<number[]>([])
  const [options, setOptions] = useState<ProfileOptions>(() => ({
    land_cover_year: null,
    compare_year: null,
    imagery_start: isoDay(90),
    imagery_end: isoDay(0),
    max_cloud_percent: 20,
    low_slope_percent: 5,
    vegetation_dates: 'summer',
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
  const [map, setMap] = useState<MapLibre | null>(null)
  const [mapYear, setMapYear] = useState<number | null>(null)
  const [compare, setCompare] = useState<Compare | null>(null)
  const [position, setPosition] = useState(0.5)
  const [shown, setShown] = useState<Record<string, string | null>>({})
  const [cropping, setCropping] = useState(false)
  const [saving, setSaving] = useState(false)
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
    setMapYear(null)
    setCompare(null)
    setCropping(false)
    setBusy(false)
    setError('')
    forgetMapImages()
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
      if (controller.signal.aborted) return
      forgetMapImages()
      setMapYear(null)
      setCompare(null)
      setProfile(result)
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message)
    } finally {
      if (running.current === controller) setBusy(false)
    }
  }

  const change = profile?.land_cover_change.result
  const year = mapYear ?? profile?.parameters.land_cover_year ?? null
  const annual: AnnualLayer | null =
    isAnnual(layer) ? layer : null
  const series = annual === 'land_cover' ? 'land_cover_series' : annual
  const timeline = (series && profile?.[series].result?.years) || []
  const timed = annual !== null && year !== null && timeline.length > 1
  const swipe = timed ? compare : null

  const showYear = useCallback((next: number, on: AnnualLayer) => {
    setMapYear(next)
    setCompare(null)
    setLayer(on)
  }, [])
  const onShown = useCallback(
    (id: string, path: string | null) => setShown((current) => ({ ...current, [id]: path })),
    [],
  )
  const [image, rightImage] = layerImages(profile, layer, year, swipe)
  const imagesShown =
    (shown['land-cover'] ?? null) === image && (shown['land-cover-right'] ?? null) === rightImage
  const cancelCrop = useCallback(() => setCropping(false), [])

  async function saveImage(rect: Rect | null) {
    if (!map) return
    setCropping(false)
    setSaving(true)
    setError('')
    const module = isTerrain(layer) ? 'terrain' : isVegetation(layer) ? 'vegetation' : layer
    const outcome = profile && module !== 'none' ? profile[module] : null
    const visible = outcome?.result ? layer : null
    const divider = position * map.getCanvas().clientWidth
    const right = rect ? rect.x + rect.width : Infinity
    const shownYears = !swipe
      ? [year!]
      : right <= divider
        ? [swipe.left]
        : rect && rect.x >= divider
          ? [swipe.right]
          : [swipe.left, swipe.right]
    const dates =
      shownYears.length > 1
        ? `, ${shownYears[0]} (left) and ${shownYears[1]} (right)`
        : `, ${shownYears[0]}`
    const observed = profile?.vegetation.result?.observed
    const when = isVegetation(layer) && observed ? `, ${day(observed)}` : {
      land_cover: dates,
      impervious: dates,
      built_type: dates,
      land_cover_change: change ? `, ${change.start_year} to ${change.end_year}` : '',
    }[layer as string] ?? ''
    const label = LAYERS.find(([id]) => id === layer)![1]
    const sources = visible ? outcome!.sources.map((s) => s.attribution) : []
    const base = 'OpenFreeMap, OpenMapTiles, data from OpenStreetMap'
    try {
      await saveMapImage(map, rect, {
        title: aoi?.name ?? 'Landscape Intelligence Tool',
        lines: [
          ...(visible ? [`${label}${when}. Overlay opacity ${Math.round(opacity * 100)}%.`] : []),
          ...(satellite ? ['Background: aerial photo.'] : []),
        ],
        legend: visible
          ? legendFor(profile!, visible, shownYears)
          : [],
        credits: `Sources: ${[...new Set(sources), satellite ? 'Imagery: USGS The National Map' : base].join('; ')}. Made with the Landscape Intelligence Tool on ${isoDay(0)}. Not a professional environmental assessment.`,
        compare: swipe,
        position,
      })
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setSaving(false)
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
        <div className="map-area">
          <MapView
            aoi={aoi}
            profile={profile}
            drawMode={drawMode}
            onDrawn={onDrawn}
            layer={layer}
            opacity={opacity}
            satellite={satellite}
            footprint={scene?.footprint ?? null}
            year={year}
            compare={swipe}
            position={position}
            onShown={onShown}
            onReady={setMap}
            onError={setError}
          />
          {swipe && <SwipeBar compare={swipe} position={position} onPosition={setPosition} />}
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
              <select
                aria-label="Map layer"
                value={layer}
                onChange={(e) => setLayer(e.target.value as Layer)}
              >
                {LAYERS.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
              </select>
            )}
            {map && (
              <SaveMenu
                saving={saving}
                ready={imagesShown}
                onView={() => void saveImage(null)}
                onRectangle={() => setCropping(true)}
              />
            )}
          </div>
          {cropping && <CropOverlay onCrop={(r) => void saveImage(r)} onCancel={cancelCrop} />}
        </div>
        {profile && layer !== 'none' && (
          <div className="overlay-bar">
            {timed && (
              <TimeControls
                years={timeline}
                year={year}
                shown={imagesShown}
                compare={swipe}
                onYear={(next) => showYear(next, annual!)}
                onCompare={setCompare}
              />
            )}
            <label className="opacity">
              Opacity
              <input
                type="range"
                min="0"
                max="100"
                value={Math.round(opacity * 100)}
                onChange={(e) => setOpacity(Number(e.target.value) / 100)}
              />
              <output>{Math.round(opacity * 100)}%</output>
            </label>
          </div>
        )}
      </main>
      <aside ref={panel} className="panel">
        <header>
          <h1>Landscape Intelligence Tool</h1>
          {!aoi && <p>Choose an area to see its land cover, terrain, vegetation, ecoregions and satellite imagery.</p>}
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
            <label>
              Low slope up to (%)
              <input
                type="number"
                min="0.01"
                max="100"
                step="any"
                required
                value={Number.isNaN(options.low_slope_percent) ? '' : options.low_slope_percent}
                onChange={(e) => update({ low_slope_percent: e.target.valueAsNumber })}
              />
            </label>
            <label>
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
            <label className="wide">
              Vegetation dates
              <select
                value={options.vegetation_dates}
                onChange={(e) =>
                  update({ vegetation_dates: e.target.value as ProfileOptions['vegetation_dates'] })
                }
              >
                <option value="summer">Latest summer</option>
                <option value="imagery">Same as the imagery dates below</option>
              </select>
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
            year={year}
            onYear={showYear}
            onShowLayer={(next) => {
              setLayer(next)
              mapPane.current?.scrollIntoView({ block: 'nearest' })
            }}
          />
        )}
      </aside>
    </div>
  )
}
