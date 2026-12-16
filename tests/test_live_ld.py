"""Live LD queries against the LD Resource Registry."""

from collections.abc import Iterator

import pytest

from opengwaspy import Client, LDRefusal
from opengwaspy.errors import JobFailed
from opengwaspy.ld import ld_clump, ld_matrix, ld_proxies, ld_reflookup, ld_region, ld_stores
from tests.conftest import LiveAPI

pytestmark = pytest.mark.live

SIGNAL = ["10:59707424:G:T", "10:59709780:T:C", "10:59709332:C:T"]


@pytest.fixture
def client(live_api: LiveAPI) -> Iterator[Client]:
    with Client(live_api.url, token=live_api.token) as client:
        yield client


def test_stores(client: Client) -> None:
    stores = ld_stores(client=client)
    assert {"EUR", "AFR"} <= set(stores["ancestry"])
    eur = stores[(stores["ancestry"] == "EUR") & stores["default"]]
    assert list(eur["ld_id"]) == ["OGL-00006"]  # Pan-UKB EUR


def test_matrix_and_absent(client: Client) -> None:
    m = ld_matrix([*SIGNAL, "1:1:A:G"], ld="EUR", client=client)
    assert m.shape == (3, 3)
    assert m.index.name == "cpra"
    assert m.loc[SIGNAL[0], SIGNAL[1]] == pytest.approx(0.995, abs=0.01)  # signed for each ALT
    assert m.attrs["absent"] == ["1:1:A:G"]
    assert m.attrs["chosen"] == "ancestry_default" and m.attrs["store"].startswith("panukb-EUR")


def test_a_named_resource_and_reversed_alleles(client: Client) -> None:
    m = ld_matrix(SIGNAL, ld="OGL-00001", client=client)
    assert m.attrs["chosen"] == "user" and m.attrs["store"] == "hgdp1kgp-v2-EUR-k10"
    with pytest.raises(JobFailed, match="REF and ALT reversed"):
        ld_matrix(["10:59709780:C:T"], ld="EUR", client=client)


def test_region(client: Client) -> None:
    m = ld_region(10, 59_707_424, 500, ld="EUR", client=client)
    assert SIGNAL[0] in m.index and m.shape[0] == m.shape[1]


def test_clump_proxies_reflookup(client: Client) -> None:
    clumped = ld_clump(SIGNAL, [24.6, 24.5, 24.5], r2=0.1, kb=1000, ld="EUR", client=client)
    assert set(clumped["lead"]) == {SIGNAL[0]}
    proxies = ld_proxies(SIGNAL[0], kb=100, ld="EUR", client=client)
    assert (proxies["r2"] >= 0.8).all() and SIGNAL[2] in set(proxies["proxy"])
    reach = ld_proxies(SIGNAL[0], ld="EUR", client=client)
    assert (reach.attrs["kb_source"], reach.attrs["kb"]) == ("default", 8032.456)
    ref = ld_reflookup([SIGNAL[0], "1:1:A:G"], ld="EUR", client=client)
    assert list(ref["present"]) == [True, False]


def test_ieugwasr_default_clump_is_refused(client: Client) -> None:
    with pytest.raises(LDRefusal, match="kb up to 8,032") as info:
        ld_clump(SIGNAL[:1], [3.0], r2=0.001, kb=10_000, ld="EUR", client=client)
    assert info.value.reason == "window_over_far"
    with pytest.raises(LDRefusal, match=r"r2 >= 0\.01 with kb up to 3,000") as info:
        ld_clump(SIGNAL[:1], [3.0], r2=0.001, kb=10_000, ld="hgdp1kgp-v2-EUR-k10", client=client)
    assert info.value.reason == "threshold_below_t_far"
