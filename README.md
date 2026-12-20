# mpps-rates

Public rate feed for the Mount Pleasant Power System which powers my "Estimated Power Usage" widget on my DIY smart thermostat.

`fetch_rates.py` finds the utility's **Info -> Rates** PDF, extracts the
residential customer charge and per-kWh rate, and writes `rates.json`.
The GitHub Action runs on the first push, weekly, and on manual dispatch.

Raw feed:

```text
https://raw.githubusercontent.com/Llindley/mpps-rates/main/rates.json
```
