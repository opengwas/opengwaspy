import math
from typing import Any

import httpx
import pytest
import respx

from opengwaspy.client import Client
from opengwaspy.errors import LDRefusal, ProtocolError, error_from_response
from opengwaspy.ld import (
    ld_clump,
    ld_matrix,
    ld_proxies,
    ld_reflookup,
    ld_region,
    ld_stores,
    resource,
)
from tests.fakes import JobServer, fake_client

BASE = "http://api.test"
STORE_META = {
    "store": "eur",
    "ancestry": "EUR",
    "t_far": 0.03,
    "near_bp": 3_000_000,
    "far_bp": 10_000_000,
}


@pytest.fixture
def client() -> Client:
    return fake_client(BASE)


def answer(endpoint: str, body: dict[str, Any]) -> list[dict[str, Any]]:
    if endpoint.endswith(("matrix", "region")):
        alids = body.get("variants", ["1:1:A:G", "1:2:C:T"])
        held = [a for a in alids if not a.startswith("9:")]
        n = len(held)
        return [
            {
                "cpra": a,
                "ref": "A",
                "alt": "G",
                "r": [1.0 if i == j else (None if i + j == 1 else 0.5) for j in range(n)],
            }
            for i, a in enumerate(held)
        ]
    if endpoint.endswith("proxies"):
        return [
            {"query": a, "proxy": "p", "r": 0.9, "r2": 0.81, "distance": 5}
            for a in body["variants"]
        ]
    if endpoint.endswith("reflookup"):
        return [{"cpra": a, "present": not a.startswith("9:")} for a in body["variants"]]
    return [
        {"cpra": a, "lead": body["variants"][0], "r": 1.0, "score": s}
        for a, s in zip(body["variants"], body["scores"], strict=True)
    ]


def meta(endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
    absent = [a for a in body.get("variants", []) if a.startswith("9:")]
    chosen = "ancestry_default" if "ancestry" in body else "user"
    not_held = ["9"] if absent else []
    return {**STORE_META, "absent": absent, "chosen": chosen, "chromosomes_not_held": not_held}


@respx.mock
def test_matrix_is_square_with_nan_for_unheld_pairs(client: Client) -> None:
    server = JobServer(BASE, answer, metadata=meta)
    m = ld_matrix(["1:1:A:G", "1:2:C:T", "9:9:A:C"], ld="eur", client=client)
    assert server.bodies[0][1] == {"ancestry": "EUR", "variants": ["1:1:A:G", "1:2:C:T", "9:9:A:C"]}
    assert list(m.index) == ["1:1:A:G", "1:2:C:T"] and list(m.columns) == ["1:1:A:G", "1:2:C:T"]
    assert m.loc["1:1:A:G", "1:1:A:G"] == 1.0 and math.isnan(m.to_numpy()[0, 1])
    assert m.attrs["absent"] == ["9:9:A:C"]
    assert m.attrs["t_far"] == 0.03 and m.attrs["store"] == "eur"
    assert m.attrs["variants"][0] == {"cpra": "1:1:A:G", "ref": "A", "alt": "G"}
    assert m.index.name == "cpra" and m.attrs["chosen"] == "ancestry_default"
    assert m.attrs["chromosomes_not_held"] == ["9"]


@respx.mock
def test_matrix_fill_store_and_limits(client: Client) -> None:
    server = JobServer(BASE, answer, metadata=meta, limits={"ld_matrix_variants": 2})
    ld_matrix(["1:1:A:G", "1:2:C:T"], ld="s1", fill=0.0, client=client)
    assert server.bodies[0][1] == {"store": "s1", "variants": ["1:1:A:G", "1:2:C:T"], "fill": 0.0}
    with pytest.raises(ValueError, match="at most 2 variants"):
        ld_matrix(["1:1:A:G", "1:2:C:T", "1:3:A:T"], ld="EUR", client=client)
    with pytest.raises(ValueError, match="distinct; repeated: 1:1:A:G"):
        ld_matrix(["1:1:A:G", "1:1:A:G"], ld="EUR", client=client)


@pytest.mark.parametrize(
    ("ld", "fields"),
    [
        ("EUR", {"ancestry": "EUR"}),
        ("afr", {"ancestry": "AFR"}),
        ("OGL-00006", {"store": "OGL-00006"}),
        ("panukb-EUR-X-k15-cpra", {"store": "panukb-EUR-X-k15-cpra"}),
    ],
)
def test_ld_names_an_ancestry_or_a_resource(ld: str, fields: dict[str, str]) -> None:
    assert resource(ld) == fields


@pytest.mark.parametrize("ld", ["", "  ", None])
def test_ld_is_required(client: Client, ld: Any) -> None:
    with pytest.raises(ValueError, match="name an LD resource with ld="):
        ld_reflookup("1:1:A:G", ld=ld, client=client)


@respx.mock
def test_empty_matrix_and_malformed_rows(client: Client) -> None:
    JobServer(
        BASE,
        lambda e, b: [] if b["variants"] == ["9:9:A:C"] else [{"cpra": "1:1:A:G", "r": [1.0, 0.2]}],
        metadata=meta,
    )
    empty = ld_matrix(["9:9:A:C"], ld="EUR", client=client)
    assert empty.empty and empty.attrs["absent"] == ["9:9:A:C"]
    with pytest.raises(ProtocolError, match="not square"):
        ld_matrix(["1:1:A:G"], ld="EUR", client=client)


@respx.mock
def test_region(client: Client) -> None:
    server = JobServer(BASE, answer, metadata=meta)
    m = ld_region("chr10", 100, 50, ld="EUR", client=client)
    assert server.bodies[0][1] == {
        "ancestry": "EUR",
        "chromosome": "10",
        "centre": 100,
        "radius": 50,
    }
    assert m.shape == (2, 2)
    with pytest.raises(ValueError):
        ld_region(10, 0, 5, ld="EUR", client=client)


@respx.mock
def test_clump(client: Client) -> None:
    server = JobServer(BASE, answer, metadata=meta)
    frame = ld_clump(["1:1:A:G", "1:2:C:T"], [5.0, 3.0], r2=0.1, kb=1000, ld="EUR", client=client)
    assert server.bodies[0][1] == {
        "ancestry": "EUR",
        "variants": ["1:1:A:G", "1:2:C:T"],
        "scores": [5.0, 3.0],
        "r2": 0.1,
        "kb": 1000,
    }
    assert list(frame["lead"]) == ["1:1:A:G", "1:1:A:G"]


@pytest.mark.parametrize(
    ("scores", "msg"),
    [
        ([1.0], "one score per variant"),
        ([1.0, -1.0], "not negative"),
        ([1.0, float("nan")], "finite"),
    ],
)
def test_clump_validation(client: Client, scores: list[float], msg: str) -> None:
    with pytest.raises(ValueError, match=msg):
        ld_clump(["1:1:A:G", "1:2:C:T"], scores, r2=0.1, kb=10, ld="EUR", client=client)


@respx.mock
def test_clump_cap(client: Client) -> None:
    JobServer(BASE, answer, limits={"ld_clump_variants": 1})
    with pytest.raises(ValueError, match="at most 1 variants"):
        ld_clump(["1:1:A:G", "1:2:C:T"], [1, 2], r2=0.1, kb=10, ld="EUR", client=client)


@respx.mock
def test_proxies_and_reflookup_chunk_and_merge_absent(client: Client) -> None:
    server = JobServer(
        BASE, answer, metadata=meta, limits={"ld_proxies_variants": 2, "ld_reflookup_variants": 2}
    )
    alids = ["1:1:A:G", "9:9:A:C", "1:3:A:T", "9:8:A:C"]
    proxies = ld_proxies(alids, ld="EUR", client=client)
    assert [b["variants"] for _, b in server.bodies] == [alids[:2], alids[2:]]
    assert server.bodies[0][1]["r2"] == 0.8 and "kb" not in server.bodies[0][1]
    assert proxies.attrs["absent"] == ["9:9:A:C", "9:8:A:C"]
    assert proxies.attrs["chromosomes_not_held"] == ["9"]
    ld_proxies(alids[:1], ld="EUR", kb=500, client=client)
    assert server.bodies[-1][1]["kb"] == 500
    ref = ld_reflookup(alids, ld="EUR", client=client)
    assert list(ref["present"]) == [True, False, True, False]


@respx.mock
def test_stores(client: Client) -> None:
    respx.get(f"{BASE}/api/ld/stores").mock(
        side_effect=[
            httpx.Response(200, json={"stores": [STORE_META]}),
            httpx.Response(200, json={"x": 1}),
        ]
    )
    assert list(ld_stores(client=client)["ancestry"]) == ["EUR"]
    with pytest.raises(ProtocolError):
        ld_stores(client=client)


def test_refusal_says_what_is_answerable() -> None:
    body = {
        "error": "ld_refusal",
        "message": "r2=0.001 is below t_far",
        "reason": "threshold_below_t_far",
        **STORE_META,
    }
    error = error_from_response(
        httpx.Response(422, json=body, request=httpx.Request("POST", "http://x/"))
    )
    assert isinstance(error, LDRefusal)
    assert "answers r2 >= 0.03 with kb up to 10,000, or any r2 with kb up to 3,000" in str(error)
    bare = error_from_response(
        httpx.Response(
            422,
            json={"error": "ld_refusal", "message": "m"},
            request=httpx.Request("POST", "http://x/"),
        )
    )
    assert isinstance(bare, LDRefusal) and bare.answerable is None


def test_refusal_names_t_partner_and_the_chromosome() -> None:
    body = {
        "error": "ld_refusal",
        "message": "r2=0.005 is below t_partner",
        "reason": "threshold_below_t_partner",
        **STORE_META,
        "t_partner": 0.01,
        "chromosome": "Y",
    }
    error = error_from_response(
        httpx.Response(422, json=body, request=httpx.Request("POST", "http://x/"))
    )
    assert isinstance(error, LDRefusal)
    assert (error.reason, error.t_partner, error.chromosome) == (
        "threshold_below_t_partner",
        0.01,
        "Y",
    )
    assert "or r2 >= 0.01 with kb up to 3,000" in str(error)


def test_refusal_from_a_store_whose_t_partner_is_its_t_far() -> None:
    body = {
        "error": "ld_refusal",
        "message": "a 10,000,000 bp window reaches past 8,032,456 bp",
        "reason": "window_over_far",
        **STORE_META,
        "t_far": 0.001,
        "t_partner": 0.001,
        "far_bp": 8_032_456,
    }
    error = error_from_response(
        httpx.Response(422, json=body, request=httpx.Request("POST", "http://x/"))
    )
    assert str(error).endswith("This store answers r2 >= 0.001 with kb up to 8,032")
