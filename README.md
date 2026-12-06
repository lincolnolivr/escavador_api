# Escavador Toolkit

Independent Python toolkit for the Escavador Business API, built on the
[official Escavador SDK](https://github.com/Escavador/escavador-python).
It is not affiliated with Escavador. See the [changelog](CHANGELOG.md) and
[release checklist](docs/release-checklist.md).

## Install from a checkout

```sh
python -m pip install .
# Optional pandas support
python -m pip install ".[data]"
```

Requires Python 3.10 or later. The CI matrix tests Python 3.10–3.13. Set `ESCAVADOR_API_KEY` in your environment
before running the example. Supply an authorized CPF at runtime; do not put
identifiers or API keys in source files, shell history, or examples.

```python
from escavador_toolkit import EscavadorClient, Limits, ProcessFilters

def search(cpf: str):
    with EscavadorClient() as client:
        return client.processes.by_cpf(
            cpf,
            detail="header",
            filters=ProcessFilters(type_include=("Trabalhista",)),
            limits=Limits(max_requests=10),
        )
```

- `detail="header"` retrieves process headers without calling the movements
  endpoint. `detail="full"` retrieves available movement pages for matching
  cases. It does not download the dockets or guarantee exhaustive coverage.
- Filters run locally before fetching history. Involved parties use the
  available source names and party titles; type uses class/area, and
  description uses the available process subjects. Missing values are treated
  as empty. Homonym expansion is disabled. The regex mode is for trusted
  patterns supplied by the caller.
- Check `result.complete` and `result.issues` before using the data. A failed
  or limited run can still contain records or partial movement histories.
  `result.to_dict()`, `to_json()` and optional `to_dataframe()` explicitly
  export sensitive data. Default object representations omit the records.
- `client.balance()` reads available credits from the provider.
  `Limits` bounds attempted operations, not money or credits. Search defaults
  to at most 25 attempts and allows at most 5 explicit batch monitors. The
  toolkit does not retry provider operations.

## Monitoring

Use `client.monitors.by_cpf(cpf)` for new processes associated with a CPF,
or `client.monitors.by_process(cnj)` to monitor a single process. To monitor
only the cases matched by the search, explicitly pass `monitor=True` to
`by_cpf`. A partial search or a batch over the limits does not create any
monitors. After the first ambiguous or failed monitor submission, the batch
stops. If creation times out, check existing monitors before deciding what to
do. Call `client.monitors.find_by_process(cnj)` or
`client.monitors.find_by_cpf(cpf)` with optional `Limits(max_requests=...)`.
These methods use GET only and return a `MonitorLookup` with `matching_ids`,
`requests_attempted`, `issues` and `status`. They never resubmit a creation.

A `found` result confirms one matching monitor was visible, not which request
created it or whether it is active. `not_found`, `multiple_matches`, and
`incomplete` do not resolve an ambiguous creation; do not automatically
resubmit on any of them.
A provider status of `PENDENTE` is not confirmation that the case was located.

## Validation boundaries

This toolkit does not authorize access to personal data. Use only an approved
purpose and authorized identifiers. Do not log returned records or enable
verbose HTTP logging on real identifiers. Consult the provider for
[costs and usage rules](https://api.escavador.com/v2/docs/).

The official SDK supplies the process and movement models. The toolkit owns
HTTPS requests so it can retain pagination links on empty pages and apply a
finite per-request timeout (20 seconds by default, configurable via
`EscavadorClient(timeout=...)`). It does not follow redirects or retry
requests. The timeout is not a total workflow deadline; use request limits
to bound the number of pages fetched. Local tests intercept all Escavador
requests and use synthetic cases. Passing these tests does not verify live
provider behavior, the charges for a request, or the activation of a monitor.

References: [V2 process search](https://api.escavador.com/v2/docs/consulta-de-processos),
[V2 new-process monitors](https://api.escavador.com/v2/docs/monitoramento-de-novos-processos),
[V2 case monitors](https://api.escavador.com/v2/docs/monitoramento-de-processos).
