# P12 solar and battery what-if spec

- **Created:** 2026-12-06
- **Status:** Approved 2026-12-06 (by the agent, on the owner's instruction of 2026-12-06 to plan and build the brief
  as a phase), after a self-review; Q1-Q7 as written. Its §11 edits are in the plan as rev 20 and in D1 as rev 13
- **Deliverable:** P12.1.1 in `TASKS.md`
- **Builds on:** the brief [`2026-12-06_solar-battery-what-if-brief.md`](2026-12-06_solar-battery-what-if-brief.md),
  [`2026-10-23_data-pipeline-plan.md`](../2026-10/2026-10-23_data-pipeline-plan.md) rev 19 ("the plan"),
  [`2026-10-23_core-architecture-spec.md`](../2026-10/2026-10-23_core-architecture-spec.md) rev 12 ("D1", binding for all
  code), the P4 spec §5 (`Tariff`) and §7 (the engine), the P3 spec (the reference window), the P10 spec §3 (read paths)
- **For:** the agent implementing P12; `/done` of P12.1.1 writes P12's sub-tasks from §2
- **Privacy note:** contains no identifiers or usage figures, and nothing added to it may. The owner's prototype lives
  in the workspace and is never copied here; examples use placeholders and generated data.

---

## 1. What this spec fixes

P12 answers "what would rooftop solar and a home battery do for my bills, and are they worth it?" for any household
with interval data and a priced plan. It simulates each candidate system interval by interval on the household's
reference year, prices the result with the existing engine plus a feed-in credit, applies the Australian rebates for the
install date, and works out IRR, NPV and payback under scenarios. "Must" means required. D1 and the earlier specs stay
binding; §11 lists every change this spec makes.

**What P12 builds**
- core (pure): `core/der/pv.py` (PVGIS hourly output → kWh per kWp per interval), `core/der/dispatch.py` (the rule-based
  battery simulator), `core/der/feed_in.py` (export credits), `core/der/rebates.py` (STCs), `core/der/finance.py` (cash
  flows, IRR, NPV, paybacks), `core/der/whatif.py` (the what-if over candidates and scenarios), `core/models/der.py`
  (models and kinds).
- package data: `der_rules/au.yaml` (dated STC factors, taper bands, deeming years, zone ratings).
- a source type `pv_pvgis` (public), its parser, the `PvProvider` port, the PVGIS adapter `adapters/pv/pvgis.py`, and
  `energatron fetch-pv`, which lands one PVGIS response.
- `private_config` v2 with an optional `[site]` (latitude, longitude) read only by `fetch-pv`.
- the stage `der_whatif` (`data/reports/der_whatif/`: `whatif.json` and a self-contained `index.html`), its workspace
  config `config/der_whatif.local/whatif.yaml` (kind `der_whatif_config` v1).
- the read command `energatron whatif` and its read path in `adapters/reads.py`.

**Not in P12** (§12 decides why): an optimising dispatcher; EV charging and a site import cap; a postcode → STC zone
lookup; feed-in read from CDR `solarFeedInTariff`; several panel orientations per candidate; battery warranty throughput
flags beyond a reported cycle count; state rebates; installer or quote data (workspace only); MCP tools and web pages
beyond what the shared read path gives the HTTP API for free.

**Facts it relies on** (checked 2026-12-06, structure only)
- The engine prices one register: `prepare_usage(frame) → Usage` (arrays in `utc_start` order: `kwh`, `minutes`, the
  two clocks) and `price(tariff, usage, periods, scenario, pricing) → Bill`. A `Usage` with another `kwh` array of the
  same length prices a modified series with no other change (`dataclasses.replace`).
- A free or cheap window with a daily allowance is a `P1D` energy charge whose first block is priced 0 with a volume;
  the engine already prices it.
- `cost_elec` takes the reference window from the usage profile's `summary.json` and bills calendar months; `costing`
  holds the shared helpers (`load_tariffs`, `load_local`, `usage_summary`, `window`, `months`, `pricing_of`).
- PVGIS v5.3 `seriescalc` (EU JRC, public, no key): `GET https://re.jrc.ec.europa.eu/api/v5_3/seriescalc?lat=…&lon=…&
  peakpower=1&loss=…&angle=…&aspect=…&pvcalculation=1&startyear=…&endyear=…&outputformat=json`. The body holds
  `inputs` (echoing location and system) and `outputs.hourly`: rows `{time: "YYYYMMDD:HHMM", P: W, …}` in UTC, one per
  hour, the minute marking a sample inside the hour. PVGIS `aspect`: 0 = south, 90 = west, -90 = east, 180 = north
  (a north-facing roof in Australia is 180).
- Rebates (public, CER and DCCEEW, as published by 2026-12-06): battery STCs per usable kWh step down every six months
  from 2026 (§6.1 holds the table); from 2026-05-01 they taper by capacity (100% to 14 kWh, 60% to 28, 15% to 50, none
  above); solar STCs are kW × zone rating × deeming years, with zone ratings 1.622, 1.536, 1.382, 1.185 for zones 1-4
  and deeming years falling by one each year to 1 in 2030. Certificates are whole numbers, rounded down.

---

## 2. Order of work

`/done` of P12.1.1 turns the rows into sub-tasks.

| # | Sub-task | Builds | Sections |
|---|---|---|---|
| 1 | P12.2.1 PV profile and dispatch | `core/der/{pv,dispatch}.py`, `core/models/der.py` (system, policy, profile models), their tests | §3, §4 |
| 2 | P12.2.2 Feed-in, rebates, finance | `core/der/{feed_in,rebates,finance}.py`, `der_rules/au.yaml`, their tests | §5, §6, §7 |
| 3 | P12.2.3 PVGIS source and `fetch-pv` | `SourceType.PV_PVGIS`, parser, `ports/pv.py`, `adapters/pv/pvgis.py`, `private_config` v2, `services/fetch_pv.py`, the command, the import contract | §8 |
| 4 | P12.2.4 The `der_whatif` stage | `core/der/whatif.py`, the config model, the stage, `pipeline sync` making `config/der_whatif.local/`, the report HTML, `dvc.yaml` golden | §9 |
| 5 | P12.2.5 `energatron whatif` | `services/whatif.py`, the read path, the command, README "Solar and battery what-if", CHANGELOG | §10 |
| 6 | P12.3.1 Acceptance (agent part) | §13's agent checks | §13 |
| 7 | P12.3.2 Owner: a real what-if | the owner's location, config and candidates; push; backup | §13 |

---

## 3. PV profile (`core/der/pv.py`)

- `PvProfile` (kind `pv_profile` v1, written by the stage, §9): `source: "pvgis"`, `dataset_id`, `latitude`,
  `longitude` (as landed, already rounded to 0.1°), `tilt`, `azimuth` (PVGIS `aspect`), `loss_pct`, `start_year`,
  `end_year`, `database` (PVGIS `radiation_db` echo), and `hourly_w_per_kwp`: 8784 floats, one per `(MM-DD, UTC hour)`
  of a leap year in calendar order.
- `profile_from_pvgis(document) -> PvProfile`: averages `P` over the years fetched per `(MM-DD, hour)` taken from the
  row's UTC `time` (the minute is ignored: the row is the hour `[HH:00, HH+1:00)`). `02-29` with no leap year fetched
  uses `02-28` (brief §3). A slot with no row → `E_INVALID_INPUT`. Negative `P` clamps to 0.
- `pv_per_interval(profile, utc_start_ns, minutes) -> kWh per kWp`: each interval takes its UTC hour's watts, spread
  evenly: `W / 1000 × minutes / 60`. Joined on `utc_start`, never local time (brief §3). An interval crossing an hour
  boundary takes its start hour's value (5- and 30-minute data never do).
- Tests: a leap-day fallback, the UTC join across a DST change, an averaging check over two years, the energy identity
  (Σ over a day of 5-minute values = Σ hourly W / 1000).

## 4. Dispatch (`core/der/dispatch.py`)

### 4.1 Inputs

```
System{pv_kwp ≥ 0, battery_kwh ≥ 0 (usable), solar_charge_kw, grid_charge_kw, discharge_kw, inverter_kw (AC output),
       round_trip_efficiency (0,1], export_limit_kw ≥ 0, reserve_pct [0,1)}
Policy{grid_charge: bool[n] (grid charging allowed), hold: bool[n] (no discharge), day: int[n] (allowance resets),
       allowance_kwh: float | None (grid import per day inside grid_charge, all uses), pv_first_in_window: bool}
simulate(load_kwh[n], pv_kwh[n], minutes[n], system, policy) -> Dispatch{import_kwh, export_kwh, soc_kwh (end of each
       interval), pv_to_battery, grid_to_battery, discharge, curtailed} (float arrays)
```
`System` is a frozen model; `Policy` is a frozen dataclass of numpy arrays. As built in P12.2.1, `allowance_kwh` and
`pv_first_in_window` are per-interval arrays too (`allowance_kwh` read at each day's first interval, `inf` for none), so a
tariff whose seasons differ needs no special case; the field is named `pv_first`. Validation (`E_INVALID_INPUT`, field named):
`inverter_kw` > 0 when `pv_kwp` or `battery_kwh` > 0; `pv_kwp ≤ 1.33 × inverter_kw` (the 133% rule, brief §3: validated,
not computed around); arrays the same length.

### 4.2 One interval

With `h = minutes / 60`, `ηc = ηd = √η`, room `R = (C − s) / ηc` (grid or PV energy the battery can still take), floor
`F = reserve_pct × C`, AC headroom `A = inverter_kw × h`, and `L`, `P` the load and PV energy:
1. **Solar.** If `grid_charge[i]` and `pv_first_in_window`: PV charges first, `c_pv = min(P, solar_charge_kw × h, R)`,
   then the rest `P − c_pv` serves the house. Otherwise the house first: `pv_house = min(P, L, A)`, then
   `c_pv = min(P − pv_house, solar_charge_kw × h, R)`. In both orders `pv_house ≤ min(L, A)`. Surplus after both is
   exported, `min(surplus, export_limit_kw × h, A − pv_house)`; the rest is curtailed. **DC coupling:** solar charging is
   limited by `solar_charge_kw` alone, never by `grid_charge_kw` or the AC headroom (brief §2.2).
2. **Grid.** If `grid_charge[i]`: the house's remaining load `L − pv_house` is imported; with an allowance, it is taken
   from the day's allowance first. Then `c_grid = min(grid_charge_kw × h, R − c_pv, allowance left)` (no allowance → no
   allowance limit). `c_grid` is imported and taken from the allowance.
3. **Discharge.** If not `hold[i]`: `d = min(L − pv_house, discharge_kw × h, A − pv_house − export, (s − F) × ηd)`
   (never below 0), served to the house; the rest of the load is imported. In hold, all of it is imported.
4. `s ← s + (c_pv + c_grid) × ηc − d / ηd`, clamped to `[0, C]` against float drift.

The battery never exports. SoC starts at `F`. With `battery_kwh = 0` only step 1 runs (solar only), the split brief §2.5
uses.

### 4.3 Default policy from the tariff

`default_policy(tariff, usage)`: per interval, the charge the tariff prices it at (on the season's own clock, as the
engine does; `engine.charge_index(tariff, usage) → (season, charge)` arrays, added to `core/engine.py`). The **cheap
charge** of a season is the one with the lowest first-block price (ties: the one with the most minutes). `grid_charge` =
intervals in the cheap charge; `hold` = `grid_charge`; `allowance_kwh` = the cheap charge's first block volume when that
block is priced 0 with a `P1D` period, else none; `pv_first_in_window` = that block is priced 0. The config (§9.2) may
switch grid charging off or replace windows with explicit `HH:MM-HH:MM` ranges on the local clock. As built in P12.3.1:
a season where no charge's first block is dearer than the cheap charge's (a single rate, or every charge at one price)
gets no grid charging, hold or `pv_first` (nothing to shift to); the battery stores solar and serves the house from it.
Without this a flat plan grid-charged and held all day, so the battery never discharged.

### 4.4 Statistics

Per month (local date) and for the year: PV generated, PV to house, PV to battery, grid to battery, discharge, export,
curtailed, import, equivalent full cycles (discharge / usable kWh), and **full at peak start**: the share of hold runs
(each stretch of consecutive `hold` intervals) whose SoC at the run's end is ≥ 99% of usable (brief §3: oversizing shows
up here). As built in P12.2.1, runs replace days, so an overnight hold crossing midnight counts once; a run still open at
the last interval isn't counted.

### 4.5 Tests

Generated series with hand-checked answers: a battery exactly covering an evening load; the export cap binding; an
allowance exhausted mid-window; the reserve kept; DC coupling (in one interval, solar charging plus grid charging above
`grid_charge_kw`); `pv_first_in_window` sending PV to the battery and the house to free grid; the 133% rule refused.
Properties (Hypothesis): `0 ≤ soc ≤ C`; energy balance per interval (`L + c_pv + c_grid + export + curtailed =
P + import + d`); the battery's books close (`Σ charge × ηc − Σ discharge / ηd = soc_end − soc_start`).

## 5. Feed-in (`core/der/feed_in.py`)

Q1: export is priced on its own, not by changing `Tariff` (v1 stays; `tariffs.json` and every stage keep their kinds).
- `FeedIn{clock: LOCAL|AEST, rates: [FeedInRate{label, windows: [Window], unit_price ≥ 0 $/kWh}]}`, a frozen model. The
  windows must partition the week (`windows_partition_the_week`), as energy windows do. A flat rate is one `ALL` window.
- `credit(feed_in, export_usage, periods, by) -> list[LineItem]`: one line per period and rate, `line` `"feed_in"`,
  quantity the exported kWh, amount `−money(qty × rate)`. Feed-in credits are paid as published and carry no GST
  (households are not GST-registered), so they are added after the bill's GST and fees. `core/engine.Line` gains
  `"feed_in"`; the engine itself never emits it.
- A candidate's bill = `price(tariff, import usage).total() + Σ credit amounts`.

## 6. Rebates (`core/der/rebates.py`, `der_rules/au.yaml`)

### 6.1 The data

`der_rules/au.yaml` (kind `stc_rules` v1, package data, read by the stage through `StageRun.package_data`):
```yaml
kind: stc_rules
schema_version: 1
sources: [<CER and DCCEEW page URLs>]
checked: "2026-12-06"
battery:
  min_kwh: 5          # usable; smaller batteries earn nothing
  max_kwh: 100        # larger aren't eligible; only the first 50 kWh earn STCs
  factors:            # STCs per usable kWh by install date (from, inclusive)
    - {from: "2025-07-01", factor: 9.3, tapered: false}
    - {from: "2026-01-01", factor: 8.4, tapered: false}
    - {from: "2026-05-01", factor: 6.8, tapered: true}
    - … every six months to {from: "2030-07-01", factor: 2.1, tapered: true}
    - {from: "2031-01-01", factor: 0, tapered: true}
  taper: [{up_to_kwh: 14, share: 1.0}, {up_to_kwh: 28, share: 0.6}, {up_to_kwh: 50, share: 0.15}]
  untapered_cap_kwh: 50
  requires_solar: true
solar:
  max_kw: 100
  zone_ratings: {1: 1.622, 2: 1.536, 3: 1.382, 4: 1.185}   # MWh per kW per year
  deeming_years: [{year: 2025, years: 6}, …, {year: 2030, years: 1}, {year: 2031, years: 0}]
```
The figures are public and change by regulation; the file says when they were checked and the config may override the
battery factor and the STC price (§9.2). A date before the first row → `E_INVALID_INPUT`.

### 6.2 The functions

- `battery_stcs(rules, usable_kwh, install_date, has_solar) -> int`: 0 below `min_kwh`, above `max_kwh` or without
  solar; else `floor(Σ band_kwh × share × factor)` for tapered rows, `floor(min(kWh, cap) × factor)` otherwise.
- `solar_stcs(rules, kw, zone, install_date) -> int`: `floor(min(kw, max_kw) × rating × deeming_years(install year))`.
- Tests: the taper boundaries at 14, 28 and 50 kWh (each side), rounding down, a date on and a day before each step,
  battery without solar, zone ratings.

## 7. Finance (`core/der/finance.py`)

- `Finance{horizon_years (default 25), discount_rate, energy_inflation, pv_degradation, battery_fade, battery_life_years,
  inverter_replacement: {year, cost} | None}` (frozen; rates as fractions).
- `cash_flows(net_cost, solar_saving, battery_saving, finance) -> list[float]`: year 0 = `−net_cost`; year `t ≥ 1` =
  `(solar_saving × (1 − pv_degradation)^(t−1) + battery_saving × (1 − battery_fade)^(t−1) × [t ≤ battery_life]) ×
  (1 + energy_inflation)^(t−1)`, less the inverter cost in its year. No residual value (brief §2.5).
- `npv(flows, rate)`; `irr(flows) -> float | None` by bisection on `[−0.99, 1.0]` to 1e-7, `None` without a sign change;
  `payback(flows, rate=0) -> float | None`: the first year the cumulative (discounted when `rate > 0`) sum reaches 0,
  linearly interpolated within the year; `None` if never.
- Money in finance is float dollars (cash-flow arithmetic, not billing); outputs are rounded to cents in the report.
- Tests: NPV and IRR against hand-computed flows (an annuity whose IRR is known), no sign change → `None`, payback
  interpolation, battery saving stopping after its life.

## 8. PVGIS source and `energatron fetch-pv`

- `SourceType.PV_PVGIS = "pv_pvgis"`, public (`PUBLIC_SOURCES`): the rounded location identifies a ~10 km cell, not a
  premises. `pipeline sync` creates its empty catalog as for any new source type; the region profile's `parsers` gains
  it (`sa.yaml`, data only).
- Parser `pv_pvgis` (version 1): detects JSON with `inputs.location` and `outputs.hourly`; `source_ts` = the last
  hourly time; `extra`: `latitude`, `longitude`, `tilt`, `azimuth`, `loss_pct`, `start_year`, `end_year`; `.json`.
- Port `ports/pv.py`: `PvProvider.hourly(latitude, longitude, tilt, azimuth, loss_pct, start_year, end_year) -> bytes`
  (network failures and HTTP ≥ 400 → `E_NETWORK`). Adapter `adapters/pv/pvgis.py` (stdlib `urllib`, timeout 60 s, one
  GET); `adapters.pv` joins the driven-independent and cli-via-wiring contracts; `wiring` builds it into
  `ServiceContext.pv` (default `None`, so other callers are unchanged).
- `private_config` v2: optional `[site]` with `latitude` (−90..90) and `longitude` (−180..180), `repr=False`; the v1 → v2
  migration adds nothing (a missing section stays missing). The denylist gains nothing: the precise values are never
  written anywhere. As built in P12.2.3: `init` writes v2 and the workspace template is version 4 (its private example
  is v2 with a commented `[site]`), so `migrate` has nothing to rewrite in a new workspace; `adapters.pv` joins every
  import contract that lists `adapters.offers` (driven-independent, cli-via-wiring, mcp-via-cli, http-via-wiring);
  `fetch-pv`'s defaults come from its options only until P12.2.4 adds the config model; PVGIS errors carry no URL.
- `services/fetch_pv.py`, `energatron fetch-pv [--tilt] [--azimuth] [--loss] [--start-year] [--end-year] [--dry-run]
  --json`: options default from `config/der_whatif.local/whatif.yaml`'s `pv` block, else tilt 20, azimuth 180 in the
  southern hemisphere (0 in the northern), loss 14, the last ten years PVGIS holds (2014-2023 for v5.3). Steps: take the
  lock; read `[site]` (missing → `E_PRIVATE_CONFIG_MISSING`, field named, no value); **round both to 0.1° before the
  request**; GET; write the body to a staging dir under `data/landing/`; `land` it (source `pv_pvgis`), remove the
  staging dir. Result `fetch_pv_result` v1: `{dry_run, dataset_id | null, rounded: true, tilt, azimuth, loss_pct,
  start_year, end_year, rows}` (no coordinates). A dry run does no request.

## 9. The `der_whatif` stage

### 9.1 Inputs and outputs

```
inputs:  offers = data/marts/offers, local = data/interim/elec_interval_local, profile = data/marts/usage_profile,
         pv = data/raw/pv_pvgis, pv_catalog = data/raw/pv_pvgis/_catalog.jsonl, config = config/der_whatif.local
params:  pricing
package_data: der_rules/au.yaml
outputs: whatif = data/reports/der_whatif
```
`pipeline sync` creates `config/der_whatif.local/` with a `README.md` (a commented example `whatif.yaml`), as it does
for `offer_rules.local`.

### 9.2 Config (`whatif.yaml`, kind `der_whatif_config` v1)

```yaml
kind: der_whatif_config
schema_version: 1
tariff: <offer snapshot ID>          # the base plan; it must be in tariffs.json
feed_in: {rate: 0.05}                # flat $/kWh, or {clock, rates: [{label, windows: ["HH:MM-HH:MM"], unit_price}]}
pv: {tilt: 20, azimuth: 180, loss_pct: 14}           # what fetch-pv asks PVGIS for; the stage checks it matches
policy: {grid_charge: tariff | none | ["HH:MM-HH:MM"], hold: tariff | none | [...], reserve_pct: 0}
rebates: {stc_price: 38.0, zone: 3, battery_factor: null}   # battery_factor overrides the dated table
finance: {discount_rate: 0.06, energy_inflation: 0.03, horizon_years: 25, pv_degradation: 0.005,
          battery_fade: 0.02, battery_life_years: 12, inverter_replacement: null}
candidates:
  - id: <slug>                        # [a-z0-9-]+, unique
    pv_kwp: 6.6
    battery_kwh: 13.5
    inverter_kw: 5
    solar_charge_kw: 5                # default inverter_kw
    grid_charge_kw: 5                 # default inverter_kw
    discharge_kw: 5                   # default inverter_kw
    round_trip_efficiency: 0.9
    export_limit_kw: 5                # default inverter_kw
    price: 10000                      # $, GST-inclusive
    price_basis: net | gross          # net: already after STCs (installers quote so); gross: the tool subtracts them
    install_date: "2027-03-01"
    existing_solar: false
scenarios:                            # each varies the base; the base case is always priced first
  - {id: high-price, price_multiplier: 1.2}
  - {id: no-free-window, tariff: <snapshot ID>}
  - {id: flat-prices, energy_inflation: 0}
  - {id: later-install, install_date: "2027-07-01"}
```
Numbers in the example are placeholders. Unknown keys fail (`extra="forbid"`). Q5: both price bases are supported and
the report shows which was used and the STCs either way.

### 9.3 What it does

1. Read the config; none → write an empty report (`status: "no_config"`), checks pass.
2. Load tariffs, the local table and the reference window as `cost_elec` does (one consumption register, calendar
   months). Resolve every named tariff (`tariffs_resolve` check).
3. The PV profile: the newest landed `pv_pvgis` dataset (by `source_ts`, then `landed_at`) through its catalog; check
   blobs (`blobs_match_catalog`). None while a candidate has `pv_kwp > 0` → `W_DER_NO_PV`, those candidates are
   `unpriced`. Parameters differing from `pv` → `W_DER_PV_MISMATCH` (priced anyway).
4. Per scenario (base first) and per candidate: simulate the full system and the solar-only system (§4); price the
   baseline (no system), solar-only and full bills; savings; STCs and net cost; cash flows; IRR, NPV, paybacks.
5. Write `whatif.json` (`der_whatif` v1), `pv_profile.json` (`pv_profile` v1) and `index.html`.
6. Checks (fail): `tariffs_resolve`, `blobs_match_catalog`, `energy_balanced` (§4.5 identity over the year, 1e-6 kWh per
   interval), `soc_bounded`. Warnings: `W_DER_NO_PV`, `W_DER_PV_MISMATCH`.

### 9.4 `der_whatif` v1

`{status: ok|no_config, window_start, window_end, tariff, scenarios: [ids], pv: {dataset_id, tilt, azimuth, loss_pct,
start_year, end_year} | null, rules_checked, results: [{scenario, candidate, status: priced|unpriced, reason | null, system: {...},
annual: {baseline, solar_only, full, saving_solar, saving_battery, saving_total} (cents), monthly: [{month, baseline,
full, import_kwh, export_kwh, pv_kwh, pv_to_battery_kwh, grid_to_battery_kwh, discharge_kwh, full_at_peak_share}],
battery: {cycles, full_at_peak_share}, rebates: {battery_stcs, solar_stcs, stc_price, value, price_basis, gross, net},
finance: {irr, npv, payback_years, discounted_payback_years, discount_rate, flows}}], checks}`, sorted by scenario order
then candidate order. Workspace data: never in the tool repo. As built in P12.2.4: money fields are `Decimal` dollars
to the cent (as the engine's bills), not integer cents; finance figures are floats rounded to cents; the result lists
its scenario ids; `system` is the simulated `System`. The stage is registered last (after `outcomes`), and the inputs
drop `pv_catalog`: `pv` is the raw directory, whose `_catalog.jsonl` is read with it (`raw_zone`, as the gas stages
do). `fetch-pv` takes its defaults from `whatif.yaml`'s `pv` block when the file exists.

### 9.5 The report

`index.html`, self-contained, no `<script>` (as the other reports): one table per scenario (candidate, net cost, year-1
saving, IRR, NPV, payback, full-at-peak), the base scenario's monthly bills per candidate, the assumptions (rules
checked date, STC price, finance inputs, price basis), and the lessons the brief §3 makes general as fixed notes ("a
battery full at peak start on most days is larger than the load it can serve").

## 10. `energatron whatif`

`services/whatif.py` reads `data/reports/der_whatif/whatif.json` and returns `whatif_result` v1: `{status, window_start,
window_end, tariff, scenarios: [ids], candidates: [{scenario, candidate, net_cost, saving_year1, irr, npv,
payback_years, full_at_peak_share}], missing: [str]}` (no monthly rows). No report → every field null or empty and
`missing: ["der_whatif"]`, as `compare` does for a missing recommendation. Read-only, no lock; added to `READS` (so the HTTP API serves it) as
`whatif`. README gets a "Solar and battery what-if" section (fetch-pv, the config, run, whatif).

## 11. Plan and D1 changes

- Plan rev 20: §15 gains the P12 row ("Solar and battery what-if: PVGIS profile, dispatch simulation, feed-in, STCs,
  finance, `der_whatif` stage, `fetch-pv`, `whatif`. Acceptance: a what-if over generated data reproduces hand-checked
  answers and the owner's workspace prices at least one candidate, made concrete as the P12 spec §13"); §16 Q7 answered
  by P12.
- D1 rev 13: §2 gains `core/der/`, `core/models/der.py`, `der_rules/`, `ports/pv.py`, `adapters/pv/`,
  `services/{fetch_pv,whatif}.py`, `stages/der_whatif.py`; §3's driven-independent and cli-via-wiring contracts list
  `adapters.pv`; §4.8 `ServiceContext.pv`; §5 the new kinds; §7 the two warnings.

**Kinds added:** `pv_profile`, `stc_rules`, `der_whatif_config`, `der_whatif`, `fetch_pv_result`, `whatif_result` (all
v1); `private_config` v2. **Warnings:** `W_DER_NO_PV`, `W_DER_PV_MISMATCH`. **Codes:** none.

## 12. Open questions, decided

1. Export pricing: a separate feed-in credit (§5); `Tariff` v1 unchanged. CDR feed-in mapping later.
2. Dispatch: rule-based (§4), explainable and adequate in the prototype; an LP upper bound later.
3. EV and a site import cap: not modelled.
4. Warranty: the report gives cycles per year; throughput limits later.
5. Price basis: both, shown (§9.2).
6. STC zone: an input, no postcode lookup (the postcode stays private and a lookup table is large).
7. Location precision: rounded to 0.1° before it leaves the machine; PV yield varies negligibly within that cell.

## 13. Acceptance

**Agent** (P12.3.1): the standard checks pass; a generated workspace (`init --demo` plus a generated PVGIS response and a
`whatif.yaml`) runs `der_whatif` and `energatron whatif` prints one envelope with a priced candidate; the brief's §4 test
cases pass; `fetch-pv --dry-run` in the owner's workspace makes no request and prints no coordinates; the privacy scan of
the repo is clean.

**Owner** (P12.3.2): add `[site]` to `private/config.toml`, run `energatron fetch-pv`, write `whatif.yaml` with real
candidates, `energatron pipeline sync`, `energatron run`, open the report, compare with the prototype's answers (in the
workspace only); push; back up.
