import type { Geometry } from 'geojson'

export interface AOI {
  name: string
  geometry: Geometry
  bbox: [number, number, number, number]
  centroid: [number, number]
  area_ha: number
  area_acres: number
  warnings: string[]
}

export interface Source {
  id: string
  title: string
  publisher: string
  version: string
  vintage: string
  resolution: string
  landing_page: string
  license: string
  attribution: string
  limitations: string[]
  request_urls: string[]
  accessed_at: string | null
}

export interface LandCover {
  classification_system: string
  year: number
  classes: {
    code: number
    name: string
    color: string
    area_ha: number
    area_acres: number
    percent: number
  }[]
  pixel_size_m: number
  method: string
  warnings: string[]
}

export interface ChangeLevel {
  items: {
    code: number | null
    name: string
    color: string | null
    start_ha: number
    end_ha: number
    gain_ha: number
    net_ha: number
  }[]
  transitions: { from_name: string; to_name: string; area_ha: number; percent: number }[]
  changed_percent: number
}

export interface LandCoverChange {
  start_year: number
  end_year: number
  groups: ChangeLevel
  classes: ChangeLevel
  method: string
  warnings: string[]
}

export interface SeriesItem {
  name: string
  color: string
  area_ha: number[]
  percent: number[]
}

export interface LandCoverSeries {
  years: number[]
  groups: SeriesItem[]
  classes: SeriesItem[]
  method: string
  warnings: string[]
}

export interface Impervious {
  years: number[]
  average_percent: number[]
  surface_ha: number[]
  bands: SeriesItem[]
  method: string
  warnings: string[]
}

export interface BuiltType {
  years: number[]
  types: SeriesItem[]
  method: string
  warnings: string[]
}

export interface Spread {
  min: number
  median: number
  mean: number
  p90: number
  max: number
}

export interface TerrainClass {
  name: string
  color: string
  area_ha: number
  percent: number
}

export interface Terrain {
  pixel_size_m: number
  elevation_m: Spread
  relief_m: number
  elevation_bands: TerrainClass[]
  slope_percent: Spread
  slope_degrees: Spread
  slope_classes: TerrainClass[]
  aspect_classes: TerrainClass[]
  ruggedness_m: Spread
  low_slope: {
    max_percent: number
    area_ha: number
    percent: number
    min_patch_ha: number
    patch_count: number
    patch_area_ha: number
    largest: { area_ha: number; location: [number, number] }[]
  }
  method: string
  warnings: string[]
}

export interface Vegetation {
  observed: string
  scenes: { id: string }[]
  pixel_size_m: number
  clear_percent: number
  ndvi: Spread
  ndvi_classes: TerrainClass[]
  ndmi: Spread
  ndmi_classes: TerrainClass[]
  water_ha: number
  water_percent: number
  method: string
  warnings: string[]
}

export interface Ecology {
  system: string
  groups: { level: string; name: string; area_ha: number; percent: number }[]
  regions: {
    code: string
    name: string
    hierarchy: Record<string, string>
    area_ha: number
    percent: number
    geometry: Geometry
  }[]
  method: string
  warnings: string[]
}

export interface Scene {
  id: string
  platform: string
  acquired_at: string
  cloud_cover_percent: number | null
  aoi_coverage_percent: number
  preview_url: string | null
  stac_url: string
  footprint: Geometry
}

export interface Imagery {
  start: string
  end: string
  max_cloud_percent: number
  scenes: Scene[]
  truncated: boolean
  method: string
}

export interface Outcome<T> {
  status: 'ok' | 'unavailable' | 'error'
  message: string | null
  result: T | null
  sources: Source[]
}

export interface Profile {
  id: string
  generated_at: string
  aoi: AOI
  parameters: { land_cover_year: number }
  land_cover: Outcome<LandCover>
  land_cover_change: Outcome<LandCoverChange>
  land_cover_series: Outcome<LandCoverSeries>
  impervious: Outcome<Impervious>
  built_type: Outcome<BuiltType>
  terrain: Outcome<Terrain>
  vegetation: Outcome<Vegetation>
  biomes: Outcome<Ecology>
  ecoregions: Outcome<Ecology>
  sentinel2: Outcome<Imagery>
  landsat: Outcome<Imagery>
  not_assessed: string[]
  disclaimer: string
}

export interface DemoArea {
  id: string
  name: string
  description: string
  geometry: Geometry
}

export interface ProfileOptions {
  land_cover_year: number | null
  compare_year: number | null
  imagery_start: string
  imagery_end: string
  max_cloud_percent: number
  low_slope_percent: number
  vegetation_dates: 'summer' | 'imagery'
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  let response: Response
  try {
    response = await fetch(path, init)
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new Error('The LIT server is not reachable. Check that it is running.')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    throw new Error(typeof detail === 'string' ? detail : 'The request was not valid.')
  }
  return response
}

async function post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const headers = { 'Content-Type': 'application/json' }
  const init = { method: 'POST', headers, body: JSON.stringify(body), signal }
  return (await request(path, init)).json()
}

export const getDemoAreas = async (): Promise<DemoArea[]> =>
  (await request('/api/demo-areas')).json()

export const getYears = async (): Promise<number[]> =>
  (await request('/api/land-cover/years')).json()

export const validateArea = (geometry: Geometry, name: string) =>
  post<AOI>('/api/aoi', { geometry, name })

export async function uploadArea(file: File): Promise<AOI> {
  const body = new FormData()
  body.append('file', file)
  return (await request('/api/aoi/upload', { method: 'POST', body })).json()
}

export const createProfile = (aoi: AOI, options: ProfileOptions, signal: AbortSignal) =>
  post<Profile>(
    '/api/profiles',
    {
      geometry: aoi.geometry,
      name: aoi.name,
      boundary_repaired: aoi.warnings.length > 0,
      ...options,
    },
    signal,
  )

export type Corners = [[number, number], [number, number], [number, number], [number, number]]

export type AnnualLayer = 'land_cover' | 'impervious' | 'built_type'

export const isAnnual = (layer: string): layer is AnnualLayer =>
  ['land_cover', 'impervious', 'built_type'].includes(layer)

export type TerrainLayer = 'elevation' | 'slope' | 'aspect' | 'hillshade' | 'low_slope'

export const isTerrain = (layer: string): layer is TerrainLayer =>
  ['elevation', 'slope', 'aspect', 'hillshade', 'low_slope'].includes(layer)

const terrainPath = (id: string, layer: TerrainLayer) =>
  `${id}/terrain/${layer.replace('_', '-')}.png`

const VEGETATION_LAYERS = ['ndvi', 'ndmi', 'ndwi', 'true_color', 'false_color'] as const

export type VegetationLayer = (typeof VEGETATION_LAYERS)[number]

export const isVegetation = (layer: string): layer is VegetationLayer =>
  (VEGETATION_LAYERS as readonly string[]).includes(layer)

/** A repeat analysis can pick a newer day, so the run is part of the address. */
const vegetationPath = ({ id, generated_at }: Profile, layer: VegetationLayer) =>
  `${id}/vegetation/${layer.replace('_', '-')}.png?run=${encodeURIComponent(generated_at)}`

const annualPath = (id: string, layer: AnnualLayer, year: number) =>
  `${id}/${layer.replace('_', '-')}.png?year=${year}`

/** The images a layer needs: the main one, and the right side of a swipe comparison. */
export function layerImages(
  profile: Profile | null,
  layer: string,
  year: number | null,
  compare: { left: number; right: number } | null,
): [string | null, string | null] {
  if (!profile) return [null, null]
  if (isAnnual(layer) && profile[layer].result && year) {
    return [
      annualPath(profile.id, layer, compare?.left ?? year),
      compare && annualPath(profile.id, layer, compare.right),
    ]
  }
  if (layer === 'land_cover_change' && profile.land_cover_change.result) {
    return [`${profile.id}/land-cover-change.png`, null]
  }
  if (isTerrain(layer) && profile.terrain.result) return [terrainPath(profile.id, layer), null]
  if (isVegetation(layer) && profile.vegetation.result) {
    return [vegetationPath(profile, layer), null]
  }
  return [null, null]
}

export interface MapImage {
  picture: Blob
  corners: Corners
}

const images = new Map<string, Promise<MapImage>>()

export function getMapImage(path: string): Promise<MapImage> {
  let image = images.get(path)
  if (!image) {
    image = request(`/api/profiles/${path}`).then(async (response) => ({
      picture: await response.blob(),
      corners: JSON.parse(response.headers.get('X-Corners')!),
    }))
    image.catch(() => images.delete(path))
    images.set(path, image)
  }
  return image
}

export const forgetMapImages = () => images.clear()
