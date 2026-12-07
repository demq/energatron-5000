# P13 interactive solar and battery what-if spec

- **Created:** 2026-12-07
- **Status:** Approved 2026-12-07 (by the agent, on the owner's instruction of 2026-12-07 to implement the brief as a
  separate server, commit and push), after a self-review; Q1-Q6 as written. Its §8 edits are in the plan as rev 21 and in
  D1 as rev 14
- **Deliverable:** P13.1.1 in `TASKS.md`
- **Builds on:** the brief [`2026-12-07_interactive-whatif-brief.md`](2026-12-07_interactive-whatif-brief.md),
  [`2026-10-23_data-pipeline-plan.md`](../2026-10/2026-10-23_data-pipeline-plan.md) rev 20 ("the plan"),
  [`2026-10-23_core-architecture-spec.md`](../2026-10/2026-10-23_core-architecture-spec.md) rev 13 ("D1", binding for all
  code), the P12 spec (`core/der/`, `der_whatif_config` v1, the stage's inputs), the P10 spec §3 (read paths), §5.4
  (access checks) and §7 (`serve`)
- **For:** the agent implementing P13; `/done` of P13.1.1 writes P13's sub-tasks from §2
- **Privacy note:** contains no identifiers or usage figures, and nothing added to it may. The owner's prototype lives
  in the workspace and is never copied here; examples use placeholders and generated data.

---

## 1. What this spec fixes

P12 prices the candidates written in `whatif.yaml` once the pipeline runs. P13 answers the same questions on demand,
for a system that isn't in any file yet, and adds three views the stage lacks: how full the battery could get from
solar alone, what the household's use looks like against the plan, and the position at the end of a warranty. It adds
read commands for scripts and agents, and a separate local server with an interactive page.

**What P13 builds**
- core (pure): `core/der/explore.py`: the most a battery could charge from solar alone (§3.1), a solar-only dispatch
  summary (§3.2), the warranty view of a cash flow (§3.3), and the household view (§3.4).
- service: `services/whatif_live.py`: loads the reference year, tariffs, PV profile, STC rules and pricing once
  (`Household`), then `trial`, `sweep`, `charge` and `house` over it (§4). Kinds `whatif_trial`, `whatif_sweep`,
  `whatif_charge`, `whatif_house` (all v1).
- commands: `energatron whatif-try` and `energatron whatif-charge` (read paths, so `serve`'s JSON API and agents get
  them too), and `energatron whatif-serve` (§5, §6).
- adapter: `adapters/http/whatif_app.py` and the page's static files `adapters/http/static/whatif/` (§6).

**Not in P13:** writing `whatif.yaml` from the page (the page copies a candidate as text; the owner commits it); a
change to `energatron serve` (its pages stay server-rendered without script, P10 spec §6); an optimising dispatcher;
saving inputs anywhere but the browser's local storage; MCP tools (the read paths serve agents through the CLI).

**Facts it relies on** (checked 2026-12-07, structure only)
- `core.der.whatif.run(Inputs)` prices any `DerWhatifConfig` in memory; `Inputs` holds the config, tariffs, the one
  consumption register's rows over the reference window, the monthly periods, the PV profile, the STC rules, pricing.
- The stage's input paths: `data/marts/offers`, `data/interim/elec_interval_local`, `data/marts/usage_profile`,
  `data/raw/pv_pvgis`, `config/der_whatif.local`; the STC rules are package data `der_rules/au.yaml`.
- `dispatch.simulate`, `dispatch.default_policy`, `Policy`, `engine.charge_index`, `engine.prepare_usage`,
  `pv.pv_per_interval` and `finance.cash_flows` are public and pure.
- `adapters/http/security.py` holds the access checks with fixed `POST_PATHS` and one app policy; `server.py` binds,
  prepares a token and runs uvicorn for one app.

## 2. Order of work

| # | Sub-task | Builds | Sections |
|---|---|---|---|
| 1 | P13.2.1 Explore core | `core/der/explore.py`, its tests (incl. Hypothesis properties) | §3 |
| 2 | P13.2.2 Live service and read commands | `services/whatif_live.py`, the four kinds, `whatif-try`, `whatif-charge`, read paths, README, CHANGELOG | §4, §5 |
| 3 | P13.2.3 `whatif-serve` | `adapters/http/whatif_app.py`, generalised security and server, the static page, the command, README, CHANGELOG | §6 |
| 4 | P13.3.1 Acceptance (agent part) | §9's agent checks | §9 |
| 5 | P13.3.2 Owner: try it | open the page in the real workspace; back up | §9 |

## 3. Core (`core/der/explore.py`)

Pure functions over numpy arrays; no I/O.

### 3.1 Most charge from solar alone

`most_charge(load_kwh, pv_per_kwp, minutes, day, sizes, room_kwh, charge_kw, efficiency) → list[SizeCharge]`

- `day` numbers each interval's local day (0..D-1); `sizes` are panel kW; `room_kwh` is the usable capacity above the
  reserve; `efficiency` is the round trip.
- Per interval, for a size `k`: `pv = pv_per_kwp × k`; the source is `max(pv − load, 0)` ("surplus", the house first)
  or `pv` ("all"); into the cells `min(source, charge_kw × minutes / 60) × √efficiency`.
- Per day: the sum (uncapped) and `min(sum, room_kwh)` (capped); the day is full when the uncapped sum reaches
  `0.99 × room_kwh` (`room_kwh > 0`).
- The battery starts each day empty, takes no grid power and doesn't discharge during the day: an upper bound on what
  solar alone can put in, by construction.
- `SizeCharge(size, days: DayCharge arrays)`; `by_month(month_of_day)` averages them per month and over the year.
- Properties: the capped value never exceeds `room_kwh`; both grow with the size; "all" ≥ "surplus"; zero PV → zero.

### 3.2 Solar-only dispatch

`solar_only(base: Policy) → Policy`: grid charging off, the allowance unlimited, `pv_first` off, the hold kept (so the
battery doesn't discharge into a free window). `charge_summary(dispatch, pv, day, capacity, reserve, efficiency)` →
per day: solar into the battery (at the cells), peak state of charge, whether it reached full, discharge, spare solar
(export and curtailed); the caller averages by month.

### 3.3 Warranty view

`warranty(flows, years, discount_rate, cycles_per_year) → WarrantyView`: savings in years 1..`years`, position
(their sum plus year 0), discounted position, share of the cost recovered, whether it pays back, cycles by then.
`years` longer than the flows uses the flows it has. Cumulative and discounted cumulative series for a chart.

### 3.4 Household view

`house_view(usage, tariff, pv_per_kwp, month_of_interval, hour, season_months)`:
- per month: kWh per day, split by the tariff's energy-charge labels (`charge_index`, labels in tariff order), and PV
  per kWp per day;
- hourly average-day profiles (all year, summer, winter) of load and PV per kWp;
- daily-use bands of a given width, the last open-ended at the 98th percentile; median, mean, weekday and weekend
  means, the busiest and quietest months;
- the plan's charges: label, windows as text, first-block price, the share of the year's use in each; the cheapest
  window's hours and, when the tariff has a free-window allowance, the household's use in it and the days over it.

Built so in P13.2.1: §3.4 is a set of helpers (`daily_bands`, `charge_split`, `hourly`, `cheap_window`,
`window_hours`, `sum_by`, `mean_by`) that the service assembles, rather than one `house_view` function; the last daily
band starts at the band edge at or below the 98th percentile, so it always holds a day.

## 4. Service (`services/whatif_live.py`)

`Household.load(ctx, *, candidate: str | None = None)` reads, as the stage does: the tariffs mart, the local intervals
(exactly one consumption register), the usage summary's reference window, the newest landed PVGIS response, the STC
rules (package data), `params.yaml`'s pricing and, when present, `whatif.yaml` (the base config). Missing pipeline
outputs → `E_INVALID_INPUT` with `reason: "not_run"` and the input's name; no landed PVGIS response → systems with
panels can't be tried (`reason: "no_pv"`); `charge` and `house` still answer what needs no PV.

The input is a `der_whatif_config` v1 document with exactly one candidate and no scenarios (the command builds it from
`whatif.yaml` and its options; the page builds it from its form). Results, each a `ServiceResult`:

- `trial(household, config, warranty_years)` → `whatif_trial` v1: the window, the tariff, the PV used, the
  `CandidateResult` of the base scenario (as the stage computes it), the year table (flow, cumulative, discounted
  cumulative), the warranty view (§3.3), the year's energy totals from the monthly rows, and the checks
  `energy_balanced` and `soc_bounded`.
- `sweep(household, config, batteries, panels)` → `whatif_sweep` v1: the year-1 saving and its battery part, and the
  full-at-peak share, for each battery size and each panel size (panel sizes above 133% of the inverter are skipped).
- `charge(household, config, sizes)` → `whatif_charge` v1: §3.1 per size and month, both sources, capped and
  uncapped, with days full; and §3.2 for the config's candidate (absent without a battery or panels).
- `house(household, tariff)` → `whatif_house` v1: §3.4 for that tariff (a snapshot ID the mart has), the PV used, the
  tariffs the mart holds (ID, retailer, name), the reference window, and `whatif.yaml`'s first candidate (or the one
  named) as the starting values.

Read-only, no lock. The service writes nothing. Money as `Decimal` dollars where the stage's models use them.

## 5. Read commands

- `energatron whatif-try [--candidate ID] [--pv-kwp N] [--battery-kwh N] [--inverter-kw N] [--price N]
  [--price-basis net|gross] [--tariff ID] [--warranty-years N]`: `whatif.yaml`'s candidate (the first, or `--candidate`)
  with the options applied → `whatif_trial`. Without `whatif.yaml` → `E_INVALID_INPUT` (`reason: "no_config"`).
- `energatron whatif-charge [--candidate ID] [--sizes 5,6.6,10] [--battery-kwh N] [--source surplus|all]` →
  `whatif_charge` (both sources are always in the JSON; `--source` picks what the text shows). Up to five sizes.
- Both are read paths in `adapters/reads.py` (`WHATIF_TRY`, `WHATIF_CHARGE`), so `serve` answers
  `GET /api/v1/whatif-try` and `/api/v1/whatif-charge`; `--json` prints one envelope.

## 6. `energatron whatif-serve`

`energatron whatif-serve [--host H] [--port N] [--open] --json`: the interactive page for this workspace. Default
port 8766. It prints one `serve_result` line (the P10 kind, `allow_documents` false), then serves until Ctrl-C or
SIGTERM (exit 0). Read-only and lock-free like `serve`; it loads the `Household` once at start (a changed workspace needs
a restart, which the page says).

**Security** (P10 spec §5.4, unchanged rules, generalised code): the same `Host`, method, token/cookie and origin checks.
`security.middleware(access, post_paths=…, policy=…)` takes the routes that accept `POST` and the app's
Content-Security-Policy; `serve` passes its own as before. The what-if app's `POST` paths are its four compute routes;
its policy is `default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:;
form-action 'none'; frame-ancestors 'none'; base-uri 'none'`: no inline script or style, nothing from another host.
Bodies are capped at 1 MiB. Every answer is the CLI's envelope, redacted with the workspace's denylist.

**Routes**
- `GET /` the page; `GET /static/whatif.{js,css}` its files (package data, fixed names; nothing from the request).
- `GET /api/v1/whatif/house?tariff=ID` → `whatif_house`.
- `POST /api/v1/whatif/{trial,sweep,charge}` with `{"config": <der_whatif_config>, "warranty_years": N}`, and for
  sweep `batteries` and `panels`, for charge `sizes` → the kinds of §4.

**The page** (`static/whatif/index.html`, `whatif.js`, `whatif.css`; plain JavaScript, no framework, no build step, no
Node): the inputs on the left (system; costs as four lines less an installer discount, with whether rebates are already
off; plan and feed-in; warranty and finance; battery behaviour; rebates), kept in local storage; four tabs: **Results**
(tiles for the year-1 saving, cost after rebates, years to repay, the warranty-end position, NPV and IRR, battery use;
the cash position chart with the warranty marker; the monthly bill; the energy table; the cost and rebates table; the
size check), **Solar charge** (§3.1 for up to five sizes, a source switch, a "ignore the battery size" switch, a table;
and §3.2 below it), **Your house** (§3.4: tiles, the monthly use stacked by price period, the daily-use bands, the plan
table, the average day) and **How it's worked out**. Charts are SVG drawn by the script, one y-axis each, light and dark
from the same palette, a tooltip on every mark and a table view. "Copy as whatif.yaml candidate" copies the system as
YAML text. The page does no analysis: it sums the cost lines into the quoted price and draws what the API returns.

`--help` and every other command work without the web stack, as for `serve` (imported only when it runs).

## 7. Tests

- core: §3.1 properties (Hypothesis) and hand-checked cases (a day with a known surplus, the rate cap, the capacity
  cap, the reserve); §3.2 never imports from the grid into the battery; §3.3 against `finance.payback`; §3.4 bands and
  shares add up.
- service: on the generated workspace (`build_inputs("der_whatif")`): `trial` of a stage candidate equals the stage's
  base result for it; `sweep` is monotone in panel size for a solar-only system; `charge` rows per month and size;
  `house` shares sum to one; missing outputs → `not_run`.
- commands: `whatif-try --json` and `whatif-charge --json` envelopes; the read paths via `serve`'s API.
- `whatif-serve`: the app with the test client: no token → 401; a token in the query → 303 and the cookie; a
  cross-site `POST` → 403; `PUT` → 405; the CSP header; `/static/` names outside the two files → 404; a trial round
  trip; a bad config → 400 with `E_INVALID_INPUT` and the field.

## 8. Plan and D1 changes

- Plan rev 21: §15 gains the P13 row ("Interactive what-if: on-demand trial, sweep, solar-only charge and household
  views; `whatif-try`, `whatif-charge`, `whatif-serve`. Acceptance: the page recalculates in a generated workspace and
  the owner's workspace serves it, made concrete as the P13 spec §9"); §12's UI note: `whatif-serve` is the one page
  with a script, served by its own server; `serve` stays script-free.
- D1 rev 14: §2 gains `core/der/explore.py`, `services/whatif_live.py`, `adapters/http/{whatif_app.py,static/}`;
  §3 the what-if app is in `adapters.http` (the same import contracts); §5 the new kinds; §8.4 `whatif-serve` joins
  `serve` as the second command that serves after printing its result.

**Kinds added:** `whatif_trial`, `whatif_sweep`, `whatif_charge`, `whatif_house` (all v1). **Warnings, codes:** none
(`E_INVALID_INPUT` reasons `not_run`, `no_pv`, `no_config`).

## 9. Acceptance

**Agent** (P13.3.1): the standard checks pass; in a scratch `init --demo` workspace with a generated PVGIS response and
a `whatif.yaml`, after `run`: `whatif-try --json` and `whatif-charge --json` print one envelope each, and `whatif-try`'s
year-1 saving equals `whatif`'s for that candidate; `whatif-serve --port 0 --json` prints its address, the page and a
trial answer over HTTP with the token, a request without it gets 401, and Ctrl-C exits 0; in the owner's workspace the
two read commands answer (read-only) and the page loads; the privacy scan is clean.

**Owner** (P13.3.2): `energatron whatif-serve --open` in the workspace, try a system, compare with the prototype; back
up.

## 10. Open questions, decided

1. A separate server rather than a page in `serve`: keeps P10's script-free decision intact (the owner, 2026-12-07).
2. Input format: a `der_whatif_config` document, so the page, the CLI and the stage share one validated model.
3. Charge model for §3.1: an upper bound (start empty, no discharge), stated on the page; the dispatch view beside it.
4. Cost lines: the page's own (four lines less a discount); the API takes the price, as `whatif.yaml` does.
5. Household cache: loaded once per `whatif-serve` start; the CLI reads it per command.
6. Port: 8766 by default, next to `serve`'s 8765, so both can run at once.
