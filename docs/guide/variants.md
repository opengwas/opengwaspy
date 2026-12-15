# Variants

The Data API identifies a variant by its **CPRA**: `chromosome:position:REF:ALT` on GRCh38, alleles trimmed and indels left-aligned, such as `19:44908684:T:C`. Every effect it returns is for ALT. Association and LD queries accept CPRAs, and association queries also accept rsIDs. `variants_rsid` and `variants_chrpos` translate between them, using the Stores' own variant tables.

!!! note "ALIDs are gone"
    Before format 0.4.0 (December 2026) the API used ALIDs, `chromosome:position:allele:allele` with the alleles in sorted order, and signed effects for the first allele. An ALID whose first allele is not REF now names no variant: the API reports it as a miss with the reason `swapped_alleles` and the CPRA it holds. Its effects have the opposite sign.

```python
import opengwaspy as og

og.variants_rsid(["rs1171617", "rs429358"], releases="OGS-00006")
```

```text
alt chromosome            cpra  position ref          release_id      rsid  store_id
  T         10 10:59707424:G:T  59707424   G OGS-00006-completed rs1171617 OGS-00006
  C         19 19:44908684:T:C  44908684   T OGS-00006-completed  rs429358 OGS-00006
```

```python
og.variants_chrpos(["10:59707424", "chr19:44908684"], releases="OGS-00006")  # the same two rows
```

- **One row per variant per Store.** Without `releases`, every served Store is searched (10 per job), so a common variant comes back once per Store that holds it. For one row per variant: `frame.drop_duplicates("cpra")`.
- **A multi-allelic rsID** gives one row per CPRA.
- **Exact positions only.** ieugwasr's `radius` is not supported; for a stretch of genome, use `associations_range`.
- **Not dbSNP.** Rows are the Stores' variants, not dbSNP records. An rsID that no Store holds gives no row.
- **No gene lookups.** The Data API has no gene annotation (`variants/gene` answers `501`).
