import { type ReactNode, useState } from 'react'
import type { AnnualLayer, BuiltType, Ecology, Imagery, Impervious, LandCover, LandCoverChange, LandCoverSeries, Outcome, Profile, Scene, Source } from './api'
import { ACRES_PER_HECTARE, area, day, percent, regionColor, signedArea } from './format'
import type { Layer } from './MapView'
import { TerrainDetails } from './TerrainDetails'
import { VegetationDetails } from './VegetationDetails'
import { TimeChart } from './TimeChart'

function Sources({ sources, method }: { sources: Source[]; method: string }) {
  return (
    <details>
      <summary>Source, method and limitations</summary>
      <p>{method}</p>
      {sources.map((s) => (
        <div key={s.id}>
          <p>
            <a href={s.landing_page} target="_blank" rel="noreferrer">{s.title}</a>. {s.publisher}.{' '}
            {s.version}.
          </p>
          <dl>
            <dt>Vintage</dt>
            <dd>{s.vintage}</dd>
            <dt>Resolution</dt>
            <dd>{s.resolution}</dd>
            <dt>License</dt>
            <dd>{s.license}</dd>
            {s.accessed_at && (
              <>
                <dt>Retrieved</dt>
                <dd>{day(s.accessed_at)}</dd>
              </>
            )}
          </dl>
          <ul>{s.limitations.map((text) => <li key={text}>{text}</li>)}</ul>
        </div>
      ))}
    </details>
  )
}

interface ModuleProps<T> {
  title: string
  outcome: Outcome<T>
  children: (result: T) => ReactNode
}

function Module<T extends { method: string; warnings?: string[] }>(props: ModuleProps<T>) {
  const { title, outcome, children } = props
  return (
    <section>
      <h2>{title}</h2>
      {outcome.result ? (
        <>
          {outcome.result.warnings?.map((text) => <p key={text} className="warning">{text}</p>)}
          {children(outcome.result)}
          <Sources sources={outcome.sources} method={outcome.result.method} />
        </>
      ) : (
        <p className="warning">{outcome.message}</p>
      )}
    </section>
  )
}

function Bar({ parts }: { parts: { key: string | number; color: string; percent: number }[] }) {
  return (
    <div className="bar" aria-hidden="true">
      {parts.map((p) => (
        <span key={p.key} style={{ background: p.color, width: `${p.percent}%` }} />
      ))}
    </div>
  )
}

function LandCoverTable({ result, acres }: { result: LandCover; acres: boolean }) {
  return (
    <>
      <Bar parts={result.classes.map((c) => ({ key: c.code, ...c }))} />
      <table>
        <thead>
          <tr>
            <th scope="col">Class</th>
            <th scope="col" className="n">{acres ? 'Acres' : 'Hectares'}</th>
            <th scope="col" className="n">Share</th>
          </tr>
        </thead>
        <tbody>
          {result.classes.map((c) => (
            <tr key={c.code}>
              <td><i className="swatch" style={{ background: c.color }} />{c.name}</td>
              <td className="n">{area(acres ? c.area_acres : c.area_ha)}</td>
              <td className="n">{percent(c.percent)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}

interface AnnualProps<T> {
  result: T
  year: number
  onYear: (year: number) => void
}

function CoverOverTime({ result, year, onYear }: AnnualProps<LandCoverSeries>) {
  const [detailed, setDetailed] = useState(false)
  return (
    <>
      <TimeChart
        years={result.years}
        items={detailed ? result.classes : result.groups}
        heading={detailed ? 'Class' : 'Broad group'}
        label={`Share of each land cover ${detailed ? 'class' : 'group'}`}
        year={year}
        onYear={onYear}
      />
      <button type="button" className="link" onClick={() => setDetailed(!detailed)}>
        Show {detailed ? 'broad groups' : 'detailed classes'}
      </button>
    </>
  )
}

interface ImperviousProps extends AnnualProps<Impervious> {
  acres: boolean
}

function ImperviousOverTime({ result, acres, year, onYear }: ImperviousProps) {
  const { years, average_percent: average, surface_ha: surface } = result
  const size = (i: number) =>
    `${area(surface[i] * (acres ? ACRES_PER_HECTARE : 1))} ${acres ? 'acres' : 'ha'}`
  return (
    <TimeChart
      years={years}
      items={result.bands.slice(1)}
      heading="Share of the mapped area"
      label="Share of mapped land in each impervious band"
      fit
      year={year}
      onYear={onYear}
      summary={(i) => (
        <p>
          In {years[i]}, pavement, roofs and other hard surfaces covered {size(i)}, or{' '}
          <strong>{percent(average[i])}</strong> of the mapped area.
          {i > 0 && ` In ${years[0]} they covered ${size(0)}, or ${percent(average[0])}.`}
        </p>
      )}
    />
  )
}

interface BuiltTypeProps extends AnnualProps<BuiltType> {
  acres: boolean
}

function BuiltTypeOverTime({ result, acres, year, onYear }: BuiltTypeProps) {
  const size = (hectares: number) =>
    `${area(hectares * (acres ? ACRES_PER_HECTARE : 1))} ${acres ? 'acres' : 'ha'}`
  const [roads, other] = result.types
  return (
    <TimeChart
      years={result.years}
      items={result.types}
      heading="Share of the mapped area"
      label="Share of the mapped area covered by roads and by other built surfaces"
      fit
      year={year}
      onYear={onYear}
      summary={(i) => (
        <p>
          In {result.years[i]}, pixels labeled road held {size(roads.area_ha[i])} of hard surface.
          Other built pixels, such as buildings and parking, held {size(other.area_ha[i])}.
          {i > 0 &&
            ` In ${result.years[0]} it was ${size(roads.area_ha[0])} and ${size(other.area_ha[0])}.`}
        </p>
      )}
    />
  )
}

interface ChangeProps {
  result: LandCoverChange
  acres: boolean
  onShowMap: () => void
}

function Change({ result, acres, onShowMap }: ChangeProps) {
  const [detailed, setDetailed] = useState(false)
  const level = detailed ? result.classes : result.groups
  const convert = (hectares: number) => (acres ? hectares * ACRES_PER_HECTARE : hectares)
  const unit = acres ? 'Acres' : 'Hectares'
  return (
    <>
      <p>
        {percent(level.changed_percent)} of the compared area changed{' '}
        {detailed ? 'land cover class' : 'between broad groups'}. On the map, changed pixels show
        their {result.end_year} class color.
      </p>
      <div className="actions">
        <button type="button" className="link" onClick={onShowMap}>Show change on map</button>
        <button type="button" className="link" onClick={() => setDetailed(!detailed)}>
          Show {detailed ? 'broad groups' : 'detailed classes'}
        </button>
      </div>
      <table>
        <thead>
          <tr>
            <th scope="col">{unit}</th>
            <th scope="col" className="n">{result.start_year}</th>
            <th scope="col" className="n">{result.end_year}</th>
            <th scope="col" className="n">Net</th>
          </tr>
        </thead>
        <tbody>
          {level.items.map((i) => (
            <tr key={i.name}>
              <td>
                {i.color && <i className="swatch" style={{ background: i.color }} />}
                {i.name.replace('/', '/\u200b')}
              </td>
              <td className="n">{area(convert(i.start_ha))}</td>
              <td className="n">{area(convert(i.end_ha))}</td>
              <td className="n">{signedArea(convert(i.net_ha))}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {level.transitions.length > 0 && (
        <table className="conversions">
          <thead>
            <tr>
              <th scope="col">Largest conversions</th>
              <th scope="col" className="n">{unit}</th>
              <th scope="col" className="n">Share</th>
            </tr>
          </thead>
          <tbody>
            {level.transitions.slice(0, 6).map((t) => (
              <tr key={`${t.from_name}-${t.to_name}`}>
                <td>{t.from_name} to {t.to_name}</td>
                <td className="n">{area(convert(t.area_ha))}</td>
                <td className="n">{percent(t.percent)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  )
}

function Regions({ result }: { result: Ecology }) {
  return (
    <>
      <Bar
        parts={result.regions.map((r, i) => ({
          key: r.code,
          color: regionColor(i),
          percent: r.percent,
        }))}
      />
      <table className="groups">
        <thead>
          <tr>
            <th scope="col">{result.groups[0].level}</th>
            <th scope="col" className="n">Share</th>
          </tr>
        </thead>
        <tbody>
          {result.groups.map((g) => (
            <tr key={g.name}>
              <td>{g.name}</td>
              <td className="n">{percent(g.percent)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="regions">
        {result.regions.map((r, i) => (
          <li key={r.code}>
            <i className="swatch" style={{ background: regionColor(i) }} />
            <div>
              <strong>{r.name}</strong>
              <span>
                {Object.entries(r.hierarchy).slice(0, -1).map(([level, name]) => (
                  <span key={level}>{level}: {name}</span>
                ))}
              </span>
            </div>
            <span className="n">{percent(r.percent)}</span>
          </li>
        ))}
      </ul>
    </>
  )
}

interface ScenesProps {
  result: Imagery
  selected: string | null
  onSelect: (scene: Scene | null) => void
}

function Scenes({ result, selected, onSelect }: ScenesProps) {
  const [all, setAll] = useState(false)
  const { scenes, truncated } = result
  const range = `${day(result.start)} to ${day(result.end)}`
  if (!scenes.length) {
    return (
      <p>
        No scenes from {range} have {result.max_cloud_percent}% cloud or less. Widen the dates or
        raise the cloud limit.
      </p>
    )
  }
  return (
    <>
      <p>
        {scenes.length}{truncated && ' or more'} scenes from {range}. Select one to see its
        footprint.
      </p>
      <ul className="scenes">
        {(all ? scenes : scenes.slice(0, 5)).map((s) => (
          <li key={s.id}>
            <button
              type="button"
              aria-pressed={selected === s.id}
              onClick={() => onSelect(selected === s.id ? null : s)}
            >
              <strong>{day(s.acquired_at)}</strong>
              <span>
                {s.cloud_cover_percent === null
                  ? 'Cloud unknown'
                  : `${s.cloud_cover_percent.toFixed(1)}% cloud`}
                , covers {s.aoi_coverage_percent.toFixed(0)}% of area
              </span>
            </button>
            {selected === s.id && (
              <div className="scene">
                {s.preview_url && (
                  <img src={s.preview_url} alt={`Satellite preview, ${day(s.acquired_at)}`} />
                )}
                <p>
                  {s.platform}, <a href={s.stac_url} target="_blank" rel="noreferrer">{s.id}</a>
                </p>
              </div>
            )}
          </li>
        ))}
      </ul>
      {scenes.length > 5 && (
        <button type="button" className="link" onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `Show all ${scenes.length}`}
        </button>
      )}
    </>
  )
}

const EXPORTS = [
  ['html', 'Report (HTML)'],
  ['json', 'Full profile (JSON)'],
  ['csv', 'Statistics (CSV)'],
  ['geojson', 'Boundaries (GeoJSON)'],
  ['tif', 'Land cover (GeoTIFF)'],
  ['change-tif', 'Land cover change (GeoTIFF)'],
  ['impervious-tif', 'Impervious surface (GeoTIFF)'],
  ['built-type-tif', 'Roads and other built surfaces (GeoTIFF)'],
  ['elevation-tif', 'Elevation (GeoTIFF)'],
  ['slope-tif', 'Slope (GeoTIFF)'],
  ['ndvi-tif', 'Greenness, NDVI (GeoTIFF)'],
  ['ndmi-tif', 'Moisture, NDMI (GeoTIFF)'],
  ['ndwi-tif', 'Water index, NDWI (GeoTIFF)'],
] as const

interface Props {
  profile: Profile
  scene: string | null
  onScene: (scene: Scene | null) => void
  onShowLayer: (layer: Layer) => void
  year: number | null
  onYear: (year: number, layer: AnnualLayer) => void
}

export function ProfilePanel(props: Props) {
  const { profile, scene, onScene, onShowLayer, year, onYear } = props
  const [acres, setAcres] = useState(false)
  const cover = profile.land_cover.result
  const change = profile.land_cover_change.result
  const series = profile.land_cover_series.result
  const mapped = profile.parameters.land_cover_year
  const available = {
    tif: cover,
    'change-tif': change,
    'impervious-tif': profile.impervious.result?.years.includes(mapped),
    'built-type-tif': profile.built_type.result?.years.includes(mapped),
    'elevation-tif': profile.terrain.result,
    'slope-tif': profile.terrain.result,
    'ndvi-tif': profile.vegetation.result,
    'ndmi-tif': profile.vegetation.result,
    'ndwi-tif': profile.vegetation.result,
  }
  return (
    <>
      <Module title={cover ? `Land cover in ${cover.year}` : 'Land cover'} outcome={profile.land_cover}>
        {(result) => (
          <>
            <LandCoverTable result={result} acres={acres} />
            <button type="button" className="link" onClick={() => setAcres(!acres)}>
              Show {acres ? 'hectares' : 'acres'}
            </button>
          </>
        )}
      </Module>
      <Module
        title={
          series
            ? `Land cover over time, ${series.years[0]} to ${series.years.at(-1)}`
            : 'Land cover over time'
        }
        outcome={profile.land_cover_series}
      >
        {(result) => (
          <CoverOverTime
            result={result}
            year={year ?? result.years.at(-1)!}
            onYear={(next) => onYear(next, 'land_cover')}
          />
        )}
      </Module>
      <Module
        title={
          change
            ? `Land cover change, ${change.start_year} to ${change.end_year}`
            : 'Land cover change'
        }
        outcome={profile.land_cover_change}
      >
        {(result) => <Change result={result} acres={acres} onShowMap={() => onShowLayer('land_cover_change')} />}
      </Module>
      <Module title="Impervious surface" outcome={profile.impervious}>
        {(result) => (
          <ImperviousOverTime
            result={result}
            acres={acres}
            year={year ?? result.years.at(-1)!}
            onYear={(next) => onYear(next, 'impervious')}
          />
        )}
      </Module>
      <Module title="Roads and other built surfaces" outcome={profile.built_type}>
        {(result) => (
          <BuiltTypeOverTime
            result={result}
            acres={acres}
            year={year ?? result.years.at(-1)!}
            onYear={(next) => onYear(next, 'built_type')}
          />
        )}
      </Module>
      <Module title="Terrain" outcome={profile.terrain}>
        {(result) => <TerrainDetails result={result} acres={acres} onShow={onShowLayer} />}
      </Module>
      <Module title="Vegetation" outcome={profile.vegetation}>
        {(result) => <VegetationDetails result={result} acres={acres} onShow={onShowLayer} />}
      </Module>
      <Module title="Biomes and ecoregions" outcome={profile.biomes}>
        {(result) => <Regions result={result} />}
      </Module>
      <Module title="EPA ecoregions" outcome={profile.ecoregions}>
        {(result) => <Regions result={result} />}
      </Module>
      <Module title="Sentinel-2 imagery (10 m)" outcome={profile.sentinel2}>
        {(result) => <Scenes result={result} selected={scene} onSelect={onScene} />}
      </Module>
      <Module title="Landsat imagery (30 m)" outcome={profile.landsat}>
        {(result) => <Scenes result={result} selected={scene} onSelect={onScene} />}
      </Module>
      <section>
        <h2>Download</h2>
        <ul className="exports">
          {EXPORTS.filter(([kind]) => !(kind in available) || available[kind as 'tif']).map(([kind, label]) => (
            <li key={kind}>
              <a
                href={`/api/profiles/${profile.id}/export/${kind}`}
                target={kind === 'html' ? '_blank' : undefined}
                rel="noreferrer"
              >
                {label}
              </a>
            </li>
          ))}
        </ul>
      </section>
      <section className="note">
        <p>{profile.disclaimer}</p>
        <p>Not assessed: {profile.not_assessed.join(', ').toLowerCase()}.</p>
      </section>
    </>
  )
}
