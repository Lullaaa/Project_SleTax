from typing import Literal
from langchain_core.tools import tool

DISCLAIMER = (
    "Calculated strictly under Federal Income Tax Proclamation No. 979/2016. "
    "Note: Later amendments (such as Income Tax Amendment Proclamation No. 1395/2025) "
    "revised certain brackets and rates; verify current filing obligations with MOR."
)

# Schedule A: Monthly Employment Income Tax Brackets (Proclamation No. 979/2016, Article 11)
MONTHLY_EMPLOYMENT_BRACKETS = [
    (600.0, 0.00, 0.00),
    (1650.0, 0.10, 60.00),
    (3200.0, 0.15, 142.50),
    (5250.0, 0.20, 302.50),
    (7800.0, 0.25, 565.00),
    (10900.0, 0.30, 955.00),
    (float("inf"), 0.35, 1500.00),
]

# Schedule B & C: Annual Individual Tax Brackets (Proclamation No. 979/2016, Articles 14 & 19)
ANNUAL_INDIVIDUAL_BRACKETS = [
    (7200.0, 0.00, 0.00),
    (19800.0, 0.10, 720.00),
    (38400.0, 0.15, 1710.00),
    (63000.0, 0.20, 3630.00),
    (93600.0, 0.25, 6780.00),
    (130800.0, 0.30, 11460.00),
    (float("inf"), 0.35, 18000.00),
]

SCHEDULE_D_RATES = {
    "royalties": (0.05, "Article 54"),
    "dividends": (0.10, "Article 55"),
    "interest_savings": (0.05, "Article 56(1)(a)"),
    "interest_other": (0.10, "Article 56(1)(b)"),
    "games_of_chance": (0.15, "Article 57"),
    "casual_rental": (0.15, "Article 58"),
    "capital_gain_immovable": (0.15, "Article 59 (Class A asset)"),
    "capital_gain_shares_bonds": (0.30, "Article 59 (Class B asset)"),
    "undistributed_profit": (0.10, "Article 61"),
    "repatriated_profit": (0.10, "Article 62"),
}


def _apply_progressive_brackets(income: float, brackets: list[tuple[float, float, float]]) -> tuple[float, float, float]:
    """Return (tax_payable, marginal_rate, deduction) for non-negative income."""
    if income <= 0:
        return 0.0, 0.0, 0.0
    for upper, rate, deduction in brackets:
        if income <= upper:
            tax = max(0.0, round(income * rate - deduction, 2))
            return tax, rate, deduction
    return 0.0, 0.0, 0.0


@tool
def calculate_employment_tax(monthly_taxable_income_etb: float) -> dict:
    """Calculate monthly Schedule A employment income tax in ETB under Proclamation No. 979/2016 (Article 11)."""
    if monthly_taxable_income_etb < 0:
        return {"error": "Monthly taxable employment income cannot be negative."}

    tax, rate, deduction = _apply_progressive_brackets(
        monthly_taxable_income_etb, MONTHLY_EMPLOYMENT_BRACKETS
    )
    net_income = round(monthly_taxable_income_etb - tax, 2)
    effective_rate = round((tax / monthly_taxable_income_etb) * 100, 2) if monthly_taxable_income_etb > 0 else 0.0

    return {
        "schedule": "Schedule A - Employment Income Tax",
        "legal_basis": "Proclamation No. 979/2016, Article 11",
        "monthly_taxable_income_etb": round(monthly_taxable_income_etb, 2),
        "marginal_rate_percent": round(rate * 100, 2),
        "bracket_deduction_etb": deduction,
        "monthly_tax_payable_etb": tax,
        "net_income_after_tax_etb": net_income,
        "effective_tax_rate_percent": effective_rate,
        "disclaimer": DISCLAIMER,
    }


@tool
def calculate_business_tax(
    annual_taxable_income_etb: float,
    taxpayer_type: Literal["body", "individual"] = "body",
) -> dict:
    """Calculate annual Schedule C business income tax in ETB for a 'body' (30% flat) or 'individual' (progressive 0%-35%) under Proclamation No. 979/2016 (Article 19)."""
    if annual_taxable_income_etb < 0:
        return {"error": "Annual taxable business income cannot be negative."}

    if taxpayer_type == "body":
        tax = round(annual_taxable_income_etb * 0.30, 2)
        rate_percent = 30.0
        deduction = 0.0
        basis = "Proclamation No. 979/2016, Article 19(1) (30% flat rate for bodies)"
    else:
        tax, rate, deduction = _apply_progressive_brackets(
            annual_taxable_income_etb, ANNUAL_INDIVIDUAL_BRACKETS
        )
        rate_percent = round(rate * 100, 2)
        basis = "Proclamation No. 979/2016, Article 19(2) (Individual Schedule C brackets)"

    effective_rate = round((tax / annual_taxable_income_etb) * 100, 2) if annual_taxable_income_etb > 0 else 0.0
    return {
        "schedule": "Schedule C - Business Income Tax",
        "taxpayer_type": taxpayer_type,
        "legal_basis": basis,
        "annual_taxable_income_etb": round(annual_taxable_income_etb, 2),
        "marginal_rate_percent": rate_percent,
        "bracket_deduction_etb": deduction,
        "annual_tax_payable_etb": tax,
        "net_income_after_tax_etb": round(annual_taxable_income_etb - tax, 2),
        "effective_tax_rate_percent": effective_rate,
        "disclaimer": DISCLAIMER,
    }


@tool
def calculate_rental_tax(
    annual_taxable_rental_income_etb: float,
    taxpayer_type: Literal["body", "individual"] = "individual",
) -> dict:
    """Calculate annual Schedule B rental income tax in ETB for a 'body' (30% flat) or 'individual' (progressive 0%-35%) under Proclamation No. 979/2016 (Article 14)."""
    if annual_taxable_rental_income_etb < 0:
        return {"error": "Annual taxable rental income cannot be negative."}

    if taxpayer_type == "body":
        tax = round(annual_taxable_rental_income_etb * 0.30, 2)
        rate_percent = 30.0
        deduction = 0.0
        basis = "Proclamation No. 979/2016, Article 14(1) (30% flat rate for bodies)"
    else:
        tax, rate, deduction = _apply_progressive_brackets(
            annual_taxable_rental_income_etb, ANNUAL_INDIVIDUAL_BRACKETS
        )
        rate_percent = round(rate * 100, 2)
        basis = "Proclamation No. 979/2016, Article 14(2) (Individual Schedule B brackets)"

    effective_rate = (
        round((tax / annual_taxable_rental_income_etb) * 100, 2)
        if annual_taxable_rental_income_etb > 0
        else 0.0
    )
    return {
        "schedule": "Schedule B - Rental Income Tax",
        "taxpayer_type": taxpayer_type,
        "legal_basis": basis,
        "annual_taxable_rental_income_etb": round(annual_taxable_rental_income_etb, 2),
        "marginal_rate_percent": rate_percent,
        "bracket_deduction_etb": deduction,
        "annual_tax_payable_etb": tax,
        "net_income_after_tax_etb": round(annual_taxable_rental_income_etb - tax, 2),
        "effective_tax_rate_percent": effective_rate,
        "disclaimer": DISCLAIMER,
    }


@tool
def calculate_schedule_d_tax(
    taxable_amount_etb: float,
    category: Literal[
        "royalties",
        "dividends",
        "interest_savings",
        "interest_other",
        "games_of_chance",
        "casual_rental",
        "capital_gain_immovable",
        "capital_gain_shares_bonds",
        "undistributed_profit",
        "repatriated_profit",
    ],
) -> dict:
    """Calculate flat Schedule D tax in ETB (dividends, royalties, interest, winnings, capital gains, undistributed/repatriated profits) under Proclamation No. 979/2016 (Articles 54-62)."""
    if taxable_amount_etb < 0:
        return {"error": "Taxable amount cannot be negative."}

    rate, article = SCHEDULE_D_RATES[category]
    tax = round(taxable_amount_etb * rate, 2)
    return {
        "schedule": "Schedule D - Other Income",
        "category": category,
        "legal_basis": f"Proclamation No. 979/2016, {article}",
        "taxable_amount_etb": round(taxable_amount_etb, 2),
        "tax_rate_percent": round(rate * 100, 2),
        "tax_payable_etb": tax,
        "net_amount_after_tax_etb": round(taxable_amount_etb - tax, 2),
        "disclaimer": DISCLAIMER,
    }


SLETAX_TOOLS = [
    calculate_employment_tax,
    calculate_business_tax,
    calculate_rental_tax,
    calculate_schedule_d_tax,
]
TOOL_MAP = {t.name: t for t in SLETAX_TOOLS}


if __name__ == "__main__":
    print("Employment (25,000 ETB/mo):", calculate_employment_tax.invoke({"monthly_taxable_income_etb": 25000}))
    print("Business Body (500,000 ETB/yr):", calculate_business_tax.invoke({"annual_taxable_income_etb": 500000, "taxpayer_type": "body"}))
    print("Rental Individual (120,000 ETB/yr):", calculate_rental_tax.invoke({"annual_taxable_rental_income_etb": 120000, "taxpayer_type": "individual"}))
    print("Dividends (50,000 ETB):", calculate_schedule_d_tax.invoke({"taxable_amount_etb": 50000, "category": "dividends"}))