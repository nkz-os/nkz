"""An id is one path segment: every client method must address exactly that id."""

import inspect
from types import SimpleNamespace
from urllib.parse import unquote

import httpx
import pytest
import requests

from nkz_platform_sdk.orion import OrionClient, SyncOrionClient
from nkz_platform_sdk.timescale import TimescaleClient

ENTITY = "urn:ngsi-ld:Alert:acme:m"
SUBSCRIPTION = "urn:ngsi-ld:Subscription:acme:m"
ATTRS = {"name": {"type": "Property", "value": "x"}}
CALLS = [
    ("get_entity", ENTITY, (), "entities", ""),
    ("delete_entity", ENTITY, (), "entities", ""),
    ("update_entity_attrs", ENTITY, (ATTRS,), "entities", "/attrs"),
    ("append_entity_attrs", ENTITY, (ATTRS,), "entities", "/attrs"),
    ("delete_entity_attr", ENTITY, ("name",), "entities", "/attrs/name"),
    ("get_subscription", SUBSCRIPTION, (), "subscriptions", ""),
    ("update_subscription", SUBSCRIPTION, ({"description": "x"},), "subscriptions", ""),
    ("delete_subscription", SUBSCRIPTION, (), "subscriptions", ""),
]


async def sent_path(cls, method, *args):
    """The raw path on the wire, without the query string."""
    sent = []
    client = cls("acme", base_url="http://broker")
    if cls is OrionClient:
        await client.close()

        def answer(request):
            sent.append(request.url)
            return httpx.Response(200, json={})

        client._client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    else:

        class Adapter(requests.adapters.BaseAdapter):
            def send(self, request, **_):
                sent.append(httpx.URL(request.url))
                response = requests.Response()
                response.status_code, response._content, response.request = 200, b"{}", request
                response.raw = SimpleNamespace(release_conn=lambda: None)
                return response

            def close(self):
                pass

        client._session.mount("http://", Adapter())
    result = getattr(client, method)(*args)
    if inspect.isawaitable(result):
        await result
    closed = client.close()
    if inspect.isawaitable(closed):
        await closed
    assert len(sent) == 1
    assert not sent[0].fragment
    return sent[0].raw_path.decode()


@pytest.mark.asyncio
@pytest.mark.parametrize("cls", [OrionClient, SyncOrionClient])
@pytest.mark.parametrize("method,base,args,kind,tail", CALLS)
@pytest.mark.parametrize("suffix", ["#x", "?x", "/x", "/../x", "%x", "%23x", " x", "ñx"])
async def test_the_whole_id_is_one_segment(cls, method, base, args, kind, tail, suffix):
    path = await sent_path(cls, method, base + suffix, *args)
    root = f"/ngsi-ld/v1/{kind}/"
    assert path.startswith(root) and path.endswith(tail)
    segment = path[len(root):len(path) - len(tail)]
    assert "/" not in segment and "?" not in segment
    assert unquote(segment) == base + suffix


@pytest.mark.asyncio
@pytest.mark.parametrize("cls", [OrionClient, SyncOrionClient])
@pytest.mark.parametrize("method,base,args,kind,tail", CALLS)
@pytest.mark.parametrize("suffix", ["", ":2026-01-01T00:00:00Z", "-a_b.c~d", "+1", "@x,y;z=1"])
async def test_a_usual_id_is_sent_unchanged(cls, method, base, args, kind, tail, suffix):
    path = await sent_path(cls, method, base + suffix, *args)
    assert path == f"/ngsi-ld/v1/{kind}/{base}{suffix}{tail}"


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix,sent", [("", ""), ("#x", "%23x"), ("?x", "%3Fx"), ("%23x", "%2523x"), ("/x", "%2Fx")])
async def test_a_timeseries_id_is_one_segment(suffix, sent):
    paths = []

    def answer(request):
        paths.append(request.url.raw_path.decode().split("?")[0])
        return httpx.Response(500)

    client = TimescaleClient("acme", base_url="http://reader")
    await client.close()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    with pytest.raises(httpx.HTTPStatusError):
        await client.query(ENTITY + suffix, "name", since="2026-01-01T00:00:00Z")
    await client.close()
    assert paths == [f"/api/timeseries/v2/entities/{ENTITY}{sent}/data"]
