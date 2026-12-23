"""Download the public EirGrid, SONI and ERA5 inputs of the nodal model into Data_inputs/nodal_cache/.

Nothing downloaded here is committed. Sources and acknowledgements are in README.md.
Usage: python analysis/nodal/fetch.py [year ...]      (default 2025)
"""
import calendar
import sys
import time
import urllib.request
import zipfile
from multiprocessing import Pool
from pathlib import Path

import numpy as np

CACHE = Path(__file__).resolve().parents[2] / "Data_inputs" / "nodal_cache"
EIRGRID = "https://www.eirgrid.ie/sites/default/files/publications/"
STUDY = "TYTFS2024_studyfiles.zip"
OUTAGES = {  # last published edition of each year's programme that is still online
    2021: "2021-Transmission-Outage-Programme-%2820210215%29.xlsx",
    2022: "2022-Transmission-Outage-Programme-%2820220218%29.xlsx",
    2023: "2023-Transmission-Outage-Programme-%2820230413%29.xlsx",
    2024: "2024-Transmission-Outage-Programme-20241105.xlsx",
    2025: "2025-Transmission-Outage-Programme-20251103.xlsx",
    2026: "2026-Transmission-Outage-Programme-20261102.xlsx",
}
SYSTEM = {
    2021: "System-Data-Qtr-Hourly-2020-2021.xlsx",
    2022: "System-Data-Qtr-Hourly-2022-2023_0.xlsx",
    2023: "System-Data-Qtr-Hourly-2022-2023_0.xlsx",
    2024: "System-Data-Qtr-Hourly-2024.xlsx",
    2025: "System-Data-Qtr-Hourly-2025-v13.xlsx",
    2026: "System-Data-Qtr-Hourly-2026-V11.xlsx",
}
STATIONS = "https://raw.githubusercontent.com/oisindoherty3/ecp-dashboard/main/site/tdp.json"
ERA5 = "https://nsf-ncar-era5.s3.amazonaws.com/e5.oper.an.sfc/"
LAT, LON = slice(139, 155), slice(1396, 1420)  # 0.25 degree grid, 51.5-55.25 N, 11-5.25 W


def download(name, target):
    target = CACHE / target
    if not target.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(EIRGRID + name, target)
    return target


def _era5_month(job):
    import fsspec
    import h5py

    year, month, var = job
    days = calendar.monthrange(year, month)[1]
    url = (f"{ERA5}{year}{month:02d}/e5.oper.an.sfc.228_{var}.ll025sc."
           f"{year}{month:02d}0100_{year}{month:02d}{days}23.nc")
    for attempt in range(4):
        try:
            with fsspec.filesystem("https").open(url, block_size=2**20, cache_type="bytes") as f, h5py.File(f) as h:
                return h["VAR_" + var.split("_")[1].upper()][:, LAT, LON].astype("f4")
        except Exception:  # transient network errors
            if attempt == 3:
                raise
            time.sleep(3)


def era5(year):
    """Hourly 100 m wind speed over the island for one year (about 1.3 GB of range requests, a few minutes)."""
    target = CACHE / f"era_{year}.npz"
    if not target.exists():
        jobs = [(year, m, v) for v in ("246_100u", "247_100v") for m in range(1, 13)]
        with Pool(12) as pool:
            parts = pool.map(_era5_month, jobs, chunksize=1)
        u, v = np.concatenate(parts[:12]), np.concatenate(parts[12:])
        np.savez_compressed(target, ws=np.hypot(u, v), lat=90 - 0.25 * np.arange(LAT.start, LAT.stop),
                            lon=0.25 * np.arange(LON.start, LON.stop) - 360)
    return target


if __name__ == "__main__":
    years = [int(a) for a in sys.argv[1:]] or [2025]
    archive = download(STUDY, STUDY)
    with zipfile.ZipFile(archive) as z:
        z.extractall(CACHE)
    if not (CACHE / "stations.json").exists():  # station coordinates taken from EirGrid's TDP map
        urllib.request.urlretrieve(STATIONS, CACHE / "stations.json")
    for y in years:
        download(OUTAGES[y], f"outages_{y}.xlsx")
        download(SYSTEM[y], f"system_{y}.xlsx")
        era5(y)
        print(y, "ready")
