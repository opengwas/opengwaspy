# Associations

An association is one variant's effect estimate in one analysis. opengwaspy has three ways to fetch them: by variant, by genomic range, and by whole analysis. Each runs as one or more jobs. opengwaspy splits large requests within the API's limits and puts the rows back together in order.

## By variant

```python
import opengwaspy as og

a = og.associations(["rs1171617", "1:512299:C:CCTGT"], "OGS-00006:GCST90199621")
a[["analysis_id", "rsid", "cpra", "ref", "alt", "eaf", "beta", "se", "log10_p", "p"]]
```

```text
 analysis_id      rsid            cpra ref alt     eaf     beta      se     log10_p             p
GCST90199621 rs1171617 10:59707424:G:T   G   T 0.77009 0.451406 0.01832 -133.323162 4.751576e-134
```

- **Variants** are rsIDs (`rs1171617`) or **CPRAs**, `chromosome:position:REF:ALT` on GRCh38 (`10:59707424:G:T`), as the Stores key them: alleles trimmed, indels left-aligned. The API also accepts other spellings of a CPRA (`chr10`, lower-case alleles) and refuses anything else, such as `RS1171617`, with `400 invalid_query`.
- **Effects are for ALT.** `beta`, `z` and `eaf` are for the CPRA's ALT allele. An ALID or a table in another allele order must be aligned first; see [Variants](variants.md).
- **A variant absent from an analysis gives no row.** Here `1:512299:C:CCTGT` is not in that analysis: the API reports it in `a.attrs["metadata"]["misses"]`, with the reason `indel_absent`. There are no LD proxies here; the ieugwaspy-compatible layer offers them.
- **`observed_only=True`** (the default) leaves out imputed associations. Pass `False` to include them where a Store holds them; `association_status` says which a row is.
- Up to 1,000 variants and 100 analyses go in one job. More are split into several jobs, run a few at a time. You get one table either way.

## By range

Every association in a stretch of a chromosome:

```python
r = og.associations_range(10, 59_700_000, 59_710_000, "OGS-00006:GCST90199621")
len(r)  # 53
r[["cpra", "position", "z", "p"]].head(3)
```

```text
           cpra  position        z            p
10:59700295:G:A  59700295 0.720703 4.710922e-01
10:59700496:A:G  59700496 8.470703 2.439162e-17
10:59700796:C:A  59700796 8.458984 2.697162e-17
```

Positions are one-based and inclusive. A range wider than 10 Mb is split into 10 Mb windows. Without analyses, the range covers every analysis of the `releases` you name.

## Whole analyses

`associations_analysis(analyses)` returns every association of up to 10 analyses per job. It suits Ragged Stores: signals-only and cis-eQTL analyses, up to tens of thousands of rows. A whole Dense or Hybrid analysis (millions of rows) is too large for a job. The API refuses it with `RequestError` (`413 request_too_large`); use `associations_range` instead.

## Columns

| Column | Meaning |
|---|---|
| `analysis_id`, `analysis_label`, `store_id`, `release_id` | Which analysis, and which Store release answered |
| `cpra`, `chromosome`, `position`, `rsid` | The variant: its CPRA (`chromosome:position:REF:ALT`, GRCh38) |
| `ref`, `alt` | Its alleles. Every effect is for `alt` |
| `source_cpra` | On a Reference-Completed release, the variant the statistic was observed at |
| `beta`, `se`, `z` | The effect, its standard error and z-score, for ALT, on the analysis's `stored_effect_scale` (see `gwasinfo`) |
| `eaf` | ALT's frequency |
| `pval`, `log10_p` | The p-value and its log10, as the API gives them (−133.3 means p = 10⁻¹³³·³) |
| `p` | **Derived by opengwaspy** as `10 ** log10_p`. Below about 1e-308, `p` is 0.0, the limit of floating point; `log10_p` keeps the value |
| `association_status` | `observed`, or imputed |
| `r2_pred` | An imputed association's predicted r² (its quality), `None` on an observed one and on every row of an Observed-Only release |
| `effective_n` | The analysis's sample size × `r2_pred`, `None` where `r2_pred` is |

Nothing is filtered on `r2_pred`: choose your own threshold, for example `a[a["r2_pred"].isna() | (a["r2_pred"] >= 0.8)]`. There is no `n` column; sample sizes are in `gwasinfo`.

## Choosing releases

`releases=` limits a query to some Stores. Pass Store IDs (`"OGS-00006"`, meaning its served release), `"store/release"`, or `{"store_id": ..., "release_id": ...}`. `og.batches()` lists what is served.
