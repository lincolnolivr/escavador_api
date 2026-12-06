"""Offline route/response tests using the actual pinned SDK and synthetic fixtures."""
import json

import httpx
import pytest

from escavador_toolkit import EscavadorClient, EscavadorError, Limits, ProcessFilters

# Checksum-valid test input constructed at runtime, never looked up.
def fixture_cpf():
    digits = [1, 0, 0, 0, 0, 0, 0, 0, 0]
    for length in (9, 10):
        check = sum(n * weight for n, weight in zip(digits, range(length + 1, 1, -1)))
        digits.append((check * 10 % 11) % 10)
    return "".join(map(str, digits))


CPF = fixture_cpf()
CNJ1 = "0000000-00.0000.0.00.0001"
CNJ2 = "0000000-00.0000.0.00.0002"
SEARCH = "/api/v2/envolvido/processos"
MOVEMENTS = f"/api/v2/processos/numero_cnj/{CNJ1}/movimentacoes"
BASE = "https://api.escavador.com"


def data(items, next_path=None, **kwargs):
    return {"items": items, "links": {"next": next_path}, **kwargs}


def case(cnj, title="Synthetic labor party", category="Trabalhista"):
    return {"numero_cnj": cnj, "titulo_polo_ativo": title, "fontes": [{
        "id": 1, "processo_fonte_id": 1, "descricao": "Fonte fictícia", "nome": "Fonte",
        "sigla": "TEST", "grau": 1, "grau_formatado": "Primeiro", "tipo": "TRIBUNAL",
        "data_inicio": None, "data_ultima_movimentacao": None, "fisico": False, "sistema": "TEST",
        "quantidade_movimentacoes": 0, "quantidade_envolvidos": 1, "url": None, "capa": {
            "classe": category, "assunto": "Férias", "area": None, "orgao_julgador": None,
            "data_distribuicao": None, "data_arquivamento": None, "valor_causa": None,
            "assunto_principal_normalizado": None,
        },
        "envolvidos": [{
            "tipo_pessoa": "FISICA", "quantidade_processos": 1, "nome": "Parte Fictícia",
            "tipo": "AUTOR", "tipo_normalizado": "AUTOR", "polo": "ATIVO", "cpf": CPF,
        }],
    }]}


@pytest.fixture
def simulated():
    sdk_calls, monitor_calls = [], []
    sdk_responses, monitor_responses = [], []

    def mock_read(request):
        assert (request.url.scheme, request.url.host) == ("https", "api.escavador.com")
        assert request.method == "GET"
        sdk_calls.append((request.method, request.url.path, request.url.query.decode(),
                          dict(request.url.params), request.headers["Authorization"],
                          request.extensions["timeout"]))
        assert sdk_responses, "Unexpected read call"
        code, body = sdk_responses.pop(0)
        if code is None:
            raise httpx.ReadTimeout("sensitive fixture", request=request)
        return httpx.Response(code, json=body)

    def mock_monitor(request):
        assert request.url.host == "api.escavador.com"
        assert request.method == "POST"
        monitor_calls.append((request.url.path, json.loads(request.content), request.headers["Authorization"]))
        assert monitor_responses, "Unexpected monitor call"
        code, body = monitor_responses.pop(0)
        return httpx.Response(code, json=body)

    def transports(api_key, **kwargs):
        return EscavadorClient(api_key, read_transport=httpx.MockTransport(mock_read),
                               monitor_transport=httpx.MockTransport(mock_monitor), **kwargs)

    return sdk_responses, monitor_responses, sdk_calls, monitor_calls, transports


def test_header_pagination_and_filtering_with_no_writes(simulated):
    sdk, _, calls, posts, transport = simulated
    sdk.extend([(200, data([case(CNJ1)], BASE + SEARCH + "?cursor=second")),
                (200, data([case(CNJ1), case(CNJ2, category="Cível")]))])
    with transport("test-only") as client:
        result = client.processes.by_cpf(CPF, filters=ProcessFilters(
            type_include=("Trabalhista",), involved_include=("parte ficticia",),
            description_include=("ferias",),
        ))
    assert result.complete and result.requests_attempted == 2
    assert result.records[0].movements is None
    assert [row.header["numero_cnj"] for row in result.records] == [CNJ1]
    assert calls[0][3] == {"cpf_cnpj": CPF, "incluir_homonimos": "0"}
    assert calls[1][2] == "cursor=second"
    assert all(c[4] == "Bearer test-only" for c in calls)
    assert not posts
    assert CPF not in result.to_json() and "last_valid_cursor" not in result.to_json()


def test_full_movements_and_exports(simulated):
    sdk, _, calls, posts, transport = simulated
    sdk.extend([(200, data([case(CNJ1)])),
                (200, data([{"id": 1, "data": "2000-01-01", "conteudo": "Primeiro"}],
                           BASE + MOVEMENTS + "?cursor=next")),
                (200, data([{"id": 2, "data": "2000-01-02", "conteudo": "Segundo"}]))])
    with transport("test-only") as client:
        result = client.processes.by_cpf(CPF, detail="full")
    assert result.complete and result.requests_attempted == 3
    assert [row["id"] for row in result.records[0].movements] == [1, 2]
    assert [c[1] for c in calls] == [SEARCH, MOVEMENTS, MOVEMENTS]
    assert not posts
    assert json.loads(result.to_json())["complete"]
    pytest.importorskip("pandas")
    frame = result.to_dataframe()
    assert list(frame.columns) == ["header", "movements", "monitor"]
    assert len(frame.iloc[0]["movements"]) == 2


def test_partial_history_kept_and_batch_never_started(simulated):
    sdk, _, calls, posts, transport = simulated
    sdk.extend([(200, data([case(CNJ1)])),
                (200, data([{"id": 1, "data": "2000-01-01"}], BASE + MOVEMENTS + "?cursor=next")),
                (503, {"message": "sensitive fake text"})])
    with transport("test-only") as client:
        result = client.processes.by_cpf(CPF, detail="full", monitor=True)
    assert not result.complete and result.issues[0].status == 503
    assert result.issues[0].process_index == 0
    assert result.records[0].movements[0]["id"] == 1
    assert result.issues[-1].reason == "incomplete_read_no_monitors"
    assert "sensitive fake text" not in result.to_json()
    assert len(calls) == 3 and not posts


def test_search_limit_and_batch_limit_prevent_writes(simulated):
    sdk, _, calls, posts, transport = simulated
    sdk.extend([(200, data([case(CNJ1)], BASE + SEARCH + "?cursor=next")),
                (200, data([case(CNJ1), case(CNJ2)]))])
    with transport("test-only") as client:
        search_limit = client.processes.by_cpf(CPF, monitor=True, limits=Limits(max_requests=1))
        batch_limit = client.processes.by_cpf(CPF, monitor=True, limits=Limits(max_monitors=1))
    assert search_limit.issues[0].reason == "request_limit"
    assert batch_limit.issues[0].reason == "batch_limit_no_monitors"
    assert not posts and len(calls) == 2


def test_explicit_monitor_routes_and_filtered_batch(simulated):
    sdk, remote, _, posts, transport = simulated
    sdk.append((200, data([case(CNJ1), case(CNJ2, category="Cível")])))
    remote.extend([(201, {"id": 1, "termo": CPF}), (201, {"id": 2, "status": "PENDENTE"}),
                   (201, {"id": 3, "status": "PENDENTE"})])
    with transport("test-only") as client:
        assert client.monitors.by_cpf(CPF) == {"id": 1}
        assert client.monitors.by_process(CNJ1)["status"] == "PENDENTE"
        batch = client.processes.by_cpf(CPF, monitor=True, filters=ProcessFilters(
            type_include=("Trabalhista",),
        ))
    assert batch.complete and batch.monitors_attempted == 1
    assert batch.records[0].monitor["id"] == 3
    assert posts == [
        ("/api/v2/monitoramentos/novos-processos", {"termo": CPF}, "Bearer test-only"),
        ("/api/v2/monitoramentos/processos", {"numero": CNJ1}, "Bearer test-only"),
        ("/api/v2/monitoramentos/processos", {"numero": CNJ1}, "Bearer test-only"),
    ]


def test_failed_monitor_not_retried_and_following_writes_skipped(simulated):
    sdk, remote, _, posts, transport = simulated
    sdk.append((200, data([case(CNJ1), case(CNJ2)])))
    remote.extend([(503, {"sensitive": CPF}), (429, {"detail": CPF})])
    with transport("test-only") as client:
        batch = client.processes.by_cpf(CPF, monitor=True)
        assert len(posts) == 1
        with pytest.raises(EscavadorError) as caught:
            client.monitors.by_cpf(CPF)
    assert not batch.complete and batch.monitors_attempted == 1
    assert caught.value.status == 429
    assert CPF not in str(caught.value)
    assert len(posts) == 2


def test_repeated_cursor_and_invalid_input_guard(simulated):
    sdk, _, calls, posts, transport = simulated
    cursor = BASE + SEARCH + "?cursor=duplicate"
    sdk.extend([(200, data([case(CNJ1)], cursor)), (200, data([case(CNJ1)], cursor))])
    with transport("test-only") as client:
        result = client.processes.by_cpf(CPF)
        with pytest.raises(ValueError):
            client.processes.by_cpf("00000000000")
        with pytest.raises(ValueError):
            client.monitors.by_process("invalid")
    assert result.issues[0].reason == "repeated_cursor"
    assert len(result.records) == 1 and len(calls) == 2 and not posts


def test_empty_first_search_page_with_cursor(simulated):
    sdk, _, calls, _, transport = simulated
    sdk.extend([
        (200, data([], BASE + SEARCH + "?cursor=second",
                   envolvido_encontrado={"nome": "Pessoa Fictícia", "quantidade_processos": 1})),
        (200, data([case(CNJ1)])),
    ])
    with transport("test-only") as client:
        result = client.processes.by_cpf(CPF)
    assert result.complete and len(result.records) == 1 and len(calls) == 2


def test_balance_and_sdk_key_isolation(simulated):
    from escavador import api

    sdk, _, calls, _, transport = simulated
    sdk.extend([(200, {"quantidade_creditos": 12}), (200, {"quantidade_creditos": 7})])
    saved = api.__APIKEY__
    with (transport("test-a") as first,
          transport("test-b") as second):
        assert first.balance()["quantidade_creditos"] == 12
        assert second.balance()["quantidade_creditos"] == 7
    assert api.__APIKEY__ == saved
    assert [(c[1], c[4]) for c in calls] == [
        ("/api/v1/quantidade-creditos", "Bearer test-a"),
        ("/api/v1/quantidade-creditos", "Bearer test-b"),
    ]

@pytest.mark.parametrize("route", [SEARCH, MOVEMENTS])
def test_empty_intermediate_pages_keep_continuation(simulated, route):
    sdk, _, calls, posts, transport = simulated
    if route == MOVEMENTS:
        sdk.append((200, data([case(CNJ1)])))
        row = {"id": 7, "data": "2000-01-01"}
    else:
        row = case(CNJ1)
    sdk.extend([(200, data([], BASE + route + "?cursor=first")),
                (200, data([], route + "?cursor=%2B%2F%3D")),
                (200, data([row]))])
    with transport("test-only") as client:
        result = client.processes.by_cpf(CPF, detail="full" if route == MOVEMENTS else "header")
    assert result.complete and len(result.records) == 1 and not posts
    if route == MOVEMENTS:
        assert result.records[0].movements[0]["id"] == 7
    assert [c[2] for c in calls[-2:]] == ["cursor=first", "cursor=%2B%2F%3D"]


def test_read_timeout_is_bounded_and_no_monitor_starts(simulated):
    sdk, _, calls, posts, transport = simulated
    sdk.extend([(200, data([case(CNJ1)], BASE + SEARCH + "?cursor=second")), (None, None)])
    with transport("test-only", timeout=1.25) as client:
        result = client.processes.by_cpf(CPF, monitor=True)
    assert len(result.records) == 1 and not result.complete and not posts
    assert all(call[5]["read"] == 1.25 for call in calls)
    assert result.issues[0].reason == "provider_error"
    assert "sensitive fixture" not in result.to_json()


@pytest.mark.parametrize("next_link", [
    "https://invalid.example/api/v2/envolvido/processos?cursor=wrong",
    "/api/v2/other?cursor=wrong",
])
def test_wrong_cursor_does_not_trigger_http_request(simulated, next_link):
    sdk, _, calls, posts, transport = simulated
    sdk.append((200, data([case(CNJ1)], next_link)))
    with transport("test-only") as client:
        result = client.processes.by_cpf(CPF, monitor=True)
    assert not result.complete and len(calls) == 1 and not posts
