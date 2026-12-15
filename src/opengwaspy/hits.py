"""Top hits and PheWAS.

* :func:`tophits`: each analysis's strongest associations, at or below a
  p-value threshold. By default they are not LD-clumped, so neighbouring
  variants of one signal all appear; with ``clump``, the server clumps every
  hit and returns only the leads.
* :func:`phewas`: the associations of one variant across analyses, at or below
  a p-value threshold (1e-8 by default).
"""

from __future__ import annotations

import warnings
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

from opengwaspy._common import ReleaseLike, add_p, as_list, chunks, drop_none, resolve_releases, run
from opengwaspy.client import get_client
from opengwaspy.ld import resource
from opengwaspy.source import Source

__all__ = ["phewas", "tophits"]

#: Most releases one PheWAS job may name.
PHEWAS_RELEASES = 10
#: The Data API's default PheWAS p-value threshold.
DEFAULT_PHEWAS_THRESHOLD = 1e-8


def _summarise(frame: pd.DataFrame, keys: tuple[str, ...]) -> None:
    """Put the jobs' result metadata in ``attrs``, summed across jobs."""
    per_job: list[dict[str, Any]] = frame.attrs.get("metadata_by_job") or [
        frame.attrs.get("metadata") or {}
    ]
    frame.attrs["truncated"] = any(bool(m.get("truncated")) for m in per_job)
    for key in keys:
        values = [m[key] for m in per_job if isinstance(m.get(key), (int, float))]
        if values:
            frame.attrs[key] = sum(values)


def _first(frame: pd.DataFrame, key: str, default: Any) -> Any:
    """A metadata value that is the same for every job, such as the threshold applied."""
    per_job: list[dict[str, Any]] = frame.attrs.get("metadata_by_job") or [
        frame.attrs.get("metadata") or {}
    ]
    return next((m[key] for m in per_job if m.get(key) is not None), default)


def tophits(
    analyses: str | Iterable[str],
    *,
    threshold: float = 5e-8,
    limit: int = 1000,
    clump: bool | Mapping[str, Any] = False,
    observed_only: bool = False,
    releases: Iterable[ReleaseLike] | None = None,
    client: Source | None = None,
) -> pd.DataFrame:
    """Each analysis's associations at or below a p-value threshold, strongest first.

    Without ``clump``, the hits are not LD-clumped. With ``clump``, the server
    clumps **every** hit of each analysis at the threshold, and returns only the
    leads, strongest first, each with ``clump_size`` and ``clump_source``. The
    clumps come from one of two places:

    * **Stored Clumps** (``clump_source`` ``"stored"``): most Store Releases
      carry clumps of their 5e-8 tier, made when the Store was built in its
      own configuration (on the served Stores, at the LD resource's ``t_far``
      within 8,000 kb, in Pan-UKB EUR for EUR and Unassigned analyses; each
      release's is in ``attrs["clump"]["stored"]``). ``clump=True`` at
      ``threshold=5e-8`` uses them where a release has them, with no LD job;
      an explicit ``r2`` and ``kb`` use them only when both equal the stored
      configuration.
    * **Computed** (``"computed"``): any other request, and any release without
      stored Clumps, is clumped on the fly in an LD resource. Unset, ``r2`` is
      the resource's own ``t_far`` and ``kb`` the release's stored window, else
      8,000, never past the resource's reach (``far_bp``).

    Only observed hits are clumped. Hits outside any clump are counted in
    ``attrs["clump"]``: ``absent`` (not in the LD resource), ``imputed``,
    ``ambiguous`` and ``not_clumped``.

    Args:
        analyses: Analysis IDs.
        threshold: Largest two-sided p-value. It is exact up to the loosest tier
            the Store's index holds (usually 5e-4); a looser one is refused.
        limit: Most hits per analysis, keeping the largest absolute z; with
            ``clump``, most leads per analysis.
        clump: ``True`` to clump with the server's defaults (stored Clumps
            where a release has them at 5e-8; otherwise the LD resource's own
            settings, in each analysis's own ancestry's default LD resource, or
            EUR's), or a mapping
            of any of ``r2``, ``kb`` and ``ld``: one LD resource for every
            analysis, as an ``OGL-`` id, a label from
            :func:`~opengwaspy.ld_stores`, or an ancestry code for its default.
        observed_only: Leave out imputed associations.
        releases: Only these Stores' releases.
        client: The client to use, or a Local Source (:func:`~opengwaspy.local`);
            defaults to :func:`~opengwaspy.get_client`.

    Returns:
        The hits (or leads), by analysis, strongest first, with ``p`` derived
        from ``log10_p``. ``attrs["truncated"]`` is true if any analysis had more
        than ``limit``. With ``clump``, ``attrs["clump"]`` has ``source``
        (``stored``, ``computed`` or ``mixed``); the on-the-fly ``r2`` and
        ``kb`` as requested (``None`` when left to the LD resource), with
        ``configurations`` naming each LD resource and setting used on the fly,
        and ``ld_stores``; the counts of ``hits``, ``leads``, ``absent``,
        ``imputed``, ``ambiguous`` and ``not_clumped`` over the whole result;
        and under ``stored``, each stored release's configuration and counts.

    Raises:
        RequestError: ``unsupported_threshold`` if ``threshold`` is looser than
            the Store indexes; the message and ``extra["indexed_thresholds"]``
            give the thresholds it holds.
        LDRefusal: The LD resource cannot clump exactly at these settings, such
            as an ``r2`` below its ``t_far`` or a ``kb`` past its reach. The
            message says what it can answer.
    """
    client = client or get_client()
    if not 0 < threshold < 1:
        raise ValueError("threshold must be between 0 and 1")
    if limit < 1:
        raise ValueError("limit must be at least 1")
    clump_body = _clump_body(clump)
    analysis_list = as_list(analyses, "analyses") or []
    limits = client.limits
    per_job = max(1, min(limits.lookup_analyses, limits.result_rows // limit))
    release_refs = resolve_releases(client, releases)
    bodies = [
        drop_none(
            {
                "analyses": group,
                "threshold": threshold,
                "limit": limit,
                "observed_only": observed_only,
                "releases": release_refs,
                "clump": clump_body,
            }
        )
        for group in chunks(analysis_list, per_job)
    ]
    frame = add_p(run(client, "api/tophits", bodies))
    _summarise(frame, ("total",))
    if clump_body is not None:
        frame.attrs["clump"] = _clump_summary(frame)
    if frame.attrs["truncated"]:
        what = "clumped leads" if clump_body is not None else "hits"
        warnings.warn(
            f"some analyses have more than {limit} {what} at p <= {threshold:g}; "
            "only the strongest were returned (raise limit for more)",
            stacklevel=2,
        )
    return frame


_CLUMP_KEYS = ("r2", "kb", "ld")


def _clump_body(clump: bool | Mapping[str, Any]) -> dict[str, Any] | None:
    if clump is False or clump is None:
        return None
    if clump is True:
        return {}
    if not isinstance(clump, Mapping):
        raise ValueError("clump must be True, False, or a mapping of r2, kb or ld")
    unknown = sorted(set(clump) - set(_CLUMP_KEYS))
    if unknown:
        hint = " (name an LD resource with ld=)" if {"ancestry", "store"} & set(unknown) else ""
        raise ValueError(
            f"unknown clump settings {', '.join(unknown)}; use {', '.join(_CLUMP_KEYS)}{hint}"
        )
    body = {k: v for k, v in clump.items() if v is not None and k != "ld"}
    if clump.get("ld") is not None:
        body.update(resource(clump["ld"]))
    return body


#: Counts each job reports at the top of ``clump``, over stored and computed leads alike.
_CLUMP_COUNTS = ("hits", "leads", "absent", "imputed", "ambiguous", "not_clumped")


def _clump_summary(frame: pd.DataFrame) -> dict[str, Any]:
    """The jobs' clump metadata, merged across jobs.

    Each job's ``clump`` counts the whole of its result at its top level
    (``hits``, ``leads``, ``absent``, ``imputed``, ``ambiguous``,
    ``not_clumped``), stored and computed alike (ogdb-api#215), so the counts
    are summed across jobs only: the per-release counts under ``stored`` are
    already in them. ``stored``, ``ld_stores`` and ``kb_capped`` are merged,
    ``configurations`` (each LD Store and setting used on the fly) joined, and
    ``source`` is ``stored``, ``computed`` or ``mixed``. ``r2`` and ``kb`` are
    the on-the-fly settings as requested: ``None`` when the request left them
    to the LD resource, or nothing was clumped on the fly.
    """
    per_job: list[dict[str, Any]] = frame.attrs.get("metadata_by_job") or [
        frame.attrs.get("metadata") or {}
    ]
    clumps = [m["clump"] for m in per_job if isinstance(m.get("clump"), Mapping)]
    summary: dict[str, Any] = {}
    sources: list[str] = []
    for clump in clumps:
        sources.append(str(clump.get("source") or "computed"))
        for key, value in clump.items():
            if key in _CLUMP_COUNTS and isinstance(value, (int, float)):
                summary[key] = summary.get(key, 0) + value
            elif key in ("ld_stores", "stored", "kb_capped") and isinstance(value, Mapping):
                summary.setdefault(key, {}).update(value)
            elif key == "configurations" and isinstance(value, list):
                summary.setdefault(key, []).extend(value)
            elif key != "source" and summary.get(key) is None:
                summary[key] = value
    if sources:
        summary["source"] = sources[0] if len(set(sources)) == 1 else "mixed"
    return summary


def phewas(
    variant: str,
    *,
    threshold: float = DEFAULT_PHEWAS_THRESHOLD,
    releases: Iterable[ReleaseLike] | None = None,
    analyses: str | Iterable[str] | None = None,
    limit: int = 1000,
    observed_only: bool = True,
    client: Source | None = None,
) -> pd.DataFrame:
    """The associations of one variant across analyses (a PheWAS), at p ≤ ``threshold``.

    The server applies ``threshold`` before it builds any row, so ``total``,
    ``limit`` and truncation count only associations that pass it. The default,
    1e-8, is the Data API's. Pass ``threshold=1`` for every association.

    Args:
        variant: One rsID or CPRA (``chromosome:position:REF:ALT``). A
            multi-allelic rsID answers for every CPRA it names.
        threshold: The largest two-sided p-value to return, above 0 and at most 1.
        releases: The Stores to search. By default, every served release whose
            Store can answer PheWAS.
        analyses: Only these analyses.
        limit: Most rows per job (each job covers up to 10 releases; at most 10,000).
        observed_only: Leave out imputed associations.
        client: The client to use, or a Local Source (:func:`~opengwaspy.local`);
            defaults to :func:`~opengwaspy.get_client`.

    Returns:
        The associations, with ``p``. ``attrs`` has ``threshold``, ``total``
        (rows that passed it), ``returned`` and ``truncated``.
    """
    client = client or get_client()
    if not isinstance(variant, str) or not variant.strip():
        raise ValueError("variant must be one rsID or CPRA")
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if not 0 < threshold <= 1:
        raise ValueError("threshold must be above 0 and at most 1")
    release_refs = resolve_releases(client, releases)
    if release_refs is None:
        release_refs = _phewas_releases(client)
    analysis_list = as_list(analyses, "analyses")
    bodies = [
        drop_none(
            {
                "variant": variant.strip(),
                "threshold": threshold,
                "releases": group,
                "analyses": analysis_list,
                "limit": limit,
                "observed_only": observed_only,
            }
        )
        for group in chunks(release_refs, PHEWAS_RELEASES)
    ]
    frame = add_p(run(client, "api/phewas", bodies))
    _summarise(frame, ("total", "returned"))
    frame.attrs["threshold"] = _first(frame, "threshold", threshold)
    if frame.attrs["truncated"]:
        warnings.warn(
            f"the PheWAS of {variant} has {frame.attrs.get('total', 'more')} associations at "
            f"p <= {threshold:g}; only {len(frame)} were returned (raise limit, up to 10,000 "
            "per job, or lower threshold)",
            stacklevel=2,
        )
    return frame


def _phewas_releases(client: Source) -> list[dict[str, str]]:
    batches = client.batches()
    refs = []
    for row in batches.to_dict("records"):
        capabilities = row.get("capabilities")
        if isinstance(capabilities, dict) and not capabilities.get("phewas"):
            continue
        refs.append({"store_id": str(row["store_id"]), "release_id": str(row["release_id"])})
    if not refs:
        raise ValueError("no served release can answer PheWAS")
    return refs
