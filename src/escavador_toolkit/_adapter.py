"""Transport boundary for the pinned official SDK and V2 monitor endpoints."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from typing import Any
from urllib.parse import urlsplit

import httpx

_HOST = "api.escavador.com"
_OMIT_FIELDS = {"last_valid_cursor", "cpf", "cnpj", "cpf_cnpj", "documento"}


class EscavadorError(Exception):
    """A provider error without request URLs, raw payloads, or identifiers."""

    def __init__(self, operation: str, status: int | None = None):
        self.operation = operation
        self.status = status
        suffix = f" (HTTP {status})" if status is not None else ""
        super().__init__(f"Escavador operation failed: {operation}{suffix}")


@dataclass(repr=False, frozen=True)
class Page:
    """A page of data with a lazy continuation."""

    items: tuple[dict[str, Any], ...]
    cursor: str | None = field(default=None, repr=False)
    next_page: Callable[[], "Page"] | None = field(default=None, repr=False)


def _clean(value: Any) -> Any:
    """Convert SDK objects without exposing their internal cursors or document fields."""
    if isinstance(value, Enum):
        return _clean(value.value)
    if is_dataclass(value):
        value = {f.name: getattr(value, f.name) for f in fields(value)}
    if isinstance(value, Mapping):
        return {
            k: _clean(v)
            for k, v in value.items()
            if isinstance(k, str) and not k.startswith("_") and k not in _OMIT_FIELDS
        }
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError("Unsupported provider data type")


def _cursor_query(cursor: str, path: str, operation: str) -> str:
    """Extract pagination data, never routing a request to a provider-supplied URL."""
    try:
        parsed = urlsplit(cursor)
        if (
            (parsed.scheme, parsed.netloc) in {("https", _HOST), ("", "")}
            and parsed.path == path
            and parsed.query
            and not parsed.fragment
        ):
            return parsed.query
    except ValueError:
        pass
    raise EscavadorError(operation)


class OfficialSDKAdapter:
    """Compose SDK models with a bounded transport for V2 and balance requests."""

    def __init__(self, token: str, *, timeout: float, transport: httpx.BaseTransport | None,
                 read_transport: httpx.BaseTransport | None = None):
        options = dict(
            base_url=f"https://{_HOST}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=timeout,
            follow_redirects=False,
        )
        self._read_http = httpx.Client(**options, transport=read_transport)
        self._http = httpx.Client(**options, transport=transport)

    def close(self) -> None:
        try:
            self._read_http.close()
        finally:
            self._http.close()

    @staticmethod
    def _response(client: httpx.Client, method: str, operation: str, path: str,
                  **kwargs: Any) -> dict[str, Any]:
        try:
            response = client.request(method, path, **kwargs)
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError("Unexpected provider response")
            return body
        except httpx.HTTPStatusError as exc:
            error = EscavadorError(operation, exc.response.status_code)
        except (httpx.RequestError, ValueError, TypeError):
            error = EscavadorError(operation)
        raise error

    def _page(self, path: str, operation: str, constructor: Callable[..., Any],
              params: Any = None, *, query: str | None = None) -> Page:
        url = f"{path}?{query}" if query is not None else path
        body = self._response(self._read_http, "GET", operation, url, params=params)
        try:
            rows = body["items"]
            links = body.get("links", {})
            if not isinstance(rows, list) or not isinstance(links, dict):
                raise TypeError("Unexpected page")
            cursor = links.get("next")
            if cursor not in (None, "") and not isinstance(cursor, str):
                raise TypeError("Unexpected next link")
            items = tuple(_clean(constructor(row)) for row in rows if row is not None)
        except (KeyError, AttributeError, TypeError, ValueError):
            pass
        else:
            def advance() -> Page:
                query = _cursor_query(cursor, path, operation)
                return self._page(path, operation, constructor, query=query)

            return Page(items, cursor or None, advance if cursor else None)
        raise EscavadorError(operation)

    def processes(self, cpf: str) -> Page:
        from escavador.v2 import Processo
        return self._page("/api/v2/envolvido/processos", "process_search", Processo.from_json,
                          {"cpf_cnpj": cpf, "incluir_homonimos": 0})

    def movements(self, cnj: str) -> Page:
        from escavador.v2 import Movimentacao
        return self._page(f"/api/v2/processos/numero_cnj/{cnj}/movimentacoes",
                          "movements", Movimentacao.from_json)

    def balance(self) -> dict[str, Any]:
        return _clean(self._response(self._read_http, "GET", "balance",
                                    "/api/v1/quantidade-creditos"))

    def _post(self, operation: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return _clean(self._response(self._http, "POST", operation, path, json=payload))

    def monitor_cpf(self, cpf: str) -> dict[str, Any]:
        result = self._post("monitor_cpf", "/api/v2/monitoramentos/novos-processos", {"termo": cpf})
        result.pop("termo", None)
        return result

    def monitor_process(self, cnj: str) -> dict[str, Any]:
        return self._post("monitor_process", "/api/v2/monitoramentos/processos", {"numero": cnj})
