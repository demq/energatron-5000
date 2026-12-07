# Interactive solar and battery what-if: a brief for a new phase

- **Created:** 2026-12-07
- **Status:** Planned as P13 on the owner's instruction of 2026-12-07 ("implement it and commit / push it"), with
  Part B as a separate server so no approved decision changes (§4). The spec is
  [`2026-12-07_p13-interactive-whatif-spec.md`](2026-12-07_p13-interactive-whatif-spec.md).
- **Builds on:**
  - D1, the core architecture spec (`../2026-10/2026-10-23_core-architecture-spec.md`), binding;
  - the P12 spec (`2026-12-06_p12-solar-battery-whatif-spec.md`): `core/der/{pv,dispatch,whatif,rebates,finance}`;
  - the P10 spec (`../2026-11/2026-11-14_p10-local-web-ui-spec.md`): `energatron serve`, its security rules and pages.
- **Privacy note:** contains no identifiers or usage figures, and nothing added to it may. The prototype it
  describes lives in the workspace and is never copied here: rewrite from this brief, with generated test fixtures.

## 1. Why

P12 prices candidates that are written into `whatif.yaml`, committed and run through the pipeline. That suits a
recorded decision but not the step before it: trying sizes and prices while a quote is on the table. The owner
built a workspace prototype, a local page that recalculates as the inputs change, on top of the P12 core with no
change to it. It answered questions the stage can't yet:

- With these panels, this battery, this inverter and these prices, what is the year-1 saving, the payback, the
  position at the end of the warranty (an input) and over the look-ahead?
- Is the quoted price before or after the STC discount, and is there an installer discount on top?
- How full could the battery get from solar alone, on an average day of each month, for several panel sizes?
- What does the household actually use: by month split into the plan's price periods, by hour, and how the days
  spread across bands of daily use?

## 2. What the prototype does (scope to rebuild)

1. **One-candidate what-if from inputs.** Turn the inputs (sizes, powers, efficiency, reserve, four cost lines less
   an installer discount, price basis, install date, plan, feed-in windows and rates, finance, warranty years) into
   an in-memory `der_whatif_config` and run `core.der.whatif.run`; add warranty-end figures from the cash flows
   (savings, position, share recovered, cycles). No file is written and nothing is committed.
2. **Size check.** The year-1 saving across a list of battery sizes and of panel sizes (capped at the 133% rule).
3. **Most charge from solar alone** (new core function). Per day: the battery starts empty, takes no grid power and
   doesn't discharge; each interval's charge is `min(source, solar_charge_kw × h) × √η`, where the source is the PV
   left after the load or all the PV; the day's total is capped at the usable capacity above the reserve. Return per
   month and per panel size the average-day charge (capped and uncapped), the share of days it fills, and the PV.
   Pure array code, no dispatch needed; fast enough to run on each input change.
4. **Solar-only dispatch.** `dispatch.simulate` with grid charging off and the tariff's hold kept: per month the
   charge, the peak state of charge, days full, discharge and spare solar.
5. **House context.** Per month the average daily use split by the plan's charge labels (`engine.charge_index`),
   the hourly profile by season, daily-use bands, the plan's charges and windows with each one's share of use, the
   free-window allowance against the household's use, and the PV yield per kWp.

## 3. Proposed split

**Part A: core, service and read paths (within the approved decisions).**
- `core/der/solar_charge.py`: §2.3 and §2.4 as pure functions, with property tests (monotone in panel size, never
  above capacity when capped, zero with no PV).
- `services/whatif_live.py`: §2.1, §2.2 and §2.5 from a candidate passed in, not from `whatif.yaml`.
- `energatron whatif charge --sizes … [--battery … --solar-charge-kw …] --json` and `energatron whatif try …`
  read paths, so agents, MCP and `GET /api/v1/…` get the answers without a page. New result kinds, v1.

**Part B: the interactive page, on its own server.**
- `energatron whatif-serve` runs a second local server (its own port) with one page that has a small script (no
  framework, no Node, no CDN, hand-drawn SVG, light and dark) and compute-only `POST` routes. It reuses `serve`'s access
  checks (loopback, per-launch token, Host and origin) with its own `POST` routes and Content-Security-Policy; the
  script and stylesheet are package files, never inline.
- Tabs: Results, Solar charge, Your house, How it's worked out; inputs kept in the browser's local storage.
- "Copy as whatif.yaml candidate" turns a tried system into a committed candidate for the recorded report.

## 4. Decisions

`energatron serve` stays as P10 approved it: server-rendered pages without script, `POST` only on the gas bill check.
The owner chose (2026-12-07) a separate server for the interactive page instead of changing `serve`. The plan's
languages rule already allows a browser script that does no analysis. The P12 spec's "no web pages" was P12's scope.

## 5. Done when (sketch)

- Part A: the standard checks pass; the read paths answer in a scratch `init --demo` workspace with a generated PVGIS
  response; the README's what-if section shows the new commands.
- Part B: the page recalculates on input change in a scratch demo workspace; the P10 security tests cover the new
  routes (no token → 401, cross-site `POST` → 403, a `GET` on them → 405); the workspace is unchanged afterwards.
