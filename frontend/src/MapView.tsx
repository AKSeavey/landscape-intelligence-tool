import type { FeatureCollection, Geometry } from 'geojson'
import {
  type CustomLayerInterface,
  type GeoJSONSource,
  type ImageSource,
  Map as MapLibre,
  NavigationControl,
  ScaleControl,
  setWorkerUrl,
} from 'maplibre-gl'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'
import { useEffect, useRef, useState } from 'react'
import { TerraDraw, TerraDrawPolygonMode, TerraDrawRectangleMode } from 'terra-draw'
import { TerraDrawMapLibreGLAdapter } from 'terra-draw-maplibre-gl-adapter'
import { annualPath, type AOI, getMapImage, isAnnual, isTerrain, type Profile, type TerrainLayer, terrainPath } from './api'
import { regionColor } from './format'
import type { Compare } from './MapTools'

setWorkerUrl(workerUrl)

export type DrawMode = 'polygon' | 'rectangle'
export type Layer =
  | 'land_cover'
  | 'land_cover_change'
  | 'impervious'
  | 'built_type'
  | TerrainLayer
  | 'biomes'
  | 'ecoregions'
  | 'none'

const STYLE = 'https://tiles.openfreemap.org/styles/positron'
const SATELLITE =
  'https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}'
const SETTLE_MS = 80
const EMPTY: FeatureCollection = { type: 'FeatureCollection', features: [] }

const collection = (geometry?: Geometry | null): FeatureCollection =>
  geometry
    ? { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry }] }
    : EMPTY

interface Props {
  aoi: AOI | null
  profile: Profile | null
  drawMode: DrawMode | null
  onDrawn: (geometry: Geometry) => void
  layer: Layer
  opacity: number
  satellite: boolean
  footprint: Geometry | null
  year: number | null
  compare: Compare | null
  position: number
  onShown: (layer: string, path: string) => void
  onReady: (map: MapLibre | null) => void
  onError: (message: string) => void
}

/** Limits the layers after it to one side of the swipe divider, or to the whole map. */
function clipLayer(id: string, bounds: () => [number, number] | null): CustomLayerInterface {
  return {
    id,
    type: 'custom',
    render(gl) {
      const range = bounds()
      if (!range) return gl.disable(gl.SCISSOR_TEST)
      const { width, height } = gl.canvas
      const left = Math.round(range[0] * width)
      gl.enable(gl.SCISSOR_TEST)
      gl.scissor(left, 0, Math.round(range[1] * width) - left, height)
    },
  }
}

/** Shows one image, replacing the last one only after the next has loaded. */
function useImageLayer(
  map: MapLibre | null,
  id: string,
  before: string,
  path: string | null,
  callbacks: { current: Props },
) {
  const [loads, setLoads] = useState(0)
  useEffect(() => {
    if (!map) return
    if (!path) {
      if (map.getLayer(id)) map.removeLayer(id)
      if (map.getSource(id)) map.removeSource(id)
      return
    }
    let active = true
    const show = () => getMapImage(path).then(
      ({ url, corners }) => {
        if (!active) return
        const source = map.getSource<ImageSource>(id)
        if (source) source.updateImage({ url, coordinates: corners })
        else {
          map.addSource(id, { type: 'image', url, coordinates: corners })
          map.addLayer(
            {
              id,
              type: 'raster',
              source: id,
              paint: { 'raster-resampling': 'nearest', 'raster-fade-duration': 0 },
            },
            before,
          )
        }
        setLoads((n) => n + 1)
        callbacks.current.onShown(id, path)
      },
      (error: Error) => active && callbacks.current.onError(error.message),
    )
    // Skip years that a fast slider drag only passes over.
    const timer = setTimeout(show, map.getSource(id) ? SETTLE_MS : 0)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [map, id, before, path, callbacks])
  return loads
}

function addLayers(map: MapLibre, props: { current: Props }) {
  map.addSource('satellite', {
    type: 'raster',
    tiles: [SATELLITE],
    tileSize: 256,
    maxzoom: 16,
    attribution: 'Imagery: USGS The National Map',
  })
  for (const id of ['regions', 'footprint', 'aoi']) {
    map.addSource(id, { type: 'geojson', data: EMPTY })
  }
  map.addLayer({
    id: 'satellite',
    type: 'raster',
    source: 'satellite',
    layout: { visibility: 'none' },
  })
  const split = (left: boolean) => () => {
    const { compare, position } = props.current
    if (!compare) return null
    return (left ? [0, position] : [position, 1]) as [number, number]
  }
  map.addLayer(clipLayer('clip-left', split(true)))
  map.addLayer(clipLayer('clip-right', split(false)))
  map.addLayer(clipLayer('clip-end', () => null))
  map.addLayer({
    id: 'regions-fill',
    type: 'fill',
    source: 'regions',
    paint: { 'fill-color': ['get', 'color'] },
  })
  map.addLayer({
    id: 'regions-line',
    type: 'line',
    source: 'regions',
    paint: { 'line-color': '#ffffff', 'line-width': 1.5 },
  })
  map.addLayer({
    id: 'footprint',
    type: 'line',
    source: 'footprint',
    paint: { 'line-color': '#1a5a86', 'line-width': 2, 'line-dasharray': [3, 2] },
  })
  map.addLayer({
    id: 'aoi-halo',
    type: 'line',
    source: 'aoi',
    paint: { 'line-color': '#ffffff', 'line-width': 5 },
  })
  map.addLayer({
    id: 'aoi-line',
    type: 'line',
    source: 'aoi',
    paint: { 'line-color': '#17211b', 'line-width': 2 },
  })
}

export function MapView(props: Props) {
  const { aoi, profile, drawMode, layer, opacity, satellite, footprint } = props
  const { year, compare, position } = props
  const container = useRef<HTMLDivElement>(null)
  const draw = useRef<TerraDraw | null>(null)
  const callbacks = useRef(props)
  const [map, setMap] = useState<MapLibre | null>(null)

  useEffect(() => {
    callbacks.current = props
  })

  useEffect(() => {
    const instance = new MapLibre({
      container: container.current!,
      style: STYLE,
      center: [-106.63, 35.17],
      zoom: 9,
      dragRotate: false,
      pitchWithRotate: false,
      maxPitch: 0,
      attributionControl: { compact: true },
    })
    instance.touchZoomRotate.disableRotation()
    instance.keyboard.disableRotation()
    instance.addControl(new NavigationControl({ showCompass: false }), 'top-right')
    instance.addControl(new ScaleControl({ unit: 'metric' }), 'bottom-right')
    instance.once('load', () => {
      addLayers(instance, callbacks)
      const styles = {
        fillColor: '#1a5a86',
        fillOpacity: 0.15,
        outlineColor: '#1a5a86',
        outlineWidth: 2,
      } as const
      const terra = new TerraDraw({
        adapter: new TerraDrawMapLibreGLAdapter({ map: instance }),
        modes: [
          new TerraDrawPolygonMode({ styles, pointerDistance: 30 }),
          new TerraDrawRectangleMode({ styles, drawInteraction: 'click-move-or-drag' }),
        ],
      })
      terra.start()
      terra.on('finish', (id) => {
        const geometry = terra.getSnapshotFeature(id)?.geometry
        // Terra Draw is still inside its own handler here, so clear on the next tick.
        setTimeout(() => terra.clear())
        if (geometry) callbacks.current.onDrawn(geometry as Geometry)
      })
      draw.current = terra
      setMap(instance)
      callbacks.current.onReady(instance)
    })
    return () => {
      draw.current = null
      setMap(null)
      callbacks.current.onReady(null)
      instance.remove()
    }
  }, [])

  useEffect(() => {
    if (!map || !draw.current) return
    draw.current.clear()
    draw.current.setMode(drawMode ?? 'static')
  }, [map, drawMode])

  useEffect(() => {
    if (!map) return
    map.getSource<GeoJSONSource>('aoi')?.setData(collection(aoi?.geometry))
    if (aoi) {
      map.fitBounds(aoi.bbox, {
        padding: { top: 75, bottom: 45, left: 40, right: 40 },
        duration: 600,
      })
    }
  }, [map, aoi])

  useEffect(() => {
    map?.getSource<GeoJSONSource>('footprint')?.setData(collection(footprint))
  }, [map, footprint])

  useEffect(() => {
    map?.setLayoutProperty('satellite', 'visibility', satellite ? 'visible' : 'none')
  }, [map, satellite])

  let path: string | null = null
  let rightPath: string | null = null
  if (profile && isAnnual(layer) && profile[layer].result && year) {
    path = annualPath(profile.id, layer, compare?.left ?? year)
    if (compare) rightPath = annualPath(profile.id, layer, compare.right)
  } else if (profile && layer === 'land_cover_change' && profile.land_cover_change.result) {
    path = `${profile.id}/land-cover-change.png`
  } else if (profile && isTerrain(layer) && profile.terrain.result) {
    path = terrainPath(profile.id, layer)
  }
  const loads = useImageLayer(map, 'land-cover', 'clip-right', path, callbacks)
  const rightLoads = useImageLayer(map, 'land-cover-right', 'clip-end', rightPath, callbacks)

  useEffect(() => {
    map?.triggerRepaint()
  }, [map, compare, position])

  useEffect(() => {
    if (!map) return
    const result = layer === 'biomes' || layer === 'ecoregions' ? profile?.[layer].result : null
    map.getSource<GeoJSONSource>('regions')?.setData({
      type: 'FeatureCollection',
      features: (result?.regions ?? []).map((region, index) => ({
        type: 'Feature',
        properties: { color: regionColor(index) },
        geometry: region.geometry,
      })),
    })
    map.setPaintProperty('regions-fill', 'fill-opacity', opacity)
    map.setPaintProperty('regions-line', 'line-opacity', opacity)
    for (const id of ['land-cover', 'land-cover-right']) {
      if (map.getLayer(id)) map.setPaintProperty(id, 'raster-opacity', opacity)
    }
  }, [map, loads, rightLoads, profile, layer, opacity])

  return <div ref={container} className="map" aria-label="Map" role="application" />
}
