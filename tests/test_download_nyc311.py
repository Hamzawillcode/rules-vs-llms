"""Downloader tests. Offline tests mock HTTP; the `network` test hits the live API (one small query)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
import requests

from scripts import download_nyc311 as dl

HEADER = ",".join(f'"{c}"' for c in dl.COLUMNS)


def _row(key, created="2023-03-15T10:00:00.000"):
    return f'"{key}","{created}",,"NYPD","Noise","Loud Music","10001","MANHATTAN","40.7","-73.9","Closed","Police responded – café"'


def _csv(*rows):
    return ("\n".join([HEADER, *rows]) + "\n").encode("utf-8")


class FakeResp:
    def __init__(self, status=200, content=b"", payload=None):
        self.status_code, self.content, self._payload = status, content, payload
        self.text = content.decode("utf-8", "replace")

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.params_seen = []

    def get(self, url, params, timeout):
        self.params_seen.append(dict(params))
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def test_parse_csv_keeps_strings_nulls_and_utf8():
    df = dl.parse_csv(_csv(_row("1")))
    assert list(df.columns) == dl.COLUMNS
    assert df.loc[0, "incident_zip"] == "10001"  # string, leading zeros safe
    assert pd.isna(df.loc[0, "closed_date"])  # empty -> null
    assert "café" in df.loc[0, "resolution_description"]  # explicit UTF-8 decode


def test_parse_csv_rejects_missing_columns():
    with pytest.raises(dl.DownloadError):
        dl.parse_csv(b'"unique_key","created_date"\n"1","2023-01-01"\n')


def test_download_day_paginates_until_short_page():
    s = FakeSession([FakeResp(content=_csv(_row("1"), _row("2"))), FakeResp(content=_csv(_row("3")))])
    df = dl.download_day(s, date(2023, 3, 15), page_size=2)
    assert list(df["unique_key"]) == ["1", "2", "3"]
    assert [p["$offset"] for p in s.params_seen] == [0, 2]
    assert all(p["$order"] == "unique_key" for p in s.params_seen)  # stable ordering => no overlap
    assert "2023-03-16T00:00:00" in s.params_seen[0]["$where"]


def test_retry_on_network_error_and_503_then_success():
    s = FakeSession([requests.ConnectionError("reset"), FakeResp(status=503), FakeResp(content=b"ok")])
    r = dl.get_with_retry(s, "u", {}, sleep=lambda _: None)
    assert r.content == b"ok" and len(s.params_seen) == 3


def test_non_retryable_http_error_fails_fast():
    s = FakeSession([FakeResp(status=400, content=b"bad query")])
    with pytest.raises(dl.DownloadError, match="400"):
        dl.get_with_retry(s, "u", {}, sleep=lambda _: None)


def test_retry_gives_up():
    s = FakeSession([FakeResp(status=429)] * 3)
    with pytest.raises(dl.DownloadError, match="giving up"):
        dl.get_with_retry(s, "u", {}, max_retries=3, sleep=lambda _: None)


def test_check_day_detects_truncation_duplicates_and_stray_rows():
    day = date(2023, 3, 15)
    good = dl.parse_csv(_csv(_row("1"), _row("2")))
    assert dl.check_day(good, day, expected=2) == []
    assert any("!= server count 3" in p for p in dl.check_day(good, day, expected=3))  # truncation caught
    dup = dl.parse_csv(_csv(_row("1"), _row("1")))
    assert any("duplicate" in p for p in dl.check_day(dup, day, expected=2))
    stray = dl.parse_csv(_csv(_row("1", created="2023-03-16T00:00:01.000")))
    assert any("outside the day" in p for p in dl.check_day(stray, day, expected=1))


def test_expected_daily_counts_parsing():
    payload = [{"day": "2023-01-01T00:00:00.000", "n": "6209"}, {"day": "2023-01-02T00:00:00.000", "n": "6680"}]
    s = FakeSession([FakeResp(payload=payload)])
    counts = dl.fetch_expected_daily_counts(s, date(2023, 1, 1), date(2023, 1, 3))
    assert counts == {date(2023, 1, 1): 6209, date(2023, 1, 2): 6680}


@pytest.mark.network
def test_live_api_one_page_matches_schema():
    s = dl.make_session()
    df = dl.parse_csv(dl.get_with_retry(s, f"{dl.BASE_URL}.csv", {
        "$select": ",".join(dl.COLUMNS), "$where": dl.day_where(date(2023, 1, 1)),
        "$order": "unique_key", "$limit": 5}).content)
    assert len(df) == 5 and list(df.columns) == dl.COLUMNS
    assert df["created_date"].str.startswith("2023-01-01").all()
