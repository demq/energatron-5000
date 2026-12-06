# Solar and battery what-if: a brief for a new phase

- **Created:** 2026-12-06
- **Status:** Draft. This is a brief, not a spec. A new phase needs the owner's approval (`/phase`), and its spec
  is drafted from this brief.
- **Builds on:**
  - D1, the core architecture spec (`../2026-10/2026-10-23_core-architecture-spec.md`), binding;
  - the P4 offers and engine spec (`../2026-11/2026-11-04_p4-offers-electricity-engine-spec.md`), for
    `core/engine.py` and `core/tariff.py`.
- **Privacy note:** contains no identifiers or usage figures, and nothing added to it may. The prototype it
  describes lives in the workspace and is never copied here: rewrite from this brief, with generated test
  fixtures.

## 1. Why

The owner evaluated buying rooftop solar and a home battery with throwaway scripts in the workspace. The questions
are general, so the tool could answer them for any household:

- What would my bill be with X kW of panels and a Y kWh battery, on my real interval data and a given plan?
- Is it worth it after rebates: IRR, NPV against a chosen discount rate (for example a mortgage-offset rate), and
  payback?
- How sensitive is that to the price, to the plan changing (for example losing a free-power window), and to the
  rebate step dates?
- How do several quoted packages (different kW, kWh, inverter and price) compare?

The prototype showed which parts are generic and which modelling choices matter. This brief records both.

## 2. What the prototype did (scope to rebuild)

1. **PV profile.** Hourly PVGIS output (W per kWp) for a location, tilt, azimuth and losses. It was fetched once and
   saved as JSON, then spread evenly across each hour's 5-minute intervals and scaled by system kW.
2. **Dispatch simulation.** For each interval of real load, a battery state of charge (SoC) evolves under a fixed
   policy:
   - Solar serves the house first. Surplus charges the battery and the rest is exported, up to an export limit.
   - Inside a cheap or free window, the battery also charges from the grid, limited by the grid charge power, the
     remaining daily free allowance and the room left.
   - **DC coupling matters.** Solar charging and grid charging are separate limits. Solar comes in on the
     battery's DC side and doesn't count against the grid charge limit or the main switch. Capping both with one
     limit understated the bill savings, and the prototype's first version got this wrong.
   - In a free window, solar should go to the battery first and the house should run on free grid power
     (`pv_first_in_window`).
   - The battery discharges to cover house load only outside a "hold" window, typically the cheap window up to
     the peak.
   - Round-trip efficiency is split evenly between charge and discharge, as √η each way.
   - Optional reserve: a minimum SoC kept for backup.
   - Outputs per interval are grid import, export and SoC. Monthly summaries: solar to battery, grid to battery,
     discharge, export, and the share of days the battery is full at the start of peak.
3. **Pricing.** Import was priced with the plan's time-of-use rates, daily free allowance, supply charge and
   discount. Export was priced with a time-varying feed-in rate. The prototype hard-coded one plan; the tool should
   use `core/engine.py` instead (§4).
4. **Rebates (Australia).** Small-scale technology certificates (STCs) at a market price per STC:
   - **Battery** (Cheaper Home Batteries):
     - STCs per kWh by install date; the factor steps down on set dates.
     - Tapered by capacity: full rate for the first 14 kWh, 60% for 14–28 kWh, 15% for 28–50 kWh, nothing above.
     - Rounded down to whole certificates.
     - Requires solar installed with or before the battery.
   - **Solar** (SRES): kW × zone rating × deeming years, where deeming years fall each year to the scheme's end.
     The zone comes from the postcode.
   - These values are public and change by date, so they belong in a dated YAML file (for example in
     `regions/`), not in code.
5. **Finance.**
   - Annual cash flows: year-1 saving, escalated by an energy-price inflation rate.
   - Solar saving degrades by a panel rate each year over its life.
   - Battery saving fades by a rate each year over its life, then stops. There is no residual value.
   - Optional inverter replacement cost in a given year.
   - Output: IRR by bisection, NPV at a discount rate, simple and discounted payback.
   - The solar and battery parts of the saving are separated by simulating solar alone, so they can degrade at
     different rates.
6. **Scenarios.** Price multipliers (low and high), flat prices, a "plan changes" variant priced on another
   tariff, and alternative rebate dates.

## 3. Lessons from the prototype (keep these)

- **Grid refilling is not what limits a cheap-window battery.** The limit is the load outside the cheap window. A
  battery sized beyond that load sits full every day. Report "full at peak start" so the owner can see oversizing.
- **Extra solar on a free-midday plan is insurance, not profit.** Midday solar mostly displaces free grid power,
  and exports earn little. Always price a "free window removed" scenario next to the base case.
- **Export limits and the 133% panel-to-inverter rule** bound panel kW per inverter. Validate them as inputs; don't
  compute around them.
- **Interval alignment.** PVGIS timestamps are UTC, with hh:30 representing the hour hh to hh+1. Leap days need a
  fallback (the prototype used 28 Feb). PV must be joined on `utc_start`, not local time.
- **Scratch scripts saved state to JSON** that later scripts depended on, and one of those files went missing. In
  the tool, every stage reads its inputs and writes a typed persisted document, as D1 already requires.

## 4. How it would fit the tool (proposal, for the spec to decide)

| Piece | Layer | Notes |
|---|---|---|
| PV profile model and normaliser | `core/` (pure) | `pv_profile(hourly W/kWp, intervals) → kWh per kWp per interval`. Data: a persisted `pv_profile` document (kind, schema_version, source, location rounded to about 0.1°, tilt, azimuth, losses, year). |
| PVGIS fetch | `adapters/sources/` | One HTTP GET to the EU JRC PVGIS API (`seriescalc`, hourly). The location is private: take it from `private/config.toml` and keep it out of every output and log, like the postcode in `fetch_offers`. Land the response through `land` like other sources. |
| Dispatch simulator | `core/` (pure, numpy) | `simulate(load, pv, system, policy) → (import, export, soc)` arrays per interval. `system`: panel kW, usable kWh, charge kW from solar, charge kW from grid, discharge kW, efficiency, export limit, reserve. `policy`: grid-charge windows and daily allowance, hold windows, `pv_first_in_window`. Derive the policy's default windows from the tariff (its cheapest and free windows) so users don't retype them. |
| Pricing the result | existing `core/engine.py` | Price the simulated import series with `price()`: build a `Usage` from the modified series. **Gap:** the engine prices one register, and CDR feed-in maps to `feed_in_unpriced`. Export pricing (time-varying feed-in) is new work; the spec decides whether it extends `Tariff`, or adds a second, export register. |
| Rebate rules | `regions/*.yaml` + `core/` | Dated STC factors, taper bands, deeming years by install year, zone ratings and STC price as data. `core` functions compute the battery and solar STCs for a given install date. |
| Finance | `core/` (pure) | Cash flows, IRR, NPV, paybacks. No I/O. |
| Service and CLI | `services/`, `adapters/cli` | Takes candidate systems (kW, kWh, inverter kW, price, install date) from a workspace YAML, for example `config/der_candidates.yaml`. Writes a `der_whatif` report document (monthly bills, battery stats, finance, scenarios). `energatron whatif --json`, plus an HTML or markdown report like the recommendation report. |
| Web UI and agent read path | later | A read path in `adapters/reads.py` so the MCP and HTTP layers can show it. |

**Tests (generated fixtures only):**
- Synthetic load and PV series with hand-checkable answers: a battery that exactly covers evening load, export cap
  binding, an allowance exhausted mid-window, reserve respected.
- The DC-coupling case: solar charging plus grid charging above the grid limit in one interval.
- STC taper boundaries (14, 28, 50 kWh), rounding, and date steps.
- IRR and NPV against known cash flows.
- A property test: SoC stays within 0..capacity.

## 5. Open questions for the spec

1. Export pricing: extend `Tariff` with feed-in charges, or price export as a separate register?
2. Should the simulator optimise dispatch (a linear program over each day) or keep the rule-based policy? The rule
   policy is explainable and was adequate. An optimiser would show the upper bound.
3. How far to model EV charging interacting with the main-switch limit (a site import cap)?
4. Which battery warranty terms are inputs (throughput limit, retention), so a candidate can be flagged when its
   expected cycling exceeds them?
5. Is a candidate's price GST-inclusive and net of STCs (installers usually quote it that way), or gross with
   rebates computed by the tool? Support both, and show which was used.

## 6. Not in scope

- Installer selection, quotes or contact data (owner-specific; workspace only).
- Hosted services (P11 was declined).
- Any figure from the owner's prototype results.
