"""Verified dataset metadata. Providers attach these records to every result."""

from lit_core.contracts import SourceRef

ANNUAL_NLCD = SourceRef(
    id="annual-nlcd",
    title="Annual National Land Cover Database: Land Cover",
    publisher="U.S. Geological Survey / MRLC Consortium",
    version="Collection 1 (the service does not report a minor version)",
    vintage="Annual, 1985 onward",
    resolution="30 m",
    landing_page="https://www.mrlc.gov/data/project/annual-nlcd",
    license="U.S. public domain",
    attribution="U.S. Geological Survey, Annual NLCD Collection 1",
    limitations=[
        "Covers the conterminous United States only in this version of LIT.",
        "Each 30 m pixel holds one dominant class. Narrow features such as ditches, "
        "hedgerows and strips of riparian woodland can be missed.",
        "Classes are modeled from Landsat and contain classification error. "
        "Verify in the field before making site decisions.",
    ],
)

IMPERVIOUS = SourceRef(
    **ANNUAL_NLCD.model_dump(exclude={"id", "title", "limitations"}),
    id="annual-nlcd-impervious",
    title="Annual National Land Cover Database: Fractional Impervious Surface",
    limitations=[
        "Covers the conterminous United States only in this version of LIT.",
        "Values are modeled from Landsat and contain error. Verify against imagery or a site "
        "survey before using them for drainage or permit calculations.",
        "Only pixels mapped as developed have a value above zero. A lone building or narrow "
        "road in open land can be missed.",
        "This is total impervious surface. It does not show whether runoff reaches a storm drain "
        "or soaks into nearby soil.",
        "Maps represent about July 1. Later construction appears in the next year's map.",
    ],
)

BUILT_TYPE = SourceRef(
    **ANNUAL_NLCD.model_dump(exclude={"id", "title", "limitations"}),
    id="annual-nlcd-impervious-descriptor",
    title="Annual National Land Cover Database: Impervious Descriptor",
    limitations=[
        "Covers the conterminous United States only in this version of LIT.",
        "Each 30 m pixel is labeled either road or other built surface. A road pixel can also "
        "hold sidewalks, driveways or roofs, so the split is approximate.",
        "Labels come from a model, not a road inventory. Narrow or unpaved roads can be missed.",
        "Maps represent about July 1. Later construction appears in the next year's map.",
    ],
)

CHANGE_LIMITATIONS = [
    "Accuracy at detecting annual change is low. Water gain and loss, forest loss and shrubland "
    "gain scored best. Most other change types scored below 40%, even when a two-year timing "
    "difference was allowed. See https://doi.org/10.1016/j.rse.2026.115753.",
    "Classification error in either year appears as change.",
    "Maps represent about July 1. Change later in the year appears in the next year's map.",
]

ELEVATION = SourceRef(
    id="usgs-3dep-seamless",
    title="3D Elevation Program (3DEP) Seamless Elevation",
    publisher="U.S. Geological Survey",
    version="Current edition",
    vintage="Varies by tile",
    resolution="1/3 arc-second (about 10 m)",
    landing_page="https://www.usgs.gov/3d-elevation-program/about-3dep-products-services",
    license="U.S. public domain",
    attribution="U.S. Geological Survey, 3D Elevation Program",
    limitations=[
        "Covers the United States. Parts of Alaska and some islands have no data at this "
        "resolution.",
        "Water surfaces are flat in this data, so rivers and lakes count as level and low slope.",
        "This is bare ground. Buildings, trees and other vegetation are removed.",
        "Curbs, small walls, swales and ditches are too small to appear. Use a site survey for "
        "grading, drainage or accessibility design.",
        "Surveys were made on different dates, so recent grading or erosion may be missing.",
        "Slope depends on pixel size. Do not compare it with slope from a finer survey.",
    ],
)

RESOLVE = SourceRef(
    id="resolve-ecoregions-2017",
    title="RESOLVE Terrestrial Ecoregions 2017",
    publisher="RESOLVE (service hosted by UNEP-WCMC)",
    version="2017",
    vintage="2017",
    resolution="Global-scale polygons",
    landing_page="https://ecoregions.appspot.com/",
    license="CC BY 4.0",
    attribution="Dinerstein et al. (2017), BioScience 67(6), 534-545, "
    "https://doi.org/10.1093/biosci/bix014",
    limitations=[
        "Drawn for global analysis. A boundary can be off by kilometers at site scale.",
        "Describes potential ecological context, not the vegetation or species present today.",
    ],
)

EPA_ECOREGIONS = SourceRef(
    id="epa-ecoregions-l4",
    title="Level III and IV Ecoregions of the United States",
    publisher="U.S. Environmental Protection Agency",
    version="December 2011 service layer",
    vintage="2011",
    resolution="Compiled at 1:250,000",
    landing_page="https://www.epa.gov/eco-research/ecoregions",
    license="U.S. public domain",
    attribution="U.S. EPA Office of Research and Development",
    limitations=[
        "Compiled at 1:250,000. Boundaries represent gradual transitions, not sharp edges.",
        "Describes ecological context, not the vegetation or species present today.",
    ],
)

SENTINEL2 = SourceRef(
    id="sentinel-2-l2a",
    title="Sentinel-2 Level-2A surface reflectance",
    publisher="European Union / ESA Copernicus (catalog: Element 84 Earth Search)",
    version="STAC collection sentinel-2-l2a",
    vintage="See scene dates",
    resolution="10-60 m by band",
    landing_page="https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a",
    license="Copernicus Sentinel data terms (free, full and open)",
    attribution="Contains modified Copernicus Sentinel data",
    limitations=[
        "Cloud cover is reported for the whole scene, not for the area of interest.",
    ],
)

SENTINEL2_PIXELS = SourceRef(
    id="sentinel-2-c1-l2a",
    title="Sentinel-2 Collection 1 Level-2A surface reflectance",
    publisher="European Union / ESA Copernicus (files: Element 84, AWS Open Data)",
    version="Collection 1",
    vintage="See scene date",
    resolution="10 m (shortwave infrared and cloud mask: 20 m)",
    landing_page="https://registry.opendata.aws/sentinel-2-l2a-cogs/",
    license="Copernicus Sentinel data terms (free, full and open)",
    attribution="Contains modified Copernicus Sentinel data",
    limitations=[
        "Results describe one day. Rain, irrigation, mowing and season all change them.",
        "The cloud mask misses some thin cloud and shadow, and can hide bright roofs or sand.",
        "Muddy, shallow or narrow water can be missed.",
        "Greenness does not identify species or show whether plants are native.",
        "In dry country, bare soil between plants lowers greenness even when the plants are "
        "healthy.",
    ],
)

LANDSAT = SourceRef(
    id="landsat-c2-l2",
    title="Landsat Collection 2 Level-2",
    publisher="U.S. Geological Survey (catalog: Microsoft Planetary Computer)",
    version="STAC collection landsat-c2-l2",
    vintage="See scene dates",
    resolution="30 m",
    landing_page="https://planetarycomputer.microsoft.com/dataset/landsat-c2-l2",
    license="U.S. public domain",
    attribution="Landsat imagery courtesy of the U.S. Geological Survey",
    limitations=[
        "Cloud cover is reported for the whole scene, not for the area of interest.",
    ],
)

CATALOG = [
    ANNUAL_NLCD,
    IMPERVIOUS,
    BUILT_TYPE,
    ELEVATION,
    RESOLVE,
    EPA_ECOREGIONS,
    SENTINEL2,
    SENTINEL2_PIXELS,
    LANDSAT,
]
