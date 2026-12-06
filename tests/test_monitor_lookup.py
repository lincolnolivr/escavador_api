"""Synthetic contract tests for explicit reconciliation (no live writes or reads)."""
import httpx
import pytest

from escavador_toolkit import EscavadorClient, EscavadorError, Limits
from test_client import CNJ1, CNJ2, CPF

CASE = "/api/v2/monitoramentos/processos"
TERM = "/api/v2/monitoramentos/novos-processos"


def page(rows, next_link=None):
    return {"items": rows, "links": {"next": next_link}}


@pytest.fixture
def simulated_lookup():
    get_calls, post_calls, replies = [], [], []

    def mock_get(request):
        assert request.method == "GET"
        assert request.url.scheme == "https" and request.url.host == "api.escavador.com"
        get_calls.append((request.url.path, request.url.query))
        status, payload = replies.pop(0)
        return httpx.Response(status, json=payload)

    def ambiguous_post(request):
        assert request.method == "POST"
        post_calls.append(request.url.path)
        raise httpx.ReadTimeout("synthetic ambiguous submission", request=request)

    def client():
        return EscavadorClient("fake-token", read_transport=httpx.MockTransport(mock_get),
                               monitor_transport=httpx.MockTransport(ambiguous_post))

    return client, get_calls, post_calls, replies


@pytest.mark.parametrize(("kind", "path", "target", "other", "field"), [
    ("by_process", CASE, CNJ1, CNJ2, "numero"),
    ("by_cpf", TERM, CPF, "Unrelated term", "termo"),
])
def test_ambiguous_submission_then_page_two_match(simulated_lookup, kind, path, target, other, field):
    client, gets, posts, replies = simulated_lookup
    replies.extend([
        (200, page([{field: other, "id": 17}], f"http://api.escavador.com{path}?page=2")),
        (200, page([{field: target, "id": 19}])),
    ])
    with client() as api:
        with pytest.raises(EscavadorError):
            getattr(api.monitors, kind)(target)
        result = getattr(api.monitors, f"find_{kind}")(target)
    assert result.status == "found" and result.matching_ids == (19,)
    assert result.requests_attempted == 2 and not result.issues
    assert gets == [(path, b""), (path, b"page=2")] and posts == [path]
    assert target not in repr(result)


@pytest.mark.parametrize(("replies", "limit", "status", "ids", "reason", "http"), [
    ([(200, page([]))], 1, "not_found", (), None, None),
    ([(200, page([{"numero": CNJ1, "id": 10}, {"numero": CNJ1, "id": 11}]))],
     2, "multiple_matches", (10, 11), None, None),
    ([(200, page([{"numero": CNJ1, "id": 10}], CASE + "?page=2"))],
     1, "incomplete", (10,), "request_limit", None),
    ([(200, page([{"numero": CNJ1, "id": 10}], CASE + "?page=2")), (402, {"error": "redacted"})],
     2, "incomplete", (10,), "provider_error", 402),
    ([(200, page([{"numero": CNJ1, "id": 10}], "https://invalid.example" + CASE + "?page=2"))],
     2, "incomplete", (10,), "provider_error", None),
    ([(200, page([{"numero": CNJ1, "id": 10}], CASE + "?page=2&other=1"))],
     2, "incomplete", (10,), "provider_error", None),
])
def test_unresolved_lookup_outcomes(simulated_lookup, replies, limit, status, ids, reason, http):
    client, _, posts, queued = simulated_lookup
    queued.extend(replies)
    with client() as api:
        result = api.monitors.find_by_process(CNJ1, limits=Limits(max_requests=limit))
    assert result.status == status and result.matching_ids == ids and not posts
    if reason:
        assert len(result.issues) == 1
        assert (result.issues[0].reason, result.issues[0].status) == (reason, http)
    else:
        assert not result.issues
