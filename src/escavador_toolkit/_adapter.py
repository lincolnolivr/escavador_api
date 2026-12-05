"""Transport boundary for the pinned official SDK and V2 monitor endpoints."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
import re
from threading import RLock
from typing import Any
from urllib.parse import urlsplit

import httpx

_HOST = "api.escavador.com"
_SDK_LOCK = RLock()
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


def _validate_cursor(cursor: str, path: str, operation: str) -> None:
    """Trust only a cursor for the same endpoint on the official HTTPS origin."""
    try:
        parsed = urlsplit(cursor)
        if (
            (parsed.scheme, parsed.netloc) in {("https", _HOST), ("", "")}
            and parsed.path == path
            and parsed.query
            and not re.search(r'/api/v[0-9]/', parsed.query)
            and not parsed.fragment
        ):
            return
    except ValueError:
        pass
    raise EscavadorError(operation)


class OfficialSDKAdapter:
    """Encapsulate SDK 0.11.x, whose credentials are process-global."""

    def __init__(self, token: str, *, timeout: float, transport: httpx.BaseTransport | None):
        self._token = token
        self._http = httpx.Client(
            base_url=f"https://{_HOST}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def _sdk(self, operation: str, call: Callable[[], Any]) -> Any:
        try:
            from escavador import api
            with _SDK_LOCK:
                previous = api.__APIKEY__
                try:
                    api.config(self._token)
                    return call()
                finally:
                    api.config(previous)
        except Exception as exc:
            status = getattr(exc, "status", None)
            error = EscavadorError(operation, status if isinstance(status, int) else None)
        raise error

    def _page(self, items: Any, path: str, operation: str, fallback: Any = None) -> Page:
        cursor_owner = items[-1] if items else fallback
        cursor = getattr(cursor_owner, "last_valid_cursor", None)
        continuation = items.continuar_busca if items else getattr(fallback, "continuar_busca", None)

        def advance() -> Page:
            _validate_cursor(cursor, path, operation)
            return self._sdk(operation, lambda: self._page(
                continuation(), path, operation, fallback if not items else None
            ))

        return Page(tuple(_clean(item) for item in items), cursor or None,
                    advance if cursor and continuation else None)

    def processes(self, cpf: str) -> Page:
        def start() -> Page:
            from escavador.v2 import Processo
            involved, items = Processo.por_cpf(cpf=cpf, incluir_homonimos=False)
            return self._page(items, "/api/v2/envolvido/processos", "process_search", involved)
        return self._sdk("process_search", start)

    def movements(self, cnj: str) -> Page:
        def start() -> Page:
            from escavador.v2 import Processo
            items = Processo.movimentacoes(numero_cnj=cnj)
            return self._page(items, f"/api/v2/processos/numero_cnj/{cnj}/movimentacoes", "movements")
        return self._sdk("movements", start)

    def balance(self) -> dict[str, Any]:
        def get() -> dict[str, Any]:
            from escavador import Saldo
            result = Saldo.quantidade()
            if not result["sucesso"]:
                raise EscavadorError("balance", result["http_status"])
            body = result["resposta"]
            if not isinstance(body, dict):
                raise EscavadorError("balance")
            return _clean(body)
        return self._sdk("balance", get)

    def _post(self, operation: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http.post(path, json=payload)
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError("Unexpected monitor response")
            return _clean(body)
        except httpx.HTTPStatusError as exc:
            error = EscavadorError(operation, exc.response.status_code)
        except (httpx.RequestError, ValueError, TypeError):
            error = EscavadorError(operation)
        raise error

    def monitor_cpf(self, cpf: str) -> dict[str, Any]:
        result = self._post("monitor_cpf", "/api/v2/monitoramentos/novos-processos", {"termo": cpf})
        result.pop("termo", None)
        return result

    def monitor_process(self, cnj: str) -> dict[str, Any]:
        return self._post("monitor_process", "/api/v2/monitoramentos/processos", {"numero": cnj})
