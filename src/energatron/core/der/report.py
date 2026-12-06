"""The what-if report page (P12 spec §9.5), built from the `der_whatif` document alone.

`render(document)` is pure: one self-contained HTML string, one inline `<style>`, no script and no network asset. It
holds the household's bills, so it is private data and lives only in the workspace. Every text goes through `esc`.
"""

from collections.abc import Sequence
from decimal import Decimal
from typing import Final

from energatron.core.charts import esc
from energatron.core.models.der import BASE_SCENARIO, CandidateResult, DerWhatif

TITLE: Final = "Solar and battery what-if"
NOTES: Final = (
    "A battery that is full at the start of the peak on most days is larger than the load it can serve after the cheap "
    "window: the extra capacity sits unused.",
    "On a plan with free midday power, extra panels mostly displace free grid power and earn little from exports: "
    "compare a scenario without the free window before buying for it.",
    "Savings are against the same plan with no system, over the reference year, priced by the same engine as the "
    "recommendation. Rebates are small-scale technology certificates at the STC price given.",
)
_CSS: Final = (
    "body{margin:0 auto;max-width:72rem;padding:1.5rem;font-family:system-ui,-apple-system,'Segoe UI',sans-serif;"
    "color:#1d1d1f;background:#fff}h1{font-size:1.6rem}h2{font-size:1.2rem;margin-top:2rem}"
    "table{border-collapse:collapse;width:100%;margin:.5rem 0;font-variant-numeric:tabular-nums}"
    "th,td{border-bottom:1px solid #ddd;padding:.3rem .5rem;text-align:right}"
    "th:first-child,td:first-child{text-align:left}"
    ".muted{color:#666}@media(prefers-color-scheme:dark){body{background:#111;color:#eee}th,td{border-color:#333}"
    ".muted{color:#aaa}}"
)


def _money(value: Decimal | float | None) -> str:
    if value is None:
        return "-"
    return f"${float(value):,.0f}"


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


def _years(value: float | None) -> str:
    return "never" if value is None else f"{value:.1f}"


def _table(head: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    header = "".join(f"<th>{esc(cell)}</th>" for cell in head)
    body = "".join("<tr>" + "".join(f"<td>{esc(cell)}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table>"


def _summary_row(result: CandidateResult) -> list[str]:
    system = f"{result.system.pv_kwp:g} kW / {result.system.battery_kwh:g} kWh"
    if result.status != "priced" or result.annual is None or result.finance is None or result.rebates is None:
        return [result.candidate, system, f"not priced: {result.reason}", "", "", "", "", "", ""]
    full_at_peak = result.battery.full_at_peak_share if result.battery is not None else None
    return [
        result.candidate,
        system,
        _money(result.rebates.net),
        _money(result.annual.saving_total),
        _pct(result.finance.irr),
        _money(result.finance.npv),
        _years(result.finance.payback_years),
        _years(result.finance.discounted_payback_years),
        _pct(full_at_peak),
    ]


def render(document: DerWhatif) -> str:
    """The page for one `der_whatif` document."""
    parts = [f"<h1>{esc(TITLE)}</h1>"]
    if document.status == "no_config":
        parts.append(
            "<p>No what-if is configured. Write <code>config/der_whatif.local/whatif.yaml</code> "
            "(its README shows how), then run the pipeline.</p>"
        )
    else:
        parts.append(
            f"<p class='muted'>Reference year {esc(str(document.window_start))} to {esc(str(document.window_end))}; "
            f"base plan {esc(document.tariff or '')}; STC rules checked {esc(str(document.rules_checked))}.</p>"
        )
        head = ["Candidate", "System", "Net cost", "Year-1 saving", "IRR", "NPV", "Payback (yrs)",
                "Discounted payback", "Full at peak"]  # fmt: skip
        for scenario in document.scenarios:
            rows = [_summary_row(result) for result in document.results if result.scenario == scenario]
            parts.append(f"<h2>Scenario: {esc(scenario)}</h2>{_table(head, rows)}")
        parts.append("<h2>Monthly bills, base scenario</h2>")
        for result in document.results:
            if result.scenario != BASE_SCENARIO or not result.monthly:
                continue
            rows = [
                [
                    row.month,
                    _money(row.baseline),
                    _money(row.full),
                    f"{row.import_kwh:,.0f}",
                    f"{row.export_kwh:,.0f}",
                    f"{row.pv_kwh:,.0f}",
                    f"{row.discharge_kwh:,.0f}",
                    _pct(row.full_at_peak_share),
                ]
                for row in result.monthly
            ]
            head = ["Month", "Bill now", "Bill with system", "Import kWh", "Export kWh", "Solar kWh", "Battery out kWh",
                    "Full at peak"]  # fmt: skip
            parts.append(f"<h3>{esc(result.candidate)}</h3>{_table(head, rows)}")
        if document.pv is not None:
            pv = document.pv
            parts.append(
                f"<p class='muted'>Solar: PVGIS {pv.start_year}-{pv.end_year}, tilt {pv.tilt:g}°, azimuth "
                f"{pv.azimuth:g}°, losses {pv.loss_pct:g}%.</p>"
            )
    parts.append("<h2>Reading this</h2><ul>" + "".join(f"<li>{esc(note)}</li>" for note in NOTES) + "</ul>")
    body = "".join(parts)
    return (
        f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{esc(TITLE)}</title>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'><style>{_CSS}</style></head>"
        f"<body>{body}</body></html>\n"
    )
