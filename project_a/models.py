"""The common interface shared by all three tax implementations.

Every implementation takes a validated `TaxInput` and returns a `ComparisonResult`
holding one `RegimeResult` per regime. Because the output shape is identical,
results can be compared field by field (Phase 3 measurements) without any
implementation-specific glue — and without "fixing" one to match another.

Money is represented as whole rupees (int) at the interface. Implementations may
use Decimal internally; the interface fields are what gets compared.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Protocol

MAX_AMOUNT = 10_000_000_000  # Rs 1,000 crore — sanity bound against unit errors (e.g. paise vs rupees)


class InputError(ValueError):
    """Raised when a TaxInput is invalid. The message is user-facing."""


class AgeCategory(str, Enum):
    BELOW_60 = "below_60"
    SENIOR_60_TO_79 = "60_to_79"
    SUPER_SENIOR_80_PLUS = "80_plus"

    @classmethod
    def from_age(cls, age: int) -> "AgeCategory":
        if age < 0 or age > 125:
            raise InputError(f"age {age} is not plausible")
        if age >= 80:
            return cls.SUPER_SENIOR_80_PLUS
        return cls.SENIOR_60_TO_79 if age >= 60 else cls.BELOW_60


@dataclass(frozen=True)
class TaxInput:
    """Annual figures for one resident salaried individual, FY under consideration.

    gross_salary       : total annual salary (including the HRA component), before any exemption
    age_category       : drives old-regime slabs and the 80D self limit
    basic_salary       : basic + DA forming part of retirement benefits (the 'salary' for HRA, Rule 2A)
    hra_received       : HRA paid by the employer during the year
    rent_paid          : rent actually paid during the year
    metro_city         : rented home in Delhi, Mumbai, Kolkata or Chennai (50% vs 40% limit)
    section_80c        : aggregate 80C-eligible payments (EPF, PPF, ELSS, LIC, principal...)
    section_80ccd_1b   : own additional NPS contribution
    health_insurance_self    : 80D premium for self / spouse / children
    health_insurance_parents : 80D premium for parents
    parents_senior_citizen   : any parent covered is 60+ (raises parents' 80D limit)
    home_loan_interest : interest on loan for a self-occupied house (s.24(b))
    """

    gross_salary: int
    age_category: AgeCategory
    basic_salary: int = 0
    hra_received: int = 0
    rent_paid: int = 0
    metro_city: bool = False
    section_80c: int = 0
    section_80ccd_1b: int = 0
    health_insurance_self: int = 0
    health_insurance_parents: int = 0
    parents_senior_citizen: bool = False
    home_loan_interest: int = 0

    MONEY_FIELDS = ("gross_salary", "basic_salary", "hra_received", "rent_paid", "section_80c", "section_80ccd_1b",
                    "health_insurance_self", "health_insurance_parents", "home_loan_interest")

    def __post_init__(self) -> None:
        if not isinstance(self.age_category, AgeCategory):
            try:
                object.__setattr__(self, "age_category", AgeCategory(self.age_category))
            except ValueError as exc:
                raise InputError(f"age_category must be one of {[a.value for a in AgeCategory]}") from exc
        for name in self.MONEY_FIELDS:
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int):
                raise InputError(f"{name} must be a whole number of rupees, got {v!r}")
            if v < 0:
                raise InputError(f"{name} cannot be negative ({v})")
            if v > MAX_AMOUNT:
                raise InputError(f"{name}={v} exceeds Rs {MAX_AMOUNT:,}; check the units")
        for name in ("metro_city", "parents_senior_citizen"):
            if not isinstance(getattr(self, name), bool):
                raise InputError(f"{name} must be true/false")
        if self.gross_salary == 0:
            raise InputError("gross_salary must be greater than zero")
        if self.basic_salary > self.gross_salary:
            raise InputError("basic_salary cannot exceed gross_salary")
        if self.hra_received > self.gross_salary:
            raise InputError("hra_received cannot exceed gross_salary")
        if self.basic_salary + self.hra_received > self.gross_salary:
            raise InputError("basic_salary + hra_received cannot exceed gross_salary")
        if self.hra_received > 0 and self.rent_paid > 0 and self.basic_salary == 0:
            raise InputError("basic_salary is needed to compute the HRA exemption")

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["age_category"] = self.age_category.value
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "TaxInput":
        known = {f for f in cls.__dataclass_fields__}
        unknown = set(d) - known
        if unknown:
            raise InputError(f"unknown input fields: {sorted(unknown)}")
        return cls(**d)


# ------------------------------------------------------------------ outputs
@dataclass
class Step:
    """One line of the explanation. `clause` is the legal provision the amount comes from."""

    key: str
    label: str
    amount: int
    clause: str
    detail: str = ""


# The fields every implementation must produce, per regime. Phase 3 compares these.
COMPARABLE_FIELDS = (
    "hra_exemption", "standard_deduction", "house_property_loss", "gross_total_income",
    "deduction_80c", "deduction_80ccd_1b", "deduction_80d", "total_deductions", "taxable_income",
    "tax_on_slabs", "rebate_87a", "surcharge", "cess", "total_tax",
)


@dataclass
class RegimeResult:
    regime: str  # "old" | "new"
    hra_exemption: int = 0
    standard_deduction: int = 0
    house_property_loss: int = 0
    gross_total_income: int = 0
    deduction_80c: int = 0
    deduction_80ccd_1b: int = 0
    deduction_80d: int = 0
    total_deductions: int = 0
    taxable_income: int = 0
    tax_on_slabs: int = 0
    rebate_87a: int = 0
    surcharge: int = 0
    cess: int = 0
    total_tax: int = 0
    steps: list[Step] = field(default_factory=list)

    def comparable(self) -> dict[str, int]:
        return {f: getattr(self, f) for f in COMPARABLE_FIELDS}


@dataclass
class ComparisonResult:
    implementation: str  # "rules" | "llm_query_time" | "compiled_rules"
    old: RegimeResult
    new: RegimeResult
    recommended: str  # "old" | "new" | "either"
    savings: int
    explanation: str
    meta: dict[str, Any] = field(default_factory=dict)  # latency, tokens, rule version, consistency issues...

    def comparable(self) -> dict[str, Any]:
        return {"old": self.old.comparable(), "new": self.new.comparable(), "recommended": self.recommended}


def recommend(old_total: int, new_total: int) -> tuple[str, int]:
    """Lower total tax wins. Shared policy, not tax law, so it lives at the interface."""
    if old_total == new_total:
        return "either", 0
    return ("old", new_total - old_total) if old_total < new_total else ("new", old_total - new_total)


class TaxCalculator(Protocol):
    name: str

    def calculate(self, inp: TaxInput) -> ComparisonResult: ...
