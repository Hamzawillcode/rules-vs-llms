"""Download NYC 311 Service Requests created in calendar year 2023 (Socrata erm2-nwe9).

Usage:
    python -m scripts.download_nyc311                 # full year (~3.2M rows, ~15 min)
    python -m scripts.download_nyc311 --days 7        # explicit dev sample (marked PARTIAL)
    python -m scripts.download_nyc311 --verify-only   # re-check what is on disk

Design:
  * Partition by day. One ordered query over a whole year is slow and fragile;
    a day is ~9k rows / ~3 MB and fits in one page, so a failure costs one day.
  * Verify every day against the server's own count (a single grouped
    `count(*) ... $group=day` query). A mismatch is retried, then reported and
    the run exits non-zero — the dataset is never silently truncated.
  * Resumable: verified days are saved as parquet parts and skipped next run.
  * All columns kept as raw strings. Type coercion happens in profiling, so
    malformed values (a real quality problem) are not destroyed at download.
"""
from __future__ import annotations

import argparse
import io
import json
import logging
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

from shared.config import NYC311_MANIFEST, NYC311_PARQUET, NYC311_RAW_DIR, get_socrata_app_token

log = logging.getLogger("download_nyc311")

BASE_URL = "https://data.cityofnewyork.us/resource/erm2-nwe9"
COLUMNS = [
    "unique_key", "created_date", "closed_date", "agency", "complaint_type", "descriptor",
    "incident_zip", "borough", "latitude", "longitude", "status", "resolution_description",
]
DEFAULT_START = date(2023, 1, 1)
DEFAULT_END = date(2024, 1, 1)  # exclusive
PAGE_SIZE = 50_000
RETRYABLE_HTTP = {429, 500, 502, 503, 504}


class DownloadError(RuntimeError):
    pass


# ------------------------------------------------------------------ HTTP
def make_session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = "rules-vs-llms-nyc311-downloader/1.0"
    token = get_socrata_app_token()
    if token:
        s.headers["X-App-Token"] = token
    return s


def get_with_retry(session: requests.Session, url: str, params: dict, *, max_retries: int = 6,
                   timeout: float = 180.0, sleep=time.sleep) -> requests.Response:
    """GET with exponential backoff on network errors and 429/5xx. 4xx otherwise fails fast."""
    for attempt in range(1, max_retries + 1):
        try:
            resp = session.get(url, params=params, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            err: str = f"{type(exc).__name__}: {exc}"
        else:
            if resp.status_code == 200:
                return resp
            if resp.status_code not in RETRYABLE_HTTP:
                raise DownloadError(f"HTTP {resp.status_code} (not retryable): {resp.text[:300]}")
            err = f"HTTP {resp.status_code}"
        if attempt == max_retries:
            raise DownloadError(f"giving up after {attempt} attempts: {err}")
        delay = min(60.0, 2.0 * 2 ** (attempt - 1)) + random.uniform(0, 1)
        log.warning("attempt %d failed (%s); retrying in %.1fs", attempt, err, delay)
        sleep(delay)
    raise AssertionError("unreachable")


def day_where(day: date) -> str:
    nxt = day + timedelta(days=1)
    return f"created_date >= '{day.isoformat()}T00:00:00' AND created_date < '{nxt.isoformat()}T00:00:00'"


def fetch_expected_daily_counts(session: requests.Session, start: date, end: date) -> dict[date, int]:
    """Server-side truth: number of records per created day, from one grouped query."""
    params = {
        "$select": "date_trunc_ymd(created_date) AS day, count(*) AS n",
        "$where": f"created_date >= '{start.isoformat()}T00:00:00' AND created_date < '{end.isoformat()}T00:00:00'",
        "$group": "day",
        "$order": "day",
        "$limit": 1000,
    }
    rows = get_with_retry(session, f"{BASE_URL}.json", params).json()
    counts = {datetime.fromisoformat(r["day"][:10]).date(): int(r["n"]) for r in rows}
    return counts


def parse_csv(content: bytes) -> pd.DataFrame:
    """Parse a Socrata CSV page. Decode explicitly as UTF-8 (the server does not
    always declare a charset, and requests would then guess ISO-8859-1)."""
    if not content.strip():
        return pd.DataFrame(columns=COLUMNS, dtype="string")
    df = pd.read_csv(io.StringIO(content.decode("utf-8")), dtype=str, keep_default_na=False, na_values=[""])
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise DownloadError(f"response missing expected columns: {missing}")
    return df[COLUMNS].astype("string")


def download_day(session: requests.Session, day: date, page_size: int = PAGE_SIZE) -> pd.DataFrame:
    """All rows created on `day`, paginated with a stable $order so pages never overlap."""
    pages: list[pd.DataFrame] = []
    offset = 0
    while True:
        params = {
            "$select": ",".join(COLUMNS),
            "$where": day_where(day),
            "$order": "unique_key",
            "$limit": page_size,
            "$offset": offset,
        }
        page = parse_csv(get_with_retry(session, f"{BASE_URL}.csv", params).content)
        pages.append(page)
        if len(page) < page_size:
            break
        offset += page_size
    return pd.concat(pages, ignore_index=True) if len(pages) > 1 else pages[0]


# ------------------------------------------------------------------ verification
def check_day(df: pd.DataFrame, day: date, expected: int) -> list[str]:
    """Return a list of problems (empty == verified)."""
    problems = []
    dups = int(df["unique_key"].duplicated().sum())
    if dups:
        problems.append(f"{dups} duplicate unique_key values")
    if len(df) != expected:
        problems.append(f"row count {len(df)} != server count {expected}")
    if len(df):
        created_days = df["created_date"].str.slice(0, 10).unique()
        stray = [d for d in created_days if d != day.isoformat()]
        if stray:
            problems.append(f"rows outside the day: {stray[:3]}")
    return problems


def part_path(raw_dir: Path, day: date) -> Path:
    return raw_dir / f"{day.isoformat()}.parquet"


def fetch_and_save_day(day: date, expected: int, raw_dir: Path, page_size: int, max_day_attempts: int = 3) -> dict:
    session = make_session()
    problems: list[str] = []
    for attempt in range(1, max_day_attempts + 1):
        df = download_day(session, day, page_size)
        df = df.drop_duplicates(subset="unique_key")  # defensive; check_day reports if any were present
        problems = check_day(df, day, expected)
        if not problems:
            df.to_parquet(part_path(raw_dir, day), index=False)
            return {"day": day.isoformat(), "rows": len(df), "ok": True, "attempts": attempt}
        log.warning("%s attempt %d: %s", day, attempt, "; ".join(problems))
    return {"day": day.isoformat(), "rows": len(df), "ok": False, "problems": problems, "attempts": max_day_attempts}


# ------------------------------------------------------------------ orchestration
def consolidate(raw_dir: Path, days: list[date], out_path: Path) -> pd.DataFrame:
    frames = [pd.read_parquet(part_path(raw_dir, d)) for d in days if part_path(raw_dir, d).exists()]
    df = pd.concat(frames, ignore_index=True)
    before = len(df)
    df = df.drop_duplicates(subset="unique_key")
    if len(df) != before:
        log.warning("dropped %d duplicate unique_keys across days", before - len(df))
    df.to_parquet(out_path, index=False, compression="zstd")
    return df


def summarise(df: pd.DataFrame) -> dict:
    created = pd.to_datetime(df["created_date"], errors="coerce")
    return {
        "rows": int(len(df)),
        "unique_keys": int(df["unique_key"].nunique()),
        "created_min": str(created.min()),
        "created_max": str(created.max()),
        "unparseable_created_date": int(created.isna().sum()),
        "columns": list(df.columns),
    }


def run(start: date, end: date, workers: int, page_size: int, max_days: int | None, force: bool) -> int:
    NYC311_RAW_DIR.mkdir(parents=True, exist_ok=True)
    session = make_session()

    log.info("fetching server-side daily counts %s .. %s", start, end)
    expected = fetch_expected_daily_counts(session, start, end)
    all_days = [start + timedelta(days=i) for i in range((end - start).days)]
    no_data = [d for d in all_days if d not in expected]
    if no_data:
        log.warning("%d days have zero records on the server: %s", len(no_data), no_data[:5])
    days = [d for d in all_days if d in expected]
    partial = max_days is not None and max_days < len(days)
    if partial:
        log.warning("PARTIAL download requested: first %d of %d days only", max_days, len(days))
        days = days[:max_days]
    expected_total = sum(expected[d] for d in days)
    log.info("expect %s rows across %d days", f"{expected_total:,}", len(days))

    todo = [d for d in days if force or not part_path(NYC311_RAW_DIR, d).exists()]
    log.info("%d days already on disk, %d to download with %d workers", len(days) - len(todo), len(todo), workers)

    results: list[dict] = []
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_and_save_day, d, expected[d], NYC311_RAW_DIR, page_size): d for d in todo}
        for i, fut in enumerate(as_completed(futures), 1):
            d = futures[fut]
            try:
                res = fut.result()
            except Exception as exc:  # network gave up, bad response… record and continue
                res = {"day": d.isoformat(), "rows": 0, "ok": False, "problems": [f"{type(exc).__name__}: {exc}"]}
            results.append(res)
            if i % 10 == 0 or i == len(todo) or not res["ok"]:
                rate = i / (time.perf_counter() - t0)
                log.info("[%d/%d] %s rows=%s ok=%s  (%.2f days/s)", i, len(todo), res["day"], res["rows"], res["ok"], rate)

    failed = [r for r in results if not r["ok"]]
    # Days already on disk were verified when written; re-check they still exist.
    missing_parts = [d for d in days if not part_path(NYC311_RAW_DIR, d).exists()]

    df = consolidate(NYC311_RAW_DIR, days, NYC311_PARQUET)
    summary = summarise(df)
    complete = not failed and not missing_parts and summary["rows"] == expected_total
    manifest = {
        "source": f"{BASE_URL} (NYC Open Data, Socrata)",
        "downloaded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "date_range": {"start_inclusive": start.isoformat(), "end_exclusive": end.isoformat()},
        "partial_sample": partial,
        "days_requested": len(days),
        "expected_rows_from_server": expected_total,
        **summary,
        "complete_and_verified": complete,
        "failed_days": failed,
        "missing_days": [d.isoformat() for d in missing_parts],
        "download_seconds": round(time.perf_counter() - t0, 1),
    }
    NYC311_MANIFEST.write_text(json.dumps(manifest, indent=2))

    log.info("saved %s rows -> %s", f"{summary['rows']:,}", NYC311_PARQUET)
    log.info("created_date range: %s .. %s", summary["created_min"], summary["created_max"])
    if complete:
        log.info("VERIFIED: row count matches server (%s)%s", f"{expected_total:,}", "  [PARTIAL SAMPLE]" if partial else "")
        return 0
    log.error("NOT COMPLETE: %d failed days, %d missing parts, rows %s vs expected %s — re-run to resume",
              len(failed), len(missing_parts), f"{summary['rows']:,}", f"{expected_total:,}")
    return 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--start", type=date.fromisoformat, default=DEFAULT_START, help="inclusive, YYYY-MM-DD")
    p.add_argument("--end", type=date.fromisoformat, default=DEFAULT_END, help="exclusive, YYYY-MM-DD")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--page-size", type=int, default=PAGE_SIZE)
    p.add_argument("--days", type=int, default=None, help="explicit partial sample: first N days (marked in manifest)")
    p.add_argument("--force", action="store_true", help="re-download days already on disk")
    p.add_argument("--verify-only", action="store_true", help="print the manifest of the existing download")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")

    if args.verify_only:
        if not NYC311_MANIFEST.exists():
            log.error("no manifest at %s — run the download first", NYC311_MANIFEST)
            return 1
        print(NYC311_MANIFEST.read_text())
        return 0 if json.loads(NYC311_MANIFEST.read_text())["complete_and_verified"] else 1
    try:
        return run(args.start, args.end, args.workers, args.page_size, args.days, args.force)
    except DownloadError as exc:
        log.error("download failed: %s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
