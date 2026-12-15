# LD

The Data API serves linkage disequilibrium (LD) from the **LD resources** in its LD Resource Registry:

- **LD Stores**, which hold precomputed r, such as Pan-UKB EUR;
- **Genotype Stores**, which compute r from a reference panel for each query, such as the five HGDP + 1000 Genomes panels.

```python
import opengwaspy as og

og.ld_stores()[["store", "ld_id", "kind", "default", "ancestry", "t_far", "t_partner", "far_bp"]]
```

```text
                store     ld_id           kind  default ancestry    t_far  t_partner   far_bp
  hgdp1kgp-v2-EUR-k10 OGL-00001 genotype_store    False      EUR 0.031865      0.010 10000000
  hgdp1kgp-v2-AFR-k10 OGL-00002 genotype_store     True      AFR 0.034908      0.010 10000000
  hgdp1kgp-v2-AMR-k10 OGL-00003 genotype_store     True      AMR 0.063152      0.010 10000000
  hgdp1kgp-v2-EAS-k10 OGL-00004 genotype_store     True      EAS 0.029229      0.010 10000000
  hgdp1kgp-v2-SAS-k10 OGL-00005 genotype_store     True      SAS 0.031528      0.010 10000000
panukb-EUR-X-k15-cpra OGL-00006       ld_store     True      EUR 0.001000      0.001  8032456
```

Every LD function takes one `ld=` argument naming the resource:

- an ancestry code (`ld="EUR"`) picks that ancestry's default resource, so EUR gets Pan-UKB;
- an `OGL-` id (`ld="OGL-00001"`) or a label (`ld="hgdp1kgp-v2-EUR-k10"`) picks that resource exactly.

`attrs["store"]` names the resource that answered, and `attrs["chosen"]` says how it was chosen (`ancestry_default` or `user`).

Variants are **CPRAs** (`chromosome:position:REF:ALT` on GRCh38), and r is signed for each variant's **ALT**. A CPRA with REF and ALT reversed is refused, not flipped, because flipping it would flip r's sign. LD functions take no rsIDs: [`variants_rsid`](variants.md) finds an rsID's CPRAs.

## What a resource holds

- **Within `near_bp` (3 Mb) of a variant:** every r. A clump or proxy search may ask for r² down to `t_partner`.
- **From `near_bp` to `far_bp`:** only pairs with r² ≥ `t_far`. Pan-UKB EUR holds r² ≥ 0.001 to 8,032,456 bp. The HGDP + 1000 Genomes panels hold r² ≥ about 0.03 (0.063 for AMR) to 10 Mb.
- **Beyond `far_bp`, or across chromosomes:** nothing.

A pair the resource does not hold is `NaN`, never 0, unless you pass `fill=`. `attrs["chromosomes_not_held"]` lists any chromosome asked about that the resource does not hold.

A request the resource cannot answer exactly is refused with `LDRefusal`. The error says what the resource can answer instead. Nothing is clipped, and nothing is retried in another resource.

## Matrix

```python
signal = ["10:59707424:G:T", "10:59709780:T:C", "10:59709332:C:T", "1:1:A:G"]
m = og.ld_matrix(signal, ld="EUR")
m.round(3)
```

```text
                 10:59707424:G:T  10:59709780:T:C  10:59709332:C:T
cpra
10:59707424:G:T            1.000            0.995            0.996
10:59709780:T:C            0.995            1.000            1.000
10:59709332:C:T            0.996            1.000            1.000
```

- `m.attrs["absent"]` is `['1:1:A:G']`, the CPRA the resource does not hold.
- Values are signed r for each variant's ALT; `m.attrs["variants"]` gives each variant's `ref` and `alt`. Square r for r².
- A matrix takes up to 500 CPRAs. opengwaspy never splits one, because the pairs between the parts would be lost.

`ld_region(chromosome, centre, radius, ld=...)` gives the matrix of every variant the resource holds in a region, up to 2,000 variants.

## Proxies

```python
og.ld_proxies("10:59707424:G:T", ld="EUR", kb=100).head(3)
```

```text
 distance           proxy           query        r       r2
     1407 10:59708831:G:T 10:59707424:G:T 0.997069 0.994146
     1908 10:59709332:C:T 10:59707424:G:T 0.995603 0.991226
     2356 10:59709780:T:C 10:59707424:G:T 0.995115 0.990253
```

The default `r2` is 0.8. The default window (`kb=None`) is the resource's own reach: 10,000 kb, or `far_bp` if that is shorter (8,032.456 kb for Pan-UKB EUR). `attrs["kb"]` and `attrs["kb_source"]` (`default` or `user`) report the window used. A `kb` past `far_bp` is refused. More than 1,000 CPRAs are split into several jobs.

## Clumping

Clumping keeps the strongest variant of each group in LD. Give one score per CPRA, higher meaning stronger, such as |z|:

```python
og.ld_clump(signal[:3], [24.6, 24.5, 24.5], r2=0.1, kb=1000, ld="EUR")
```

```text
chromosome            cpra            lead  position        r  score
        10 10:59707424:G:T 10:59707424:G:T  59707424 1.000000   24.6
        10 10:59709780:T:C 10:59707424:G:T  59709780 0.995115   24.5
        10 10:59709332:C:T 10:59707424:G:T  59709332 0.995603   24.5
```

These three variants are the top three hits from the [top hits](tophits-phewas.md) example. They form one clump, led by `10:59707424:G:T`. The leads are `frame[frame.cpra == frame.lead]`.

`r2` and `kb` are required. **ieugwaspy's and ieugwasr's default, r² 0.001 within 10,000 kb, is refused by every served resource:**

- by Pan-UKB EUR, because it measures no pair past 8,032 kb;
- by the HGDP + 1000 Genomes panels, because beyond 3 Mb they cannot tell r² = 0.001 from r² = 0.03.

```python
og.ld_clump(signal[:1], [3.0], r2=0.001, kb=10_000, ld="EUR")
```

```text
LDRefusal: 422 ld_refusal: a 10,000,000 bp window reaches past 8,032,456 bp, where pairs are Not
Measured (request …). This store answers r2 >= 0.001 with kb up to 8,032
```

In EUR, clump with `r2=0.001, kb=8000`. In another ancestry, use `r2=0.01, kb=3000`, or `r2=0.05, kb=10000` (for AMR, `r2=0.07`).

## Reference lookup

`ld_reflookup(variants, ld=...)` gives, for each CPRA, whether the resource holds it (`present`).
