"""Linkage disequilibrium (LD) from the Data API's LD resources.

The API serves the LD resources of the **LD Resource Registry**: LD Stores,
such as Pan-UKB EUR (``panukb-EUR-k15``), and Genotype Stores, such as the five
HGDP+1kGP panels (``hgdp1kgp-v2-<ancestry>-k10``), which compute r per query.
:func:`ld_stores` lists them. Name one with ``ld``:

* an ``OGL-`` id (``OGL-00001``) or a registry label (``panukb-EUR-k15``):
  that resource;
* an ancestry code (``EUR``, ``AFR``, ``AMR``, ``EAS``, ``SAS``): that
  ancestry's default resource, as the registry marks it (Pan-UKB EUR for EUR).

Variants are **CPRAs** (``chromosome:position:REF:ALT`` on GRCh38), and r is
signed for each variant's ALT. LD requests take no rsIDs: find a variant's
CPRAs with :func:`~opengwaspy.variants_rsid`.

**What a resource holds.** Within ``near_bp`` (3 Mb) of a variant, every r is
held (a clump or proxies may ask for r² down to ``t_partner``). From there to
``far_bp`` only r² ≥ ``t_far`` is held, and nothing beyond. ``t_far`` and
``far_bp`` differ between resources: Pan-UKB EUR reaches 8,032,456 bp, the
Genotype Stores 10 Mb, and a Genotype Store's Y and MT have their own
``t_far`` (``t_far_by_chromosome``). A pair a resource does not hold is missing
(``NaN``), never 0, unless you pass ``fill``. A request it cannot answer
exactly is refused with :class:`~opengwaspy.LDRefusal`, which says what it can
answer instead; nothing is clipped or retried elsewhere.

Every result's ``attrs`` name the resource used (``store``) and how it was
chosen (``chosen``: ``user`` for a name or id, ``ancestry_default`` for an
ancestry).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from opengwaspy._common import as_list, chunks, drop_none, run
from opengwaspy.client import Client, get_client
from opengwaspy.errors import ProtocolError
from opengwaspy.source import Source, require_api
from opengwaspy.transport import json_body

if TYPE_CHECKING:
    from opengwaspy.local import LocalSource

__all__ = ["ld_clump", "ld_matrix", "ld_proxies", "ld_reflookup", "ld_region", "ld_stores"]

#: An ancestry code, sent as ``ancestry``; anything else names a resource (``store``).
_ANCESTRY = re.compile(r"^[A-Za-z]{3}$")

#: Metadata every LD job reports about the resource it read.
_RESOURCE_KEYS = (
    "store",
    "ld_id",
    "chosen",
    "ancestry",
    "t_far",
    "t_partner",
    "near_bp",
    "far_bp",
    "fill",
    "kb",
    "kb_source",
    "r2",
)


def resource(ld: str) -> dict[str, str]:
    """The request fields naming an LD resource: ``ancestry`` or ``store``.

    A three-letter code is an ancestry, which the API resolves to that
    ancestry's default; anything else (an ``OGL-`` id or a registry label) is
    sent as ``store``. Nothing is resolved here: the API refuses an unknown
    name, or an ancestry with several resources and no default.
    """
    if not isinstance(ld, str) or not ld.strip():
        raise ValueError(
            "name an LD resource with ld=: an OGL id (OGL-00001), a label from "
            "ld_stores(), or an ancestry code such as EUR"
        )
    name = ld.strip()
    return {"ancestry": name.upper()} if _ANCESTRY.match(name) else {"store": name}


def _variants(variants: str | Iterable[str], *, distinct: bool) -> list[str]:
    values = as_list(variants, "variants") or []
    if distinct and len(set(values)) != len(values):
        dupes = sorted(v for v, n in Counter(values).items() if n > 1)
        raise ValueError(f"variants must be distinct; repeated: {', '.join(dupes[:5])}")
    return values


def _square(frame: pd.DataFrame) -> pd.DataFrame:
    """Rows of a variant and ``r`` (a list) as a square matrix of r, NaN where not held."""
    attrs = dict(frame.attrs)
    if frame.empty:
        square: pd.DataFrame = pd.DataFrame()
    else:
        # A Local Source on a format-0.3 LD Store still names variants by ALID (#138).
        key = "cpra" if "cpra" in frame.columns else "alid"
        names = list(frame[key])
        values = np.array(
            [[np.nan if r is None else float(r) for r in row] for row in frame["r"]], dtype=float
        )
        if values.shape != (len(names), len(names)):
            raise ProtocolError(f"LD matrix rows are not square: {values.shape}")
        square = pd.DataFrame(values, index=pd.Index(names, name=key), columns=names)
    attrs["variants"] = frame.drop(columns=["r"], errors="ignore").to_dict("records")
    square.attrs.update(attrs)
    return square


def _lift_metadata(
    frame: pd.DataFrame, keys: Sequence[str] = ("absent", "chromosomes_not_held")
) -> pd.DataFrame:
    per_job = frame.attrs.get("metadata_by_job") or [frame.attrs.get("metadata") or {}]
    first = per_job[0] if per_job else {}
    for key in _RESOURCE_KEYS:
        if key in first:
            frame.attrs[key] = first[key]
    for key in keys:
        merged: list[Any] = []
        for meta in per_job:
            for value in meta.get(key) or []:
                if key == "absent" or value not in merged:
                    merged.append(value)
        frame.attrs[key] = merged
    return frame


def ld_stores(*, client: Client | LocalSource | None = None) -> pd.DataFrame:
    """The LD resources served: the LD Resource Registry's routed rows.

    Each row has ``store`` (the label), ``ld_id`` (``OGL-NNNNN``), ``kind``
    (``ld_store`` or ``genotype_store``), ``default`` (its ancestry's default),
    ``ancestry``, ``panel``, ``n``, ``k``, ``t_far``, ``t_far_by_chromosome``,
    ``t_partner``, ``near_bp``, ``far_bp``, ``chromosomes``,
    ``restricted_chromosomes``, ``licence``, ``format_version`` and ``ready``,
    as far as the API reports them.

    Args:
        client: The client to use, or a Local Source (its open LD Stores, with
            their ``path``); defaults to :func:`~opengwaspy.get_client`.
    """
    source = client or get_client()
    if getattr(source, "is_local", False):
        listing: pd.DataFrame = pd.DataFrame.from_records(source.ld_listing())  # type: ignore[union-attr]
        return listing
    client = require_api(source, "opengwaspy.ld_stores")
    body = json_body(client.transport.get("api/ld/stores"))
    stores = body.get("stores") if isinstance(body, dict) else None
    if not isinstance(stores, list):
        raise ProtocolError("/api/ld/stores did not return a list of stores")
    frame: pd.DataFrame = pd.DataFrame.from_records(stores)
    return frame


def ld_matrix(
    variants: str | Iterable[str],
    *,
    ld: str,
    fill: float | None = None,
    client: Source | None = None,
) -> pd.DataFrame:
    """The LD (r, signed for each variant's ALT) between every pair of some variants.

    Args:
        variants: Up to 500 distinct CPRAs. The matrix is never split across
            jobs, because the pairs between the parts would be missing.
        ld: The LD resource: an ``OGL-`` id, a label from :func:`ld_stores`, or
            an ancestry code for that ancestry's default (see the module notes).
        fill: A number to give pairs the resource does not hold, instead of NaN.
        client: The client to use, or a Local Source with LD Stores
            (:func:`~opengwaspy.local`); defaults to :func:`~opengwaspy.get_client`.

    Returns:
        A square DataFrame of r, indexed and labelled by CPRA in the order
        given, for the variants the resource holds. ``attrs["absent"]`` lists
        CPRAs it does not hold, ``attrs["chromosomes_not_held"]`` chromosomes it
        holds none of, and ``attrs["variants"]`` each variant's ``ref`` and
        ``alt``.
    """
    client = client or get_client()
    values = _variants(variants, distinct=True)
    cap = client.limits.ld_matrix_variants
    if len(values) > cap:
        raise ValueError(f"an LD matrix takes at most {cap} variants; got {len(values)}")
    body = drop_none({**resource(ld), "variants": values, "fill": fill})
    return _square(_lift_metadata(run(client, "api/ld/matrix", [body])))


def ld_region(
    chromosome: str | int,
    centre: int,
    radius: int,
    *,
    ld: str,
    fill: float | None = None,
    client: Source | None = None,
) -> pd.DataFrame:
    """The LD matrix of every variant the resource holds within ``radius`` of ``centre``.

    Args:
        chromosome: Chromosome name.
        centre: Centre position (GRCh38).
        radius: Distance either side, in base pairs, at most ``far_bp / 2``. A
            region of more than 2,000 variants fails (``result_too_large``);
            narrow it.
        ld: The LD resource: an ``OGL-`` id, a label, or an ancestry code.
        fill: A number to give pairs the resource does not hold, instead of NaN.
        client: The client to use, or a Local Source with LD Stores
            (:func:`~opengwaspy.local`); defaults to :func:`~opengwaspy.get_client`.

    Returns:
        A square DataFrame of r, as :func:`ld_matrix` returns, in genome order.
    """
    client = client or get_client()
    if centre < 1 or radius < 0:
        raise ValueError("centre must be positive and radius not negative")
    body = drop_none(
        {
            **resource(ld),
            "chromosome": str(chromosome).removeprefix("chr"),
            "centre": centre,
            "radius": radius,
            "fill": fill,
        }
    )
    return _square(_lift_metadata(run(client, "api/ld/region", [body])))


def ld_clump(
    variants: str | Iterable[str],
    scores: Iterable[float],
    *,
    r2: float,
    kb: float,
    ld: str,
    client: Source | None = None,
) -> pd.DataFrame:
    """Clump variants: keep the strongest of each group of variants in LD.

    Greedily, the highest-scoring variant becomes a lead, and every variant
    within ``kb`` with r² > ``r2`` joins its clump (plink2's rule).

    ``r2`` and ``kb`` are required: the API has no defaults for a clump. Not
    every setting is answerable: ``r2`` below the resource's ``t_far`` with
    ``kb`` beyond ``near_bp``, ``r2`` below ``t_partner`` within it, or ``kb``
    beyond ``far_bp`` is refused with :class:`~opengwaspy.LDRefusal`.
    ieugwaspy's default (r² 0.001 within 10,000 kb) is refused on every served
    resource: on Pan-UKB EUR as ``window_over_far`` (its reach is 8,032,456 bp).

    Args:
        variants: Distinct CPRAs. Never split across jobs.
        scores: One score per variant, finite and ≥ 0, higher meaning
            stronger, such as absolute z or -log10(p).
        r2: The r² threshold for joining a clump.
        kb: The window, in kilobases.
        ld: The LD resource: an ``OGL-`` id, a label, or an ancestry code.
        client: The client to use, or a Local Source with LD Stores
            (:func:`~opengwaspy.local`); defaults to :func:`~opengwaspy.get_client`.

    Returns:
        One row per variant the resource holds, in the order given: ``cpra``,
        ``chromosome``, ``position``, ``score``, ``lead`` (its clump's lead), and
        ``r`` with the lead (1 for a lead). ``frame[frame.cpra == frame.lead]``
        are the leads. ``attrs["absent"]`` lists CPRAs the resource does not
        hold: they belong to no clump.
    """
    client = client or get_client()
    values = _variants(variants, distinct=True)
    score_list = [float(s) for s in scores]
    if len(score_list) != len(values):
        raise ValueError(
            f"need one score per variant: {len(values)} variants, {len(score_list)} scores"
        )
    if any(not np.isfinite(s) or s < 0 for s in score_list):
        raise ValueError("scores must be finite and not negative")
    cap = client.limits.ld_clump_variants
    if len(values) > cap:
        raise ValueError(f"a clump takes at most {cap:,} variants; got {len(values):,}")
    body = {**resource(ld), "variants": values, "scores": score_list, "r2": r2, "kb": kb}
    return _lift_metadata(run(client, "api/ld/clump", [body]))


def ld_proxies(
    variants: str | Iterable[str],
    *,
    ld: str,
    r2: float = 0.8,
    kb: float | None = None,
    client: Source | None = None,
) -> pd.DataFrame:
    """Proxies of variants: other variants in LD with them.

    Args:
        variants: CPRAs, split into jobs of up to 1,000.
        ld: The LD resource: an ``OGL-`` id, a label, or an ancestry code.
        r2: Least r² for a proxy.
        kb: The window, in kilobases. ``None`` (the default) is the resource's
            own reach: 10,000 kb or its ``far_bp``, whichever is less. A ``kb``
            past ``far_bp`` is refused, never clipped.
        client: The client to use, or a Local Source with LD Stores
            (:func:`~opengwaspy.local`); defaults to :func:`~opengwaspy.get_client`.

    Returns:
        One row per proxy: ``query``, ``proxy``, ``r``, ``r2`` and ``distance``.
        ``attrs["absent"]`` lists CPRAs the resource does not hold, and
        ``attrs["kb"]`` and ``attrs["kb_source"]`` (``default`` or ``user``) the
        window that ran.
    """
    client = client or get_client()
    values = _variants(variants, distinct=True)
    selection = resource(ld)
    bodies = [
        drop_none({**selection, "variants": group, "r2": r2, "kb": kb})
        for group in chunks(values, client.limits.ld_proxies_variants)
    ]
    return _lift_metadata(run(client, "api/ld/proxies", bodies))


def ld_reflookup(
    variants: str | Iterable[str],
    *,
    ld: str,
    client: Source | None = None,
) -> pd.DataFrame:
    """Whether the LD resource holds each variant.

    Args:
        variants: CPRAs, split into jobs of up to 10,000.
        ld: The LD resource: an ``OGL-`` id, a label, or an ancestry code.
        client: The client to use, or a Local Source with LD Stores
            (:func:`~opengwaspy.local`); defaults to :func:`~opengwaspy.get_client`.

    Returns:
        One row per variant, in order: ``cpra`` and ``present``.
    """
    client = client or get_client()
    values = _variants(variants, distinct=True)
    selection = resource(ld)
    bodies = [
        {**selection, "variants": group}
        for group in chunks(values, client.limits.ld_reflookup_variants)
    ]
    return _lift_metadata(run(client, "api/ld/reflookup", bodies))
