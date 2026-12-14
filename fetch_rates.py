#!/usr/bin/env python3
"""Fetch the Mount Pleasant Power System residential rate and publish rates.json.

The utility publishes a Google Drive PDF linked from the Info -> Rates menu.
This script finds that link, downloads the PDF, extracts the residential block
with pdftotext, validates the values, and writes the small JSON document the
display fetches or receives through POST /rates.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

PAGE_URL = "https://www.mountpleasantpower.com/"
USER_AGENT = "thermostat-display-rates/1.0"
UTILITY = "Mount Pleasant Power System"

RATES_ANCHOR_RE = re.compile(
    r'href="(https://drive\.google\.com/file/d/[^"]+)"[^>]*>\s*Rates\s*<',
    re.IGNORECASE,
)
DRIVE_ID_RE = re.compile(r"/file/d/([^/]+)/")
EFFECTIVE_RE = re.compile(r"Rates for\s+([A-Za-z]+)\s+(\d{4})", re.IGNORECASE)
BILLING_DUE_RE = re.compile(
    r"billing statements due\s+([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})",
    re.IGNORECASE,
)
RESIDENTIAL_RE = re.compile(
    r"RESIDENTIAL SERVICE \(RS\)(.*?)(?=GENERAL POWER SERVICE|GENERAL POWER|Outdoor Lighting|\Z)",
    re.IGNORECASE | re.DOTALL,
)
CUSTOMER_CHARGE_RE = re.compile(
    r"Customer Charge\s+\$([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE
)
ENERGY_RATE_RE = re.compile(r"All kWh\s+\$([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)

MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


class RateError(RuntimeError):
    pass


def fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", "replace")


def fetch_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def find_rates_link(page_html: str) -> str:
    match = RATES_ANCHOR_RE.search(page_html)
    if not match:
        raise RateError("Rates link not found on the utility page")
    return match.group(1)


def drive_download_url(view_url: str) -> str:
    match = DRIVE_ID_RE.search(view_url)
    if not match:
        raise RateError("Google Drive file id not found in the Rates link")
    return f"https://drive.google.com/uc?export=download&id={match.group(1)}"


def pdf_to_text(pdf_bytes: bytes) -> str:
    if not pdf_bytes.startswith(b"%PDF"):
        raise RateError("Rates download is not a PDF")
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as handle:
        handle.write(pdf_bytes)
        path = Path(handle.name)
    try:
        result = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout
    except FileNotFoundError as exc:
        raise RateError("pdftotext is required; install poppler-utils") from exc
    finally:
        path.unlink(missing_ok=True)


def parse_rates(text: str) -> dict:
    block = RESIDENTIAL_RE.search(text)
    if not block:
        raise RateError("Residential Service block not found")
    charge = CUSTOMER_CHARGE_RE.search(block.group(1))
    rate = ENERGY_RATE_RE.search(block.group(1))
    if not charge or not rate:
        raise RateError("Residential customer charge or All kWh rate not found")

    customer_charge = float(charge.group(1))
    energy_rate = float(rate.group(1))
    if not 0.0 <= customer_charge <= 100.0:
        raise RateError(f"Customer charge out of range: {customer_charge}")
    if not 0.01 <= energy_rate <= 1.0:
        raise RateError(f"Energy rate out of range: {energy_rate}")

    effective_match = EFFECTIVE_RE.search(text)
    if effective_match and effective_match.group(1).lower() in MONTHS:
        effective = f"{effective_match.group(2)}-{MONTHS[effective_match.group(1).lower()]:02d}"
    else:
        raise RateError("Effective rate month not found")

    billing_due = ""
    due_match = BILLING_DUE_RE.search(text)
    if due_match and due_match.group(1).lower() in MONTHS:
        due = dt.date(
            int(due_match.group(3)),
            MONTHS[due_match.group(1).lower()],
            int(due_match.group(2)),
        )
        billing_due = due.isoformat()

    return {
        "customer_charge_usd": customer_charge,
        "energy_rate_usd_per_kwh": energy_rate,
        "effective": effective,
        "billing_due": billing_due,
    }


def build_document(page_url: str, rates_url: str, text: str, now: dt.datetime) -> dict:
    rates = parse_rates(text)
    return {
        "schema": 1,
        "utility": UTILITY,
        "effective": rates["effective"],
        "billing_due": rates["billing_due"],
        "residential": {
            "customer_charge_usd": rates["customer_charge_usd"],
            "energy_rate_usd_per_kwh": rates["energy_rate_usd_per_kwh"],
        },
        "source_url": rates_url,
        "fetched_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fetched_at_epoch": int(now.timestamp()),
        "page_url": page_url,
    }


def self_test() -> None:
    sample = Path(__file__).with_name("sample_rates.txt").read_text(encoding="utf-8")
    now = dt.datetime(2026, 12, 13, 22, 0, tzinfo=dt.timezone.utc)
    document = build_document(PAGE_URL, "https://drive.google.com/file/d/example/view", sample, now)
    residential = document["residential"]
    assert document["schema"] == 1
    assert document["effective"] == "2026-12", document["effective"]
    assert document["billing_due"] == "2027-01-22", document["billing_due"]
    assert abs(residential["customer_charge_usd"] - 30.06) < 1e-9
    assert abs(residential["energy_rate_usd_per_kwh"] - 0.112280) < 1e-9
    print("rates parser self-test: ok")
    print(json.dumps(document, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="parse the bundled text fixture")
    parser.add_argument("--page-url", default=PAGE_URL, help="utility page containing the Rates link")
    parser.add_argument("--out", default="rates.json", help="output JSON path")
    args = parser.parse_args()

    if args.self_test:
        self_test()
        return 0

    page = fetch_text(args.page_url)
    rates_url = find_rates_link(page)
    pdf = fetch_bytes(drive_download_url(rates_url))
    text = pdf_to_text(pdf)
    now = dt.datetime.now(dt.timezone.utc)
    document = build_document(args.page_url, rates_url, text, now)
    Path(args.out).write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(
        f"rates: {document['effective']} ${document['residential']['energy_rate_usd_per_kwh']:.6f}/kWh"
        f" + ${document['residential']['customer_charge_usd']:.2f}/mo -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RateError, OSError, subprocess.SubprocessError) as error:
        print(f"rates fetch failed: {error}", file=sys.stderr)
        raise SystemExit(1)
