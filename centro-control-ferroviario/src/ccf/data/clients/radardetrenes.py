"""Cliente HTTP para la API pública de RadarDeTrenes.

Fuente: datos de Renfe y ADIF a través de RadarDeTrenes (https://radardetrenes.com).
Usa ETag/If-None-Match para no descargar de nuevo si nada ha cambiado y
respeta el 429 (rate limit) devolviendo un error claro.
"""
from typing import Any

import httpx

from ccf.config import get_settings


class RadarClientError(RuntimeError):
    pass


class RadarDeTrenesClient:
    def __init__(self, base_url: str | None = None, timeout: float | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        s = get_settings()
        self._client = httpx.Client(
            base_url=base_url or s.radar_base_url,
            timeout=timeout or s.http_timeout_s,
            headers={"User-Agent": "centro-control-ferroviario/0.1 (proyecto academico)"},
            transport=transport,
        )
        self._etags: dict[str, str] = {}
        self._cache: dict[str, Any] = {}

    def _get(self, path: str, params: dict | None = None) -> Any:
        key = path + str(sorted((params or {}).items()))
        headers = {"If-None-Match": self._etags[key]} if key in self._etags else {}
        resp = self._client.get(path, params=params, headers=headers)
        if resp.status_code == 304:
            return self._cache[key]
        if resp.status_code == 429:
            raise RadarClientError(f"Límite de peticiones alcanzado; reintentar en {resp.headers.get('Retry-After', '?')} s")
        if resp.status_code >= 400:
            raise RadarClientError(f"Error {resp.status_code} en {path}")
        data = resp.json()
        if etag := resp.headers.get("ETag"):
            self._etags[key] = etag
            self._cache[key] = data
        return data

    def fleet(self, type_: str = "all") -> dict:
        return self._get("/fleet", {"type": type_})

    def stations(self) -> dict:
        return self._get("/stations")

    def station_alerts(self, code: int | str) -> dict:
        return self._get(f"/stations/{code}/alerts")

    def train_stops(self, train_id: str) -> dict:
        return self._get(f"/trains/{train_id}/stops")

    def close(self) -> None:
        self._client.close()
