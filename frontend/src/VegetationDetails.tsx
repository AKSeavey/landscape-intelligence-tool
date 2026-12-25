import { useState } from 'react'
import type { Vegetation, VegetationLayer } from './api'
import { ClassTable } from './ClassTable'
import { ACRES_PER_HECTARE, area, day, percent } from './format'

interface Props {
  result: Vegetation
  acres: boolean
  onShow: (layer: VegetationLayer) => void
}

export function VegetationDetails({ result, acres, onShow }: Props) {
  const [view, setView] = useState<'ndvi' | 'ndmi'>('ndvi')
  const green = result.ndvi_classes.slice(3).reduce((sum, c) => sum + c.percent, 0)
  const name = view === 'ndvi' ? 'greenness' : 'moisture'
  const water = `${area(result.water_ha * (acres ? ACRES_PER_HECTARE : 1))} ${acres ? 'acres' : 'ha'}`
  return (
    <>
      <p>
        Seen by Sentinel-2 on <strong>{day(result.observed)}</strong>. {percent(green)} of the area in
        view had moderate or dense greenness. Likely open water covered {water}.
      </p>
      <div className="views" role="group" aria-label="Vegetation table">
        {(['ndvi', 'ndmi'] as const).map((id) => (
          <button
            key={id}
            type="button"
            className="secondary"
            aria-pressed={id === view}
            onClick={() => setView(id)}
          >
            {id === 'ndvi' ? 'Greenness' : 'Moisture'}
          </button>
        ))}
      </div>
      <ClassTable
        heading={view === 'ndvi' ? 'Greenness (NDVI)' : 'Moisture (NDMI)'}
        classes={view === 'ndvi' ? result.ndvi_classes : result.ndmi_classes}
        acres={acres}
      />
      <button type="button" className="link" onClick={() => onShow(view)}>
        Show {name} on map
      </button>
    </>
  )
}
