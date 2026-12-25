"""Command line entry point: `lit --demo middle-rio-grande --out output`."""

import argparse
import json
import sys
from pathlib import Path

from lit_core import export
from lit_core.analysis.vegetation import INDICES
from lit_core.contracts import ProfileRequest
from lit_core.demo import DEMO_AREAS
from lit_core.errors import LITError
from lit_core.geometry import parse_upload
from lit_core.profile import LandscapeEngine


def main() -> int:
    parser = argparse.ArgumentParser(prog="lit", description="Create a landscape profile.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", choices=sorted(DEMO_AREAS))
    source.add_argument("--aoi", type=Path, help="GeoJSON or KML file")
    parser.add_argument("--year", type=int, help="land cover year, default latest")
    parser.add_argument("--compare-year", type=int, help="earlier year, default first")
    parser.add_argument("--low-slope", type=float, default=5, help="low slope limit in percent")
    parser.add_argument("--vegetation-dates", choices=("summer", "imagery"), default="summer")
    parser.add_argument("--out", type=Path, default=Path("output"))
    args = parser.parse_args()
    try:
        if args.demo:
            area = DEMO_AREAS[args.demo]
            geometry, name = area["geometry"], area["name"]
        else:
            geometry, name = parse_upload(args.aoi.name, args.aoi.read_bytes()), args.aoi.stem
        engine = LandscapeEngine()
        profile = engine.characterize(
            ProfileRequest(
                geometry=geometry,
                name=name,
                land_cover_year=args.year,
                compare_year=args.compare_year,
                low_slope_percent=args.low_slope,
                vegetation_dates=args.vegetation_dates,
            )
        )
        args.out.mkdir(parents=True, exist_ok=True)
        for suffix, render in {
            "json": export.to_json,
            "csv": export.to_csv,
            "geojson": export.to_geojson,
            "html": export.to_html,
        }.items():
            (args.out / f"profile.{suffix}").write_text(render(profile), encoding="utf-8")
        rasters = ("land_cover", "land_cover_change", "impervious", "built_type")
        for name in (*rasters, "elevation", "slope", *INDICES):
            (args.out / f"{name}.tif").unlink(missing_ok=True)
        if profile.land_cover.result:
            raster = engine.land_cover_raster(profile.aoi, profile.parameters.land_cover_year)
            (args.out / "land_cover.tif").write_bytes(export.to_geotiff(raster, profile.aoi))
            if profile.land_cover_change.result:
                before = engine.land_cover_raster(profile.aoi, profile.parameters.compare_year)
                change = export.to_change_geotiff(before, raster, profile.aoi)
                (args.out / "land_cover_change.tif").write_bytes(change)
        year = profile.parameters.land_cover_year
        if (hard := profile.impervious.result) and year in hard.years:
            raster = engine.impervious_raster(profile.aoi, year)
            (args.out / "impervious.tif").write_bytes(export.to_geotiff(raster, profile.aoi))
        if (built := profile.built_type.result) and year in built.years:
            raster = engine.built_type_raster(profile.aoi, year)
            (args.out / "built_type.tif").write_bytes(export.to_geotiff(raster, profile.aoi))
        if profile.terrain.result:
            dem = engine.elevation.fetch(profile.aoi)
            for surface in ("elevation", "slope"):
                content = export.to_terrain_geotiff(dem, profile.aoi, surface)
                (args.out / f"{surface}.tif").write_bytes(content)
        if plants := profile.vegetation.result:
            for index in INDICES:
                image = engine.vegetation_image(profile.aoi, plants.scenes, index)
                content = export.to_vegetation_geotiff(image, profile.aoi, index)
                (args.out / f"{index}.tif").write_bytes(content)
    except (LITError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    summary = {key: outcome.status for key, _, outcome in export.outcomes(profile)}
    print(json.dumps({"id": profile.id, "output": str(args.out), "modules": summary}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
