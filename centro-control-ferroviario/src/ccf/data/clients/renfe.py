"""Cliente para el portal de datos abiertos de Renfe (data.renfe.com).

Conjunto "Incidencias y avisos" de Cercanías, en formato GTFS-Realtime
servido como JSON. Se actualiza cada 20 s. Licencia CC BY 4.0: hay que
citar a Renfe como fuente.
"""
import httpx

from ccf.config import get_settings


class RenfeClientError(RuntimeError):
    pass


class RenfeAlertsClient:
    def __init__(self, url: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        s = get_settings()
        self.url = url or s.renfe_alerts_url
        self._client = httpx.Client(timeout=s.http_timeout_s, transport=transport,
                                    headers={"User-Agent": "centro-control-ferroviario/0.1 (proyecto academico)"})
        self._etag: str | None = None
        self._cache: dict | None = None

    def alerts(self) -> dict:
        headers = {"If-None-Match": self._etag} if self._etag else {}
        resp = self._client.get(self.url, headers=headers)
        if resp.status_code == 304 and self._cache is not None:
            return self._cache
        if resp.status_code >= 400:
            raise RenfeClientError(f"Error {resp.status_code} al descargar avisos de Renfe")
        data = resp.json()
        if etag := resp.headers.get("ETag"):
            self._etag, self._cache = etag, data
        return data

    def close(self) -> None:
        self._client.close()
