"""Optional API key providers (OpenRouteService) and keeping keys out of git.

Keywords: ORS = OpenRouteService (routing + geocoding API with a free key);
OSRM = Open Source Routing Machine; .env = local settings file that git and
Docker builds ignore. Every test here is offline: the HTTP call is faked.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

from route_optimizer.core.config import get_settings
from route_optimizer.integrations import geocoding
from route_optimizer.optimizer import GeoPoint
from route_optimizer.optimizer import matrix as matrix_mod
from route_optimizer.optimizer.matrix import DistanceMatrixBuilder

ROOT = Path(__file__).resolve().parents[2]
KEY = "test-key-not-real-0123456789"
POINTS = [GeoPoint(26.9124, 75.7873), GeoPoint(26.85, 75.80), GeoPoint(26.95, 75.70)]


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_ors_matrix_sends_key_in_header_only(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        body = json.loads(req.data)
        n_src, n_dst = len(body["sources"]), len(body["destinations"])
        assert body["locations"][0] == [75.7873, 26.9124]  # ORS order is [lng, lat]
        grid = [[100 * (a + b + 1) for b in range(n_dst)] for a in range(n_src)]
        return _Resp(json.dumps({"distances": grid, "durations": grid}).encode())

    monkeypatch.setattr(matrix_mod.urllib.request, "urlopen", fake_urlopen)
    m = DistanceMatrixBuilder(metric="ors", ors_api_key=KEY).build(POINTS)
    assert m.source == "ors" and not m.estimated
    assert m.get_distance(0, 1) > 0
    assert seen["auth"] == KEY
    assert KEY not in seen["url"]


def test_ors_without_key_falls_back_to_estimate():
    m = DistanceMatrixBuilder(metric="ors", ors_api_key="").build(POINTS)
    assert m.source == "haversine" and m.estimated


def test_ors_geocoder_reads_geojson(monkeypatch):
    def fake_urlopen(req, timeout=0):
        assert req.get_header("Authorization") == KEY and KEY not in req.full_url
        feat = {"geometry": {"coordinates": [75.81, 26.91]}, "properties": {"confidence": 0.9, "label": "MI Road, Jaipur"}}
        return _Resp(json.dumps({"features": [feat]}).encode())

    monkeypatch.setattr(geocoding.urllib.request, "urlopen", fake_urlopen)
    g = geocoding.OrsGeocoder(KEY, min_interval_s=0)
    r = g.geocode("MI Road, Jaipur")
    assert (r.lat, r.lng, r.confidence) == (26.91, 75.81, 0.9)
    assert KEY not in repr(g)


def test_settings_repr_hides_secrets(tmp_path):
    s = get_settings(data_dir=tmp_path, ors_api_key=KEY, secret_key="s3cret-session-key")
    text = repr(s)
    assert KEY not in text and "s3cret-session-key" not in text


def test_health_reports_key_presence_not_value(tmp_path):
    from fastapi.testclient import TestClient

    from route_optimizer.web.app import create_app

    s = get_settings(data_dir=tmp_path, routing_provider="ors", geocoder="none", ors_api_key=KEY)
    with TestClient(create_app(s, create_tables=True)) as c:
        body = c.get("/health").text
    assert '"ors_api_key":"set"' in body.replace(" ", "")
    assert KEY not in body


def test_env_file_is_never_committed_or_baked_into_images():
    for name in (".gitignore", ".dockerignore"):
        lines = [ln.strip() for ln in (ROOT / name).read_text(encoding="utf-8").splitlines()]
        assert ".env" in lines, f"{name} must exclude .env"
    assert "RO_ORS_API_KEY=" in (ROOT / ".env.example").read_text(encoding="utf-8")
    # The example file must never carry a real value.
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith("RO_ORS_API_KEY="):
            assert line.strip() == "RO_ORS_API_KEY="
