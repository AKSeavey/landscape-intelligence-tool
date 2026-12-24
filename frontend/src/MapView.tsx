import type { FeatureCollection, Geometry } from 'geojson'
import {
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
import { type AOI, getMapImage, type Profile } from './api'
import { regionColor } from './format'

setWorkerUrl(workerUrl)

export type DrawMode = 'polygon' | 'rectangle'
export type Layer = 'land_cover' | 'land_cover_change' | 'biomes' | 'ecoregions' | 'none'

const STYLE = 'https://tiles.openfreemap.org/styles/positron'
const SATELLITE =
  'https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}'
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
  onError: (message: string) => void
}

function addLayers(map: MapLibre) {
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
  const container = useRef<HTMLDivElement>(null)
  const draw = useRef<TerraDraw | null>(null)
  const callbacks = useRef(props)
  const [map, setMap] = useState<MapLibre | null>(null)
  const [image, setImage] = useState<string | null>(null)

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
      attributionControl: { compact: true },
    })
    instance.touchZoomRotate.disableRotation()
    instance.addControl(new NavigationControl({ showCompass: false }), 'top-right')
    instance.addControl(new ScaleControl({ unit: 'metric' }), 'bottom-right')
    instance.once('load', () => {
      addLayers(instance)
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
    })
    return () => {
      draw.current = null
      setMap(null)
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

  const rasterLayer = layer === 'land_cover' || layer === 'land_cover_change' ? layer : null
  const imagePath =
    profile && rasterLayer && profile[rasterLayer].result
      ? `${profile.id}/${rasterLayer.replaceAll('_', '-')}.png`
      : null
  useEffect(() => {
    if (!map || !imagePath) return
    let active = true
    let objectUrl: string | null = null
    getMapImage(imagePath)
      .then(({ url, corners }) => {
        if (!active) return URL.revokeObjectURL(url)
        objectUrl = url
        map.addSource('land-cover', { type: 'image', url, coordinates: corners })
        map.addLayer(
          {
            id: 'land-cover',
            type: 'raster',
            source: 'land-cover',
            paint: { 'raster-resampling': 'nearest', 'raster-fade-duration': 0 },
          },
          'regions-fill',
        )
        setImage(url)
      })
      .catch((error: Error) => active && callbacks.current.onError(error.message))
    return () => {
      active = false
      setImage(null)
      if (!objectUrl) return
      URL.revokeObjectURL(objectUrl)
      if (map.getLayer('land-cover')) map.removeLayer('land-cover')
      if (map.getSource<ImageSource>('land-cover')) map.removeSource('land-cover')
    }
  }, [map, imagePath])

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
    if (image && map.getLayer('land-cover')) {
      map.setPaintProperty('land-cover', 'raster-opacity', opacity)
    }
  }, [map, image, profile, layer, opacity])

  return <div ref={container} className="map" aria-label="Map" role="application" />
}
