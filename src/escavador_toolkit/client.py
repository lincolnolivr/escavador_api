"""Public workflows for process search, movement history, and explicit monitoring."""

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
import json
import os
from math import isfinite
import re
from typing import Any

import httpx

from ._adapter import EscavadorError, OfficialSDKAdapter, Page
from .filters import ProcessFilters

_CPF = re.compile(r"(?:[0-9]{11}|[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2})")
_CNJ = re.compile(r"(?:[0-9]{20}|[0-9]{7}-[0-9]{2}\.[0-9]{4}\.[0-9]\.[0-9]{2}\.[0-9]{4})")


def _cpf(value: str) -> str:
    if not isinstance(value, str) or not _CPF.fullmatch(value):
        raise ValueError("CPF must have 11 digits, optionally in standard format")
    digits = value.replace(".", "").replace("-", "")
    if len(set(digits)) == 1:
        raise ValueError("Invalid CPF")
    for length in (9, 10):
        check = (sum(int(x) * weight for x, weight in
                     zip(digits[:length], range(length + 1, 1, -1))) * 10) % 11
        if int(digits[length]) != (0 if check == 10 else check):
            raise ValueError("Invalid CPF")
    return digits


def _cnj(value: str) -> str:
    if not isinstance(value, str) or not _CNJ.fullmatch(value):
        raise ValueError("CNJ must have 20 digits, optionally in standard format")
    if len(value) == 20:
        return f"{value[:7]}-{value[7:9]}.{value[9:13]}.{value[13]}.{value[14:16]}.{value[16:]}"
    return value


@dataclass(frozen=True)
class Limits:
    """Bound attempted provider operations; these are not money or credit estimates."""

    max_requests: int = 25
    max_monitors: int = 5

    def __post_init__(self) -> None:
        if type(self.max_requests) is not int or self.max_requests < 1:
            raise ValueError("max_requests must be a positive integer")
        if type(self.max_monitors) is not int or self.max_monitors < 0:
            raise ValueError("max_monitors must be a non-negative integer")


@dataclass(frozen=True)
class SearchIssue:
    """Sanitized error metadata; process_index points into result.records."""

    operation: str
    reason: str
    status: int | None = None
    process_index: int | None = None


@dataclass(frozen=True)
class MonitorLookup:
    """Sanitized evidence of existing monitors, never proof of which POST created one."""

    matching_ids: tuple[int, ...]
    issues: tuple[SearchIssue, ...]
    requests_attempted: int

    @property
    def status(self) -> str:
        """Return found, multiple_matches, not_found, or incomplete."""
        if self.issues:
            return "incomplete"
        if len(self.matching_ids) == 1:
            return "found"
        return "multiple_matches" if self.matching_ids else "not_found"


@dataclass
class ProcessRecord:
    """A source header and the movements retrieved so far, if requested."""

    header: dict[str, Any] = field(repr=False)
    movements: list[dict[str, Any]] | None = field(default=None, repr=False)
    monitor: dict[str, Any] | None = field(default=None, repr=False)


@dataclass
class SearchResult:
    """A result with explicit completeness, safe default repr, and opt-in exports."""

    records: list[ProcessRecord] = field(default_factory=list, repr=False)
    issues: list[SearchIssue] = field(default_factory=list)
    requests_attempted: int = 0
    monitors_attempted: int = 0

    @property
    def complete(self) -> bool:
        return not self.issues

    def to_dict(self) -> dict[str, Any]:
        """Export retrieved records. Treat this output as sensitive."""
        return {**asdict(self), "complete": self.complete}

    def to_json(self, *, indent: int | None = None) -> str:
        """Serialize the complete result envelope as JSON."""
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def to_dataframe(self):
        """Return one row per case, with history and monitor in nested columns."""
        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError("Install escavador-toolkit[data] for pandas export") from exc
        return pd.DataFrame(
            [asdict(record) for record in self.records],
            columns=["header", "movements", "monitor"],
        )


def _matching(row: dict[str, Any], filters: ProcessFilters | None) -> bool:
    if filters is None:
        return True
    parties = [row.get("titulo_polo_ativo"), row.get("titulo_polo_passivo")]
    kinds, descriptions = [], []
    for source in row.get("fontes") or []:
        cover = source.get("capa") or {}
        parties.extend(person.get("nome") for person in source.get("envolvidos") or [])
        kinds.extend([cover.get("classe"), cover.get("area")])
        descriptions.append(cover.get("assunto"))
        for subject in cover.get("assuntos_normalizados") or []:
            descriptions.append(subject.get("nome"))
        main_subject = cover.get("assunto_principal_normalizado") or {}
        descriptions.append(main_subject.get("nome"))
    def joined(values: list[Any]) -> str:
        # Newlines avoid substring matching through the boundaries of different fields.
        return "\n".join(v for v in values if isinstance(v, str))
    return filters.matches(involved=joined(parties), type=joined(kinds),
                           description=joined(descriptions))


class _Search:
    """One workflow with a shared budget and a record of partial failures."""

    def __init__(self, limits: Limits):
        self.limits = limits
        self.result = SearchResult()

    def call(self, fn: Callable[[], Any], operation: str, index: int | None = None) -> Any:
        if self.result.requests_attempted >= self.limits.max_requests:
            self.result.issues.append(SearchIssue(operation, "request_limit", process_index=index))
            return None
        self.result.requests_attempted += 1
        try:
            return fn()
        except EscavadorError as exc:
            self.result.issues.append(SearchIssue(operation, "provider_error", exc.status, index))
            return None

    def pages(self, first: Callable[[], Page], operation: str, index: int | None = None):
        cursor_set: set[str] = set()
        fn = first
        while fn is not None:
            page = self.call(fn, operation, index)
            if page is None:
                return
            yield from page.items
            if page.cursor and page.cursor in cursor_set:
                self.result.issues.append(SearchIssue(operation, "repeated_cursor", process_index=index))
                return
            if page.cursor:
                cursor_set.add(page.cursor)
            fn = page.next_page

    def monitor(self, submit: Callable[[], dict[str, Any]], index: int) -> None:
        def counted_submit():
            self.result.monitors_attempted += 1
            return submit()
        self.result.records[index].monitor = self.call(counted_submit, "monitor_process", index)


class _Processes:
    def __init__(self, adapter):
        self._adapter = adapter

    def by_cpf(self, cpf: str, *, detail: str = "header", filters: ProcessFilters | None = None,
               monitor: bool = False, limits: Limits | None = None) -> SearchResult:
        """Search by exact CPF; monitoring requires explicit consent via monitor=True.

        A header search does not load movements. Full history is provider-visible
        movements, not a certified record or full docket. An incomplete read
        never starts batch monitoring. The first monitor failure halts writes.
        """
        if detail not in {"header", "full"}:
            raise ValueError("detail must be 'header' or 'full'")
        if type(monitor) is not bool:
            raise TypeError("monitor must be a bool")
        if filters is not None and not isinstance(filters, ProcessFilters):
            raise TypeError("filters must be a ProcessFilters instance")
        if limits is not None and not isinstance(limits, Limits):
            raise TypeError("limits must be a Limits instance")
        cpf = _cpf(cpf)
        search = _Search(limits if limits is not None else Limits())
        result = search.result
        targets: list[str] = []
        seen: set[str] = set()
        for header in search.pages(lambda: self._adapter.processes(cpf), "process_search"):
            if not _matching(header, filters):
                continue
            try:
                cnj = _cnj(header.get("numero_cnj"))
            except ValueError:
                result.issues.append(SearchIssue("process_search", "invalid_process_number"))
                continue
            if cnj not in seen:
                seen.add(cnj)
                targets.append(cnj)
                result.records.append(ProcessRecord(header=header))
        if detail == "full":
            for index, cnj in enumerate(targets):
                if result.requests_attempted >= search.limits.max_requests:
                    result.issues.append(SearchIssue("movements", "request_limit", process_index=index))
                    break
                result.records[index].movements = list(search.pages(
                    lambda: self._adapter.movements(cnj), "movements", index
                ))
        if monitor:
            if result.issues:
                result.issues.append(SearchIssue("monitor_process", "incomplete_read_no_monitors"))
            elif (len(targets) > search.limits.max_monitors
                  or result.requests_attempted + len(targets) > search.limits.max_requests):
                result.issues.append(SearchIssue("monitor_process", "batch_limit_no_monitors"))
            else:
                for index, cnj in enumerate(targets):
                    search.monitor(lambda: self._adapter.monitor_process(cnj), index)
                    if result.issues:
                        break
        return result


class _Monitors:
    def __init__(self, adapter):
        self._adapter = adapter

    def by_cpf(self, cpf: str) -> dict[str, Any]:
        """Explicitly create a new-process monitor by CPF (one attempt, no retry)."""
        return self._adapter.monitor_cpf(_cpf(cpf))

    def by_process(self, cnj: str) -> dict[str, Any]:
        """Explicitly create a process monitor, preserving its provider status."""
        return self._adapter.monitor_process(_cnj(cnj))


    def _find(self, target: str, normalize: Callable[[str], str], match_field: str,
              first: Callable[[], Page], operation: str, limits: Limits | None) -> MonitorLookup:
        search = _Search(limits or Limits())
        ids: dict[int, None] = {}
        invalid_row = False
        for row in search.pages(first, operation):
            value = row.get(match_field)
            if not isinstance(value, str):
                invalid_row = True
                continue
            try:
                same_target = normalize(value) == target
            except ValueError:
                # Term lists contain names as well as documents.
                invalid_row = invalid_row or match_field != "termo"
                continue
            if same_target:
                monitor_id = row.get("id")
                if type(monitor_id) is int and monitor_id > 0:
                    ids[monitor_id] = None
                else:
                    invalid_row = True
        if invalid_row:
            search.result.issues.append(SearchIssue(operation, "invalid_monitor_record"))
        return MonitorLookup(tuple(ids), tuple(search.result.issues),
                             search.result.requests_attempted)

    def find_by_cpf(self, cpf: str, *, limits: Limits | None = None) -> MonitorLookup:
        """Find existing exact CPF monitors by bounded GETs. Never create or retry."""
        return self._find(_cpf(cpf), _cpf, "termo", self._adapter.list_cpf_monitors,
                          "list_cpf_monitors", limits)

    def find_by_process(self, cnj: str, *, limits: Limits | None = None) -> MonitorLookup:
        """Find existing CNJ monitors by bounded GETs. Never create or retry."""
        return self._find(_cnj(cnj), _cnj, "numero", self._adapter.list_process_monitors,
                          "list_process_monitors", limits)


class EscavadorClient:
    """Compose official SDK models and Escavador HTTP calls.

    Set ESCAVADOR_API_KEY or pass a token. Never pass production tokens to tests.
    The timeout applies to each HTTP request, not the whole workflow.
    """

    def __init__(self, api_key: str | None = None, *, timeout: float = 20.0,
                 monitor_transport: httpx.BaseTransport | None = None,
                 read_transport: httpx.BaseTransport | None = None, _adapter=None):
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        if _adapter is None:
            token = api_key if api_key is not None else os.getenv("ESCAVADOR_API_KEY")
            if not isinstance(token, str) or not token.strip():
                raise ValueError("Set ESCAVADOR_API_KEY or provide api_key")
            _adapter = OfficialSDKAdapter(token.strip(), timeout=timeout, transport=monitor_transport,
                                          read_transport=read_transport)
        self._adapter = _adapter
        self.processes = _Processes(_adapter)
        self.monitors = _Monitors(_adapter)

    def balance(self) -> dict[str, Any]:
        """Read available credits without estimating prices."""
        return self._adapter.balance()

    def close(self) -> None:
        """Close resources owned by the client."""
        self._adapter.close()

    def __enter__(self) -> "EscavadorClient":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
