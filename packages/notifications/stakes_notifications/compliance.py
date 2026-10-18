"""Jurisdiction and consent helpers used by notification eligibility checks."""

from __future__ import annotations

import calendar
import re
from datetime import datetime
from typing import Literal

Jurisdiction = Literal["eu_eea_uk", "ca", "us", "other", "unknown"]
GdprLawfulBasis = Literal["consent", "legitimate_interest", "contract", "unknown"]
CaslConsentType = Literal["express", "implied", "unknown"]
ListKind = Literal["system", "custom"]
ListCategory = Literal[
    "trading_activity",
    "strategy_alerts",
    "product",
    "marketing",
]

EU_EEA_UK_COUNTRY_CODES = frozenset(
    {
        "AT",
        "BE",
        "BG",
        "HR",
        "CY",
        "CZ",
        "DK",
        "EE",
        "FI",
        "FR",
        "DE",
        "GR",
        "HU",
        "IE",
        "IT",
        "LV",
        "LT",
        "LU",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SK",
        "SI",
        "ES",
        "IS",
        "LI",
        "NO",
        "GB",
    }
)

# ISO 3166-1 alpha-2 values.  Keeping this local avoids a new runtime
# dependency for request validation and lets imports use the same rule.
ISO_COUNTRY_CODES = frozenset(
    """
    AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI
    BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN
    CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK
    FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM
    HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN
    KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK
    ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP
    NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW
    SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF
    TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI
    VN VU WF WS YE YT ZA ZM ZW
    """.split()
)

_REGION_CODE = re.compile(r"^[A-Z]{2}-[A-Z0-9]{1,3}$")


class ComplianceValueError(ValueError):
    """A compliance field does not use one of the supported values."""


def normalize_country_code(value: str | None) -> str | None:
    """Validate and normalize an optional ISO 3166-1 alpha-2 code."""

    if value is None or not value.strip():
        return None
    code = value.strip().upper()
    if code not in ISO_COUNTRY_CODES:
        raise ComplianceValueError("Country code must use ISO 3166-1 alpha-2.")
    return code


def normalize_region_code(
    value: str | None,
    *,
    country_code: str | None = None,
) -> str | None:
    """Validate the portable shape of an optional ISO 3166-2 region code."""

    if value is None or not value.strip():
        return None
    code = value.strip().upper()
    if not _REGION_CODE.fullmatch(code):
        raise ComplianceValueError("Region code must use ISO 3166-2 format.")
    normalized_country = normalize_country_code(country_code)
    if normalized_country is not None and not code.startswith(f"{normalized_country}-"):
        raise ComplianceValueError("Region code must match the country code.")
    return code


def jurisdiction_for_country(country_code: str | None) -> Jurisdiction:
    """Map a country code to the notification compliance jurisdiction."""

    normalized = normalize_country_code(country_code)
    if normalized is None:
        return "unknown"
    if normalized in EU_EEA_UK_COUNTRY_CODES:
        return "eu_eea_uk"
    if normalized == "CA":
        return "ca"
    if normalized == "US":
        return "us"
    return "other"


def implied_consent_expiry(
    started_at: datetime,
    implied_basis: str,
) -> datetime | None:
    """Return the CASL expiry for a recognized implied-consent basis."""

    if implied_basis == "existing_business_relationship_purchase":
        return _add_months(started_at, 24)
    if implied_basis == "existing_business_relationship_inquiry":
        return _add_months(started_at, 6)
    return None


def compliance_skip_reason(
    *,
    enforce: bool,
    list_kind: ListKind,
    list_category: ListCategory,
    jurisdiction: Jurisdiction,
    gdpr_lawful_basis: GdprLawfulBasis,
    casl_consent_type: CaslConsentType,
    casl_implied_consent_expires_at: datetime | None,
    now: datetime,
) -> str | None:
    """Return an eligibility skip reason when optional enforcement blocks mail."""

    if not enforce or list_kind != "custom":
        return None
    if jurisdiction == "ca":
        if (
            casl_consent_type == "implied"
            and casl_implied_consent_expires_at is not None
            and casl_implied_consent_expires_at <= now
        ):
            return "skipped_consent_expired"
        if casl_consent_type == "unknown":
            return "skipped_consent_unknown"
    if (
        jurisdiction == "eu_eea_uk"
        and list_category == "marketing"
        and gdpr_lawful_basis == "unknown"
    ):
        return "skipped_consent_unknown"
    return None


def _add_months(value: datetime, months: int) -> datetime:
    target_month = value.month - 1 + months
    target_year = value.year + target_month // 12
    target_month = target_month % 12 + 1
    target_day = min(value.day, calendar.monthrange(target_year, target_month)[1])
    return value.replace(year=target_year, month=target_month, day=target_day)
