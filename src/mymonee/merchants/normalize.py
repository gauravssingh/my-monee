"""Merchant normalization stubs — Phase 4."""

from __future__ import annotations

import re


def normalize_merchant(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().upper()
    if "RASMEC" in cleaned:
        return "SBI Car Loan"
    if "NATURALS KOMPALLY" in cleaned or "NATURALS ICE CREAM" in cleaned:
        return "Naturals Ice Cream"
    if cleaned == "APPLE ICLOUD+":
        return "Apple iCloud+"
    if cleaned == "APPLE TV":
        return "Apple TV"
    cleaned = re.sub(r"^(RAZ\*|PYU\*|PAYTM\*|GPAY\*)", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.title() if cleaned else None
