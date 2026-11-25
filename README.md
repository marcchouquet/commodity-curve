# commodity-curve

**When did the WTI futures curve pay a trader to store crude, in a tank or on a tanker?**

![WTI contango vs the cost of carry](docs/storage_economics.svg)

A small Python package that reads the NYMEX WTI curve the way a physical desk does:
term structure and regime, roll yield, cash-and-carry economics for onshore tanks and
floating storage on a VLCC, and the 3-2-1 crack spread. Inputs are free, public-domain
EIA series. Every figure on this page comes from `commodity-curve report` run on the
committed snapshot; the full output is in [docs/summary.md](docs/summary.md).

## Why it matters

The shape of the curve is the market's price for time. When the monthly contango is
larger than tank or freight cost plus financing, the trade is to buy prompt barrels, store
them and sell forward; when it is not, barrels move to buyers. The crack spread shows
whether refiners have the margin to keep taking crude while that decision is made.

## Method

- **Data.** Daily settlements of WTI contracts 1 to 4, front-month RBOB gasoline and NY
  Harbor ULSD futures, plus Brent and WTI spot, downloaded from eia.gov and joined on
  date. Days with a missing contract are dropped, never filled.
- **Term structure.** Spread = near minus far contract, so positive is backwardation and
  negative is contango. M1-M2 and M1-M4 in USD/bbl and annualised as
  (M1 - Mn) / M1 x 12 / (n - 1). The regime is read from the M1-M4 spread, with a
  +/-0.10 USD/bbl band classed as flat.
- **Roll yield.** ln(M1 / M2) x 12, the annualised gain a long front-month position makes
  from rolling into a cheaper second month (negative in contango). Percentage measures are
  left blank when M1 is not positive.
- **Storage economics.** Contango per month over a 3-month hold, (M4 - M1) / 3, against
  carry = storage cost + financing rate x M1 / 12. Onshore storage is a tank rate in
  USD/bbl/month; floating storage is a VLCC time-charter rate x 30 days / 2,000,000 bbl.
  A three-month hold is used rather than M1-M2 because storage is contracted for several
  months and the front spread is distorted around expiry. A calendar month pays when its
  average daily margin is positive; consecutive paying months form a window, ranked by
  cumulative margin (sum of monthly margins, USD/bbl). A sensitivity grid repeats the
  count across charter rates, tank rates and financing rates.
- **Crack spread.** (2 x RBOB + 1 x ULSD - 3 x WTI) / 3 in USD per barrel of crude, with
  product prices converted from USD/gal at 42 gallons per barrel.
- **Brent minus WTI.** Brent spot minus WTI Cushing spot. Within each storage window the
  report also shows Brent spot minus WTI contract 1, as a check on whether the contango was
  local to Cushing.

## Key results

Futures data run to 5 April 2024, spot data to 17 November 2026.

- **Last EIA futures day (5 April 2024).** WTI was in backwardation: M1-M4 +2.67 USD/bbl
  (+12.3% a year), roll yield +11.2% a year. Storage did not pay: margin -1.75 USD/bbl per
  month onshore and -1.85 floating. The 3-2-1 crack was 30.00 USD/bbl.
- **Regime, 1985-01-02 to 2024-04-05.** Backwardation on 49.4% of trading days, contango
  on 46.1%, flat on 4.5%.
- **Floating storage windows.** At 40,000 USD/day and 5% financing, floating storage paid
  in 41 of 472 months, in 14 windows. The largest by cumulative margin were Nov 2008 to
  May 2009 (6.97 USD/bbl), Mar to May 2020 (4.00) and Nov 2015 to Apr 2016 (2.16),
  followed by Feb to Apr 2015 (1.40) and Jan to Feb 2011 (1.35).
- **Freight decides most of it.** At 100,000 USD/day the count falls to 6 months (in
  2008, 2009, 2011 and 2020); at 150,000 USD/day to 3 months (two in 2009, one in 2020).
  Onshore storage at 0.50 USD/bbl/month and 5% paid in 51 months.
- **Cushing-specific contango.** In Jan to Feb 2011 Brent spot averaged 10.46 USD/bbl
  above WTI contract 1, and in Feb to Apr 2015 6.71 above. In the 2008-09, 2015-16 and
  2020 windows the gap was between -0.67 and +1.39. A wide gap means part of the WTI
  contango was local to the Cushing hub, so the floating-storage result for those two
  windows is the least reliable.
- **Crack spread.** Mean of daily values since October 2005: 19.34 USD/bbl. Highest
  monthly average 57.55 (Jun 2022), lowest 3.14 (Nov 2008).
- **Brent minus WTI, spot.** +3.41 USD/bbl on 17 November 2026, a mean of +9.05 over the
  last 365 days, and a widest monthly average of +27.32 (Sep 2011).

![WTI term structure and roll yield](docs/term_structure.svg)

![3-2-1 crack spread](docs/crack_spread.svg)

![Brent minus WTI spot](docs/brent_wti.svg)

## Assumptions and limitations

- **Futures end on 5 April 2024.** EIA's futures page states that later prices are not
  available, so the curve analytics stop there. `commodity-curve report --snapshot` accepts
  any CSV with the same columns, so a licensed feed can extend it.
- **Storage, freight and financing are assumptions, held constant.** Defaults are
  0.50 USD/bbl/month for tanks, 40,000 USD/day for a VLCC carrying 2.0 million bbl and 5%
  a year financing. They are round mid-cycle figures, not observed rates: VLCC rates rose
  sharply during the 2020 glut, and short-term interest rates were close to zero for much
  of 2009-2015 and 2020-2021. Use the sensitivity tables in the summary or the
  `--vlcc-rate`, `--tank-cost` and `--financing-rate` options.
- **Costs left out.** Bunkers while idle, insurance, port and transfer costs, freight to and
  from the storage location, minimum tank lease terms and crude losses. Margins are before
  these.
- **WTI is a landlocked price.** Floating storage is priced off the seaborne curve
  (Brent), whose futures EIA does not publish. The WTI curve is a proxy, weakest when the
  Brent-WTI spread is wide.
- **Four contracts.** The hold is capped at three months; floating-storage charters often
  run longer.
- **Expiry days stay in the averages.** On 20 April 2020 WTI contract 1 settled at
  -37.63 USD/bbl, which lifts the April 2020 monthly contango and crack. Percentage
  measures are blank that day and financing is floored at zero.
- **Contract timing.** Per EIA's definitions, WTI contract 1 expires three business days
  before the 25th of the month before delivery, while RBOB and heating oil contracts expire
  on the last business day of that month. For part of each month the crack compares
  different delivery months.
- **Distillate series.** EIA labels it "No. 2 Heating Oil". The NYMEX NY Harbor contract
  has specified ultra-low-sulphur diesel since the May 2013 delivery month, so the crack
  uses heating oil before then.
- **Gaps.** 595 days on which EIA has contract 1 but not all of contracts 2 to 4 are left
  out of the curve measures.
- **Roll yield** annualises a one-month slope; it describes the curve, not the return of a
  tradable index.

## How to run

```bash
pip install -e .
commodity-curve fetch     # optional: re-download from eia.gov into data/raw/ and rebuild data/eia_daily.csv
commodity-curve report    # write docs/*.svg and docs/summary.md from the snapshot
```

`report` runs offline on the committed snapshot. Other assumptions:
`commodity-curve report --vlcc-rate 80000 --tank-cost 0.75 --financing-rate 0.03`.
Development checks: `pip install -e .[dev]`, then `ruff check .` and `pytest`.

## Data source and licence

Source: U.S. Energy Information Administration, petroleum spot and futures prices,
retrieved 25 November 2026. EIA content is in the public domain
([EIA copyright and reuse policy](https://www.eia.gov/about/copyrights_reuse.php)); EIA
names NYMEX as the source of the futures prices.

| Column | EIA series | Description | Unit | Coverage |
|---|---|---|---|---|
| `wti_m1` .. `wti_m4` | `RCLC1` .. `RCLC4` | NYMEX WTI (Cushing) crude oil futures, contracts 1 to 4 | USD/bbl | 1983 or 1985 to 2024-04-05 |
| `rbob_m1` | `EER_EPMRR_PE1_Y35NY_DPG` | NYMEX NY Harbor RBOB regular gasoline futures, contract 1 | USD/gal | 2005-10-03 to 2024-04-05 |
| `ulsd_m1` | `EER_EPD2F_PE1_Y35NY_DPG` | NYMEX NY Harbor No. 2 heating oil (ULSD since 2013) futures, contract 1 | USD/gal | 1980-01-02 to 2024-04-05 |
| `brent_spot` | `RBRTE` | Europe Brent spot price FOB | USD/bbl | 1987-05-20 to 2026-11-17 |
| `wti_spot` | `RWTC` | WTI Cushing, Oklahoma spot price FOB | USD/bbl | 1986-01-02 to 2026-11-17 |

- Download URL for each series: `https://www.eia.gov/dnav/pet/hist_xls/<series>d.xls`,
  for example <https://www.eia.gov/dnav/pet/hist_xls/RCLC1d.xls>.
- Futures table: <https://www.eia.gov/dnav/pet/pet_pri_fut_s1_d.htm>; definitions:
  <https://www.eia.gov/dnav/pet/TblDefs/pet_pri_fut_tbldef2.asp>.
- Series history pages, for example <https://www.eia.gov/dnav/pet/hist/RCLC1D.htm>,
  <https://www.eia.gov/dnav/pet/hist/RBRTED.htm> and
  <https://www.eia.gov/dnav/pet/hist/RWTCD.htm>.

Code: MIT licence, see [LICENSE](LICENSE).

## Project layout

```
commodity-curve/
├── data/
│   └── eia_daily.csv        tidy daily snapshot, one column per series (raw/ is gitignored)
├── docs/                    charts (SVG) and summary.md written by `commodity-curve report`
├── src/commodity_curve/
│   ├── eia.py               series catalogue, download, .xls parsing, snapshot
│   ├── curve.py             spreads, annualised spreads, roll yield, regime
│   ├── storage.py           carry cost, storage margin, paying windows, sensitivity
│   ├── crack.py             3-2-1 crack spread
│   ├── charts.py            Altair charts rendered to SVG with vl-convert
│   ├── report.py            builds the charts and docs/summary.md
│   └── cli.py               `commodity-curve fetch` and `commodity-curve report`
├── tests/                   unit tests with hand-computed values, report smoke test
├── .github/workflows/ci.yml ruff and pytest on Python 3.11 and 3.12
└── pyproject.toml
```

## See also

[tanker-flows](https://github.com/marcchouquet/tanker-flows) tracks US Gulf crude export
tankers from AIS.
