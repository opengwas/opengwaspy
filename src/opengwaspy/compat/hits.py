"""ieugwaspy's ``tophits`` and ``phewas``, honoured on the Data API or refused."""

from __future__ import annotations

import math
import warnings
from collections.abc import Iterable
from typing import Any

import pandas as pd

import opengwaspy as og
from opengwaspy.compat._columns import ieugwas_columns
from opengwaspy.compat._ids import resolve
from opengwaspy.errors import UnsupportedOptionError

__all__ = ["clump_settings_answerable", "tophits"]

#: Most leads per analysis, when clumping: the API's largest top-hits limit.
CLUMP_LEADS = 10_000


def _store(pop: str) -> dict[str, Any]:
    stores = og.ld_stores()
    match = stores[stores["ancestry"].str.upper() == pop.upper()]
    if match.empty:
        served = ", ".join(sorted(set(stores["ancestry"])))
        raise UnsupportedOptionError(f"pop={pop!r} has no LD store; choose one of {served}")
    # The ancestry's default resource, as the API chooses for ancestry= (Pan-UKB for EUR).
    if len(match) > 1 and "default" in match.columns:
        default = match[match["default"].fillna(False).astype(bool)]
        if len(default) == 1:
            match = default
    store: dict[str, Any] = match.iloc[0].to_dict()
    return store


def clump_settings_answerable(r2: float, kb: float, store: dict[str, Any]) -> bool:
    """Whether an LD store can clump exactly at ``r2`` within ``kb``.

    The store holds every r² ≥ ``t_partner`` within ``near_bp``, and only
    r² ≥ ``t_far`` from there up to ``far_bp``.
    """
    window = kb * 1000
    t_partner = store.get("t_partner")
    if isinstance(t_partner, (int, float)) and not math.isnan(t_partner) and r2 < t_partner:
        return False
    if window <= store["near_bp"]:
        return True
    return bool(r2 >= store["t_far"] and window <= store["far_bp"])


def _refusal(r2: float, kb: float, pop: str, store: dict[str, Any]) -> UnsupportedOptionError:
    near_kb = int(store["near_bp"] // 1000)
    far_kb = int(store["far_bp"] // 1000)
    t_far = float(store["t_far"])
    t_partner = store.get("t_partner")
    floor = float(t_partner) if isinstance(t_partner, (int, float)) else 0.0
    if kb * 1000 > store["far_bp"]:
        why = f"it measures no pair more than {far_kb:,} kb apart"
    elif r2 < floor:
        why = f"it holds no r2 below {floor:.3g}"
    else:
        why = (
            f"beyond {near_kb:,} kb it holds only pairs with r2 >= {t_far:.3g}, so it cannot "
            f"tell whether a more distant pair has r2 >= {r2:g}"
        )
    near_r2 = max(r2, floor)
    far_r2 = r2 if r2 >= t_far else math.ceil(t_far * 100) / 100
    return UnsupportedOptionError(
        f"clumping at r2={r2:g} within kb={kb:g} cannot be done exactly with the {pop} LD "
        f"store ({store['store']}): {why}. Choose one of:\n"
        f"  tophits(..., r2={near_r2:g}, kb={near_kb})   # within {near_kb:,} kb\n"
        f"  tophits(..., r2={far_r2:g}, kb={min(kb, far_kb):g})   # up to {far_kb:,} kb\n"
        f"or clump=0 for the unclumped hits. (ieugwaspy's default, r2=0.001 within 10,000 kb, "
        f"relied on a full reference panel.)"
    )


def tophits(
    id: str | Iterable[str],
    pval: float = 5e-8,
    preclumped: int = 1,
    clump: int = 1,
    bychr: int = 0,
    r2: float = 0.001,
    kb: int = 10000,
    pop: str = "EUR",
    force_server: bool = False,
) -> pd.DataFrame:
    """Top hits, clumped by default, as ieugwaspy's ``tophits``.

    With ``clump=1``, the Data API clumps every hit of each analysis at
    ``p <= pval`` in the ``pop`` LD Store, on the server, and only each clump's
    lead is returned, with ``clump_size``.

    **ieugwaspy's default clumping (r2=0.001 within kb=10000) is refused**,
    because no LD resource can answer it exactly: EUR's default, Pan-UKB, reaches
    8,032 kb, and the HGDP+1kGP panels hold r2 >= ``t_far`` (about 0.03; 0.063
    for AMR) beyond 3,000 kb. The error suggests settings they can answer, such
    as ``kb=8000`` for EUR. Answerable settings are honoured, in ``pop``'s
    default LD resource.

    Hits the LD store does not hold cannot be clumped, and are dropped with a
    warning, as ieugwasr's clumping drops variants missing from its reference.

    Args:
        id: Analysis IDs.
        pval: Largest p-value; at most 5e-4, the loosest the index holds.
        preclumped: Accepted for compatibility; has no effect.
        clump: ``1`` to clump, ``0`` for every hit.
        bychr: Accepted for compatibility; has no effect.
        r2: Clumping r² threshold.
        kb: Clumping window, in kilobases.
        pop: Ancestry of the LD store: ``EUR``, ``AFR``, ``AMR``, ``EAS`` or ``SAS``.
        force_server: Accepted for compatibility; has no effect.

    Returns:
        The hits (the leads, when clumped), with ieugwaspy's column names first.
        When clumped, ``attrs["clump"]`` has the settings, the counts of
        ``hits``, ``leads`` and ``absent``, and the LD Store used.

    Raises:
        UnsupportedOptionError: The clumping settings cannot be answered exactly, or
            ``pop`` has no LD store.
    """
    del preclumped, bychr, force_server  # no effect on the Data API (documented)
    resolved = resolve(id)
    ids = resolved.ids
    store = _store(pop) if clump else None
    if not ids:
        return resolved.label(pd.DataFrame())
    if store is not None and not clump_settings_answerable(r2, kb, store):
        raise _refusal(r2, kb, pop, store)
    settings = {"r2": r2, "kb": kb, "ld": store["store"]} if store is not None else False
    limit = CLUMP_LEADS if clump else 1000
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        hits = og.tophits(ids, threshold=pval, limit=limit, clump=settings)
    for warning in caught:  # replace the native truncation warning with our own
        if not str(warning.message).startswith("some analyses have more than"):
            warnings.warn(warning.message, warning.category, stacklevel=2)
    if hits.attrs.get("truncated"):
        what = "clumped leads" if clump else "hits"
        warnings.warn(
            f"some analyses have more than {limit:,} {what} at p <= {pval:g}; "
            "only the strongest were returned",
            stacklevel=2,
        )
    absent = (hits.attrs.get("clump") or {}).get("absent") or 0
    if store is not None and absent:
        warnings.warn(
            f"{absent:,} hits are not in the {store['ancestry']} LD store, so were not "
            "clumped or returned",
            stacklevel=2,
        )
    attrs = dict(hits.attrs)
    info = resolved.info
    sizes = dict(zip(info.get("id", []), info.get("sample_size", []), strict=False))
    result = ieugwas_columns(hits, sizes)
    result.attrs.update(attrs)
    return resolved.label(result)
