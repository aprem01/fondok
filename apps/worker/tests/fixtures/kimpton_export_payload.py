"""Kimpton Angler export payload — a TEST fixture for the export builders.

A complete ``(deal, model, memo)`` triple in the shape ``load_live_payload``
produces, carrying every conditional section so the Excel / memo PDF / deck
builders can be exercised end-to-end without a database. It lives under
``tests/`` and is imported ONLY by tests: production modules never load a
fixture (go-live rule 3 — one mechanism per concern, no demo forks).

The numbers are illustrative test data reconciled to
``evals/golden-set/kimpton-angler/expected/{model,memo}.json``; nothing here
is read at runtime.
"""

from __future__ import annotations

from typing import Any

from app.export.labels import CASH_NOI, NOI_BEFORE_RESERVE


def kimpton_deal() -> dict[str, Any]:
    return {
        "id": "kimpton-angler-2026",
        "name": "Kimpton Angler Hotel",
        "city": "Miami Beach, FL",
        "location": "Miami Beach, FL",
        "brand": "Kimpton",
        "service": "Full-Service",
        "keys": 132,
        "year_built": 2015,
    }


def kimpton_model() -> dict[str, Any]:
    """Engine outputs envelope. Mirrors model.json plus chrome the
    Excel/PPTX builders need (deal_name, sources/uses, market comps,
    variance flags)."""
    return {
        "deal_id": "kimpton-angler-2026",
        "deal_name": "Kimpton Angler Hotel",
        "location": "Miami Beach, FL",
        "brand": "Kimpton",
        "keys": 132,
        # No ``build_sha`` / ``run_id``: this dict was never a worker build, so the
        # cover's Model Version reads "not available" off it (the live payload
        # carries both — see ``_assemble_live_payload``).
        "investment_engine": {
            "purchase_price_usd": 36_400_000,
            "price_per_key_usd": 275_758,
            "closing_costs_usd": 728_736,
            "renovation_budget_usd": 5_280_000,
            # The capital engine's renovation breakdown (FON-71): the platform
            # default 75 / 15 / 10 split of the $5.28M budget, no contingency, so
            # the total equals the budget (the Renovation use line).
            "renovation_base_usd": 5_280_000,
            "renovation_hard_costs_usd": 3_960_000,
            "renovation_soft_costs_usd": 792_000,
            "renovation_professional_fees_usd": 528_000,
            "renovation_split_note": (
                "Platform default split — 75% hard costs / 15% soft costs / 10% professional fees; "
                "the deal carried no itemized renovation budget"
            ),
            "renovation_contingency_pct": 0.0,
            "renovation_contingency_usd": 0.0,
            "renovation_total_usd": 5_280_000,
            "renovation_per_key_usd": 40_000,
            # No deal-level Soft Costs / Contingency: the live builder sets
            # ``soft_costs_usd`` / ``contingency_usd`` ONLY from a Sources &
            # Uses line, and this deal's ``uses`` carry none — so the block
            # foots to ``total_capital_usd`` (review 2026-11-27: a stray
            # ``contingency_usd`` over-footed it by $528,000).
            "working_capital_usd": 500_000,
            "loan_costs_usd": 364_368,
            # = the ``uses`` lines below (36.4M + 728,736 + 5.28M + 500K + 364,368).
            "total_capital_usd": 43_273_104,
            "total_capital_per_key_usd": 327_827,
            # Whole-dollar NOI figures (the proforma rows below are in $000s):
            # Year 1 before reserve, the undisplaced entry NOI (this fixture's
            # Year 1 carries no displacement) and the T-12's own NOI before
            # reserve (the memo's "T-12 actual of $4.18M").
            "year1_noi_before_reserve_usd": 5_308_245,
            "entry_noi_usd": 5_308_245,
            # Fix 2026-11-28 — the live builder marks WHICH figure the entry NOI
            # is; the exports print the basis only for "run_rate" (an engine
            # stamp), never for the field's presence.
            "entry_noi_basis": "run_rate",
            "t12_noi_before_reserve_usd": 4_180_000,
            # The caps are these NOIs ÷ the purchase price (the workbook writes
            # them as formulas over those cells).
            "entry_cap_rate_t12": 4_180_000 / 36_400_000,
            "entry_cap_rate_year1_uw": 5_308_245 / 36_400_000,
            "year1_yield_on_cost": 0.1086,
        },
        "p_and_l_engine_proforma": {
            "year1_period": "2027-01 to 2027-12",
            "lines": [
                {"label": "Room Revenue", "y1": 11120, "y2": 11676, "y3": 12260, "y4": 12873, "y5": 13517, "cagr": 0.05},
                {"label": "F&B Revenue", "y1": 3240, "y2": 3402, "y3": 3572, "y4": 3751, "y5": 3938, "cagr": 0.05},
                {"label": "Other Revenue", "y1": 720, "y2": 756, "y3": 794, "y4": 833, "y5": 875, "cagr": 0.05},
                {"label": "Total Revenue", "y1": 15080, "y2": 15834, "y3": 16626, "y4": 17457, "y5": 18330, "cagr": 0.05, "bold": True},
                {"label": "Operating Expenses", "y1": 9320, "y2": 9660, "y3": 10010, "y4": 10372, "y5": 10745},
                {"label": "Management Fee", "y1": 452, "y2": 475, "y3": 499, "y4": 524, "y5": 550},
                {"label": NOI_BEFORE_RESERVE, "y1": 5308, "y2": 5699, "y3": 6117, "y4": 6561, "y5": 7035, "cagr": 0.073, "bold": True},
                {"label": "FF&E Reserve", "y1": 603, "y2": 633, "y3": 665, "y4": 698, "y5": 733},
                {"label": CASH_NOI, "y1": 4705, "y2": 5066, "y3": 5452, "y4": 5863, "y5": 6302, "cagr": 0.075, "bold": True},
                {"label": "Debt Service", "y1": 1610, "y2": 1610, "y3": 1610, "y4": 1610, "y5": 1610},
                {"label": "Cash Flow After Debt", "y1": 3095, "y2": 3456, "y3": 3842, "y4": 4253, "y5": 4692, "bold": True},
            ],
        },
        "debt_engine": {
            "loan_amount_usd": 23_683_922,
            "ltv_value": 0.65,
            # Senior-only LTC (capital.senior_ltc); no ``ltv_cost`` — no engine emits one.
            "ltc": 0.547,
            # Senior-only deal: the all-debt basis equals the senior's.
            "total_debt_usd": 23_683_922,
            "total_ltv": 0.65,
            "total_ltc": 0.547,
            "interest_rate_pct": 0.0680,
            "amortization_years": 30,
            "term_years": 5,
            "annual_debt_service_usd": 1_610_507,
            "year1_dscr": 1.57,
            "year1_debt_yield": 0.1986,
            "interest_only_period_months": 0,
            "monthly_schedule": _amortizing_schedule(
                loan=23_683_922, annual_rate=0.0680, amortization_years=30, months=60
            ),
        },
        "refi_engine": {
            "refi_year": 4,
            "refi_ltv": 0.60,
            "refi_rate_pct": 0.06,
            "refi_term_years": 5,
            "refi_amortization_years": 30,
            "refi_proceeds_usd": 32_000_000,
            # proceeds - balance retired - costs = cash-out (foots).
            "existing_balance_repaid_usd": 22_180_000,
            "refi_costs_usd": 320_000,
            "cash_out_to_equity_usd": 9_500_000,
        },
        # QA round 6 (Sam): the Year-1 topline the IC Memo tab's extractMetrics
        # reads (live: ``_build_revenue_headline`` off the revenue engine). Every
        # figure is this fixture's own: Year-1 RevPAR = Room Revenue Y1 ($11.12M)
        # / (132 keys x 365); base-case occupancy 77.5% is what VF-002's
        # recommended action caps it at (T-12 76.2% + 130 bps); ADR = RevPAR /
        # occupancy; total revenue and its CAGR are the proforma's Total Revenue
        # row; the T-12 pair is the 2024 historical_baseline row (the T-12 P&L).
        "revenue_engine": {
            "year1_revpar_usd": 11_120_000 / (132 * 365),
            "year1_occupancy": 0.775,
            "year1_adr_usd": 11_120_000 / (132 * 365) / 0.775,
            "year1_total_revenue_usd": 15_080_000,
            "total_revenue_cagr": 0.05,
            "t12_occupancy": 0.762,
            "t12_adr": 385.0,
        },
        "cash_flow_engine": {
            "year1_cf_after_debt_usd": 3_095_000,
            "year2_cf_after_debt_usd": 3_456_000,
            "year3_cf_after_debt_usd": 3_842_000,
            "year4_cf_after_debt_usd": 4_253_000,
            "year5_cf_after_debt_usd": 4_692_000,
            "cumulative_cf_5yr_usd": 19_338_000,
        },
        "returns_engine": {
            "hold_years": 5,
            "exit_cap_rate_pct": 0.0700,
            "terminal_noi_usd": 5_120_000,
            "gross_sale_price_usd": 73_142_000,
            "selling_costs_usd": 1_462_840,
            # gross - selling costs - the senior payoff (debt_engine.loan_amount_usd,
            # interest-only), so the selected exit-year row below reconciles to it.
            "net_sale_proceeds_usd": 47_995_238,
            "levered_irr": 0.2348,
            "unlevered_irr": 0.1684,
            "equity_multiple": 2.12,
            "year1_cash_on_cash": 0.046,
            "avg_cash_on_cash": 0.0518,
            # FON-118 — returns by exit year (live renames). Year 5 is the deal's
            # own exit and IS the headline above; Years 1-4 are the shipped Kimpton
            # schedule (golden run, 2026-10-30) scaled onto this fixture's own
            # headline, so the rows stay monotone and the peak is Year 1 as the
            # engine finds on the seed.
            "selected_exit_month": 60,
            "selected_exit_year": 5,
            "peak_levered_exit_year": 1,
            "exit_schedule": [
                {
                    "exit_year": 1, "exit_month": 12, "is_selected": False,
                    "is_peak_levered": True, "status": "computed", "refi_included": False,
                    "exit_noi_basis": "forward_12m",
                    "exit_noi_period_label": "Forward 12-month NOI (Year 2, projected)",
                    "terminal_noi_usd": 4_091_000, "gross_sale_price_usd": 58_442_857,
                    "selling_costs_usd": 1_168_857, "transfer_tax_usd": 0.0,
                    "loan_payoff_usd": 23_683_922, "loan_exit_fee_usd": 0.0,
                    "net_sale_proceeds_usd": 33_590_078,
                    "unlevered_irr": 0.3665, "levered_irr": 0.664, "equity_multiple": 1.22,
                },
                {
                    "exit_year": 2, "exit_month": 24, "is_selected": False,
                    "is_peak_levered": False, "status": "computed", "refi_included": False,
                    "exit_noi_basis": "forward_12m",
                    "exit_noi_period_label": "Forward 12-month NOI (Year 3, projected)",
                    "terminal_noi_usd": 4_348_000, "gross_sale_price_usd": 62_114_286,
                    "selling_costs_usd": 1_242_286, "transfer_tax_usd": 0.0,
                    "loan_payoff_usd": 23_683_922, "loan_exit_fee_usd": 0.0,
                    "net_sale_proceeds_usd": 37_188_078,
                    "unlevered_irr": 0.2402, "levered_irr": 0.3836, "equity_multiple": 1.43,
                },
                {
                    "exit_year": 3, "exit_month": 36, "is_selected": False,
                    "is_peak_levered": False, "status": "computed", "refi_included": False,
                    "exit_noi_basis": "forward_12m",
                    "exit_noi_period_label": "Forward 12-month NOI (Year 4, projected)",
                    "terminal_noi_usd": 4_622_000, "gross_sale_price_usd": 66_028_571,
                    "selling_costs_usd": 1_320_571, "transfer_tax_usd": 0.0,
                    "loan_payoff_usd": 23_683_922, "loan_exit_fee_usd": 0.0,
                    "net_sale_proceeds_usd": 41_024_078,
                    "unlevered_irr": 0.2013, "levered_irr": 0.3018, "equity_multiple": 1.65,
                },
                {
                    "exit_year": 4, "exit_month": 48, "is_selected": False,
                    "is_peak_levered": False, "status": "computed", "refi_included": False,
                    "exit_noi_basis": "forward_12m",
                    "exit_noi_period_label": "Forward 12-month NOI (Year 5, projected)",
                    "terminal_noi_usd": 4_915_000, "gross_sale_price_usd": 70_214_286,
                    "selling_costs_usd": 1_404_286, "transfer_tax_usd": 0.0,
                    "loan_payoff_usd": 23_683_922, "loan_exit_fee_usd": 0.0,
                    "net_sale_proceeds_usd": 45_126_078,
                    "unlevered_irr": 0.1824, "levered_irr": 0.2624, "equity_multiple": 1.9,
                },
                {
                    "exit_year": 5, "exit_month": 60, "is_selected": True,
                    "is_peak_levered": False, "status": "computed", "refi_included": False,
                    "exit_noi_basis": "forward_12m",
                    "exit_noi_period_label": "Forward 12-month NOI (Year 6)",
                    "terminal_noi_usd": 5_120_000, "gross_sale_price_usd": 73_142_000,
                    "selling_costs_usd": 1_462_840, "transfer_tax_usd": 0.0,
                    "loan_payoff_usd": 23_683_922, "loan_exit_fee_usd": 0.0,
                    "net_sale_proceeds_usd": 47_995_238,
                    "unlevered_irr": 0.1684, "levered_irr": 0.2348, "equity_multiple": 2.12,
                },
            ],
        },
        "partnership_engine": {
            "structure": "GP/LP waterfall",
            "lp_equity_usd": 17_663_386,
            "gp_equity_usd": 1_962_598,
            "total_equity_usd": 19_625_984,
            "lp_pref_pct": 0.08,
            "waterfall_tiers": [
                {"label": "Tier 1 — Pref + Promote", "hurdle_rate": 0.12, "gp_split": 0.20, "lp_split": 0.80},
                {"label": "Tier 2 — Catch-up + Promote", "hurdle_rate": 0.18, "gp_split": 0.30, "lp_split": 0.70},
            ],
            "lp_irr_after_promote": 0.1820,
            "gp_irr_after_promote": 0.4870,
            "lp_equity_multiple": 1.85,
            "gp_equity_multiple": 4.45,
            "lp_distributions_usd": 32_677_264,
            "gp_distributions_usd": 8_733_561,
        },
        # The sensitivity ENGINE output (engines/sensitivity.py shape) - what
        # the IC deck's heat-map reads. Rows = exit cap, cols = RevPAR growth.
        "sensitivity_engine": _sensitivity_engine_output(),
        "scenario_outputs": [
            {"name": "Downside", "irr": 0.148, "unlevered_irr": 0.092, "multiple": 1.65, "avg_coc": 0.032, "exit_value_usd": 58_200_000},
            {"name": "Base Case", "irr": 0.2348, "unlevered_irr": 0.1684, "multiple": 2.12, "avg_coc": 0.046, "exit_value_usd": 73_142_000, "base": True},
            {"name": "Upside", "irr": 0.3120, "unlevered_irr": 0.2210, "multiple": 2.58, "avg_coc": 0.061, "exit_value_usd": 84_500_000},
        ],
        # UI / chrome — Sources & Uses, comps, variance. Review 2026-11-27: the
        # live payload builds ``uses`` from the SAME ``capital.uses`` rows
        # ``investment_engine.purchase_price_usd`` is read from, so the Purchase
        # Price line is the deal's $36,400,000 (it used to carry the original
        # model.json's $36,436,802 and the deck's slide 5 disagreed with slide 3).
        # Equity and Total Capital move by the same $36,802 so the stack foots.
        "sources": [
            {"label": "Senior Debt", "amount": 23_683_922, "pct": 0.547},
            {"label": "Equity", "amount": 19_589_182, "pct": 0.453},
        ],
        "uses": [
            {"label": "Purchase Price", "amount": 36_400_000},
            {"label": "Closing Costs", "amount": 728_736},
            {"label": "Renovation", "amount": 5_280_000},
            {"label": "Working Capital", "amount": 500_000},
            {"label": "Loan Costs", "amount": 364_368},
        ],
        "variance_flags": [
            {
                "flag_id": "VF-001",
                "severity": "CRITICAL",
                "metric": "NOI",
                "broker_value": 5_200_000,
                "t12_value": 4_181_000,
                # F33: the engine's delta (broker - actual) rides on the row;
                # the memo's adapter never derives it.
                "variance_abs": 1_019_000,
                "variance_pct": -0.1960,
                "recommended_action": "Apply T-12 actual NOI as base case in underwriting; treat broker proforma as upside case only after PIP completion in Year 2.",
            },
            {
                "flag_id": "VF-002",
                "severity": "WARN",
                "metric": "Occupancy",
                "broker_value": 0.80,
                "t12_value": 0.762,
                "variance_abs": 0.038,
                "variance_pct_pts": 3.8,
                "recommended_action": "Cap base case occupancy at 77.5 percent (T-12 plus 130 bps) reflecting modest market growth.",
            },
            {
                "flag_id": "VF-003",
                "severity": "WARN",
                "metric": "ADR",
                "broker_value": 395.00,
                "t12_value": 385.00,
                "variance_abs": 10.0,
                "variance_pct": 0.026,
                "recommended_action": "Acceptable. Underwrite ADR uplift to $395 in Year 2 post-PIP.",
            },
            {
                "flag_id": "VF-004",
                "severity": "INFO",
                "metric": "Insurance / Key",
                "value": 3803,
                "threshold_min": 2500,
                "threshold_max": 8000,
                "recommended_action": "Acceptable for Miami Beach coastal exposure.",
            },
            {
                "flag_id": "VF-005",
                "severity": "WARN",
                "metric": "Utilities / Key",
                "value": 5136,
                "threshold_min": 800,
                "threshold_max": 2500,
                "recommended_action": "Validate against energy audit; PIP retrofit may yield 15-20% savings.",
            },
        ],
        "market_comps": [
            {"name": "The Setai Miami Beach", "keys": 130, "date": "Aug 2025", "price": "$245M", "per_key": "$1.9M", "cap": "4.8%", "buyer": "Ashkenazy Acquisition"},
            {"name": "Nautilus by Arlo", "keys": 250, "date": "May 2025", "price": "$98M", "per_key": "$392k", "cap": "6.2%", "buyer": "Private"},
            {"name": "Loews Miami Beach", "keys": 790, "date": "Mar 2025", "price": "$520M", "per_key": "$658k", "cap": "5.4%", "buyer": "Institutional"},
            {"name": "W South Beach", "keys": 408, "date": "Feb 2025", "price": "$425M", "per_key": "$1.04M", "cap": "5.1%", "buyer": "PE Fund"},
            {"name": "SLS South Beach", "keys": 140, "date": "Dec 2024", "price": "$95M", "per_key": "$679k", "cap": "6.0%", "buyer": "REIT"},
            {"name": "Cadillac Hotel & Beach Club", "keys": 357, "date": "Nov 2024", "price": "$130M", "per_key": "$364k", "cap": "6.8%", "buyer": "Institutional"},
        ],
        "market": {
            "kpis": {
                "Submarket": "Miami Beach / South Beach, FL",
                # QA round 6 (Sam): the live payload's shape — the COMP SET's T-12 off
                # the STR report's blend first (the Market tab's tiles), then the
                # SUBJECT's trailing-twelve (the stated TTM line: 82.9% / $233.45)
                # labelled as the subject's with its basis, then the penetration
                # indices in index points. Never a raw mean of the monthly rows.
                "Comp set T-12 occupancy": "75.5%",
                "Comp set T-12 ADR": "$212",
                "Comp set T-12 RevPAR": "$160",
                "Subject T-12 occupancy": "82.9%",
                "Subject T-12 ADR": "$233",
                # Review 13 (nit B): the one-line deck form; the full sentence is in kpi_notes.
                "Subject T-12 basis": "STR TTM (stated line)",
                "MPI (occupancy index)": "109.8",
                "ARI (ADR index)": "110.1",
                "RGI (RevPAR index)": "120.9",
            },
            "kpi_notes": {
                "Subject T-12 basis": "STR TTM — the report's stated trailing-twelve-month subject line",
            },
        },
        # ────────────── Wave 2 artifacts (W3.4 memo refresh) ─────────────
        # These feed the new IC memo sections (revenue mix, renovation
        # plan, capex 3-bucket, op-ratio provenance, sensitivity grid,
        # max-price, historical baseline walk, LOI appendix). Each block
        # mirrors the relevant engine's dataclass shape so the memo
        # template reads them straight through ``_aggregate_wave2_for_memo``.
        "segments_by_year": [
            {
                "year": year,
                "segment_breakdown": [
                    {
                        "name": "transient_bar",
                        "mix_pct": 0.40,
                        "occupied_rooms": 14_658.0 * (1.0 + 0.03 * (year - 1)),
                        "adr": 412.0 * (1.05 ** (year - 1)),
                        "channel_cost_pct": 0.02,
                        "gross_revenue": 6_039_096 * (1.05 ** (year - 1)),
                        "net_revenue": 5_918_314 * (1.05 ** (year - 1)),
                    },
                    {
                        "name": "transient_ota",
                        "mix_pct": 0.25,
                        "occupied_rooms": 9_161.25 * (1.0 + 0.02 * (year - 1)),
                        "adr": 365.0 * (1.04 ** (year - 1)),
                        "channel_cost_pct": 0.18,
                        "gross_revenue": 3_343_856 * (1.04 ** (year - 1)),
                        "net_revenue": 2_741_962 * (1.04 ** (year - 1)),
                    },
                    {
                        "name": "corporate",
                        "mix_pct": 0.20,
                        "occupied_rooms": 7_329.0 * (1.0 + 0.025 * (year - 1)),
                        "adr": 295.0 * (1.045 ** (year - 1)),
                        "channel_cost_pct": 0.05,
                        "gross_revenue": 2_162_055 * (1.045 ** (year - 1)),
                        "net_revenue": 2_053_952 * (1.045 ** (year - 1)),
                    },
                    {
                        "name": "group",
                        "mix_pct": 0.10,
                        "occupied_rooms": 3_664.5 * (1.0 + 0.025 * (year - 1)),
                        "adr": 248.0 * (1.04 ** (year - 1)),
                        "channel_cost_pct": 0.08,
                        "gross_revenue": 908_796 * (1.04 ** (year - 1)),
                        "net_revenue": 836_092 * (1.04 ** (year - 1)),
                    },
                    {
                        "name": "contract",
                        "mix_pct": 0.05,
                        "occupied_rooms": 1_832.25,
                        "adr": 195.0 * (1.02 ** (year - 1)),
                        "channel_cost_pct": 0.0,
                        "gross_revenue": 357_289 * (1.02 ** (year - 1)),
                        "net_revenue": 357_289 * (1.02 ** (year - 1)),
                    },
                ],
            }
            for year in range(1, 6)
        ],
        "pip_displacement": {
            "closure_strategy": "rolling",
            "pct_rooms_offline_by_month": [
                0.25, 0.40, 0.40, 0.35, 0.30, 0.20,
                0.15, 0.10, 0.05, 0.0, 0.0, 0.0,
            ],
            "brand": "Independent",
            "revpar_index_post_reno": 1.08,
            "occupancy_recovery_months": 6,
            "y1_displacement_usd": 1_180_000,
            "y2_recovery_curve": [0.82, 0.88, 0.93, 0.97],
        },
        "capex_schedule": [
            {"year": 1, "pip_usd": 4_224_000, "non_pip_usd": 603_200,
             "roi_investment_usd": 0, "roi_noi_lift_usd": 0,
             "total_capex_usd": 4_827_200},
            {"year": 2, "pip_usd": 1_056_000, "non_pip_usd": 633_360,
             "roi_investment_usd": 750_000, "roi_noi_lift_usd": 0,
             "total_capex_usd": 2_439_360},
            {"year": 3, "pip_usd": 0, "non_pip_usd": 665_040,
             "roi_investment_usd": 0, "roi_noi_lift_usd": 90_000,
             "total_capex_usd": 665_040},
            {"year": 4, "pip_usd": 0, "non_pip_usd": 698_280,
             "roi_investment_usd": 0, "roi_noi_lift_usd": 180_000,
             "total_capex_usd": 698_280},
            {"year": 5, "pip_usd": 0, "non_pip_usd": 733_200,
             "roi_investment_usd": 0, "roi_noi_lift_usd": 180_000,
             "total_capex_usd": 733_200},
        ],
        "op_ratio_provenance": {
            "lines": [
                {"field": "Rooms Dept Exp %",
                 "value": 0.245, "source": "t12_actual",
                 "document_id": "T12_FinancialStatement.xlsx"},
                {"field": "F&B Dept Exp %",
                 "value": 0.741, "source": "t12_actual",
                 "document_id": "T12_FinancialStatement.xlsx"},
                {"field": "A&G %",
                 "value": 0.082, "source": "portfolio_pnl",
                 "document_id": "Portfolio_2025_Lifestyle.xlsx"},
                {"field": "Sales & Marketing %",
                 "value": 0.061, "source": "cbre_horizons",
                 "document_id": "CBRE_Horizons_2025_UpperUpscale.pdf"},
                {"field": "Property Ops & Maintenance %",
                 "value": 0.046, "source": "cbre_horizons",
                 "document_id": "CBRE_Horizons_2025_UpperUpscale.pdf"},
                {"field": "Utilities %",
                 "value": 0.038, "source": "pnl_benchmark",
                 "document_id": None},
                {"field": "Management Fee %",
                 "value": 0.030, "source": "analyst_override",
                 "document_id": "Override_Note_2026_04_19.txt"},
                {"field": "Property Tax / Key",
                 "value": 4200.0, "source": "t12_actual",
                 "document_id": "T12_FinancialStatement.xlsx"},
            ],
        },
        "sensitivity_grid": {
            "base_exit_cap_pct": 0.07,
            "base_stabilized_noi": 4_705_000,
            "target_irr": 0.15,
            "cells": [
                # NOI 1.15x row (top — green leaning)
                {"exit_cap_pct": 0.06, "noi_multiplier": 1.15,
                 "levered_irr": 0.30, "equity_multiple": 2.58,
                 "going_in_cap_rate": 0.149, "dscr_y1": 1.80,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.065, "noi_multiplier": 1.15,
                 "levered_irr": 0.27, "equity_multiple": 2.40,
                 "going_in_cap_rate": 0.149, "dscr_y1": 1.80,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.07, "noi_multiplier": 1.15,
                 "levered_irr": 0.245, "equity_multiple": 2.22,
                 "going_in_cap_rate": 0.149, "dscr_y1": 1.80,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.075, "noi_multiplier": 1.15,
                 "levered_irr": 0.225, "equity_multiple": 2.10,
                 "going_in_cap_rate": 0.149, "dscr_y1": 1.80,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.08, "noi_multiplier": 1.15,
                 "levered_irr": 0.205, "equity_multiple": 2.00,
                 "going_in_cap_rate": 0.149, "dscr_y1": 1.80,
                 "breaches_dscr_floor": False},
                # NOI 1.075x row
                {"exit_cap_pct": 0.06, "noi_multiplier": 1.075,
                 "levered_irr": 0.265, "equity_multiple": 2.30,
                 "going_in_cap_rate": 0.139, "dscr_y1": 1.68,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.065, "noi_multiplier": 1.075,
                 "levered_irr": 0.245, "equity_multiple": 2.20,
                 "going_in_cap_rate": 0.139, "dscr_y1": 1.68,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.07, "noi_multiplier": 1.075,
                 "levered_irr": 0.225, "equity_multiple": 2.10,
                 "going_in_cap_rate": 0.139, "dscr_y1": 1.68,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.075, "noi_multiplier": 1.075,
                 "levered_irr": 0.205, "equity_multiple": 2.00,
                 "going_in_cap_rate": 0.139, "dscr_y1": 1.68,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.08, "noi_multiplier": 1.075,
                 "levered_irr": 0.185, "equity_multiple": 1.90,
                 "going_in_cap_rate": 0.139, "dscr_y1": 1.68,
                 "breaches_dscr_floor": False},
                # NOI 1.0x row (base case)
                {"exit_cap_pct": 0.06, "noi_multiplier": 1.0,
                 "levered_irr": 0.245, "equity_multiple": 2.20,
                 "going_in_cap_rate": 0.129, "dscr_y1": 1.57,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.065, "noi_multiplier": 1.0,
                 "levered_irr": 0.235, "equity_multiple": 2.15,
                 "going_in_cap_rate": 0.129, "dscr_y1": 1.57,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.07, "noi_multiplier": 1.0,
                 "levered_irr": 0.2348, "equity_multiple": 2.12,
                 "going_in_cap_rate": 0.129, "dscr_y1": 1.57,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.075, "noi_multiplier": 1.0,
                 "levered_irr": 0.185, "equity_multiple": 1.85,
                 "going_in_cap_rate": 0.129, "dscr_y1": 1.57,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.08, "noi_multiplier": 1.0,
                 "levered_irr": 0.165, "equity_multiple": 1.75,
                 "going_in_cap_rate": 0.129, "dscr_y1": 1.57,
                 "breaches_dscr_floor": False},
                # NOI 0.925x row (downside)
                {"exit_cap_pct": 0.06, "noi_multiplier": 0.925,
                 "levered_irr": 0.205, "equity_multiple": 1.95,
                 "going_in_cap_rate": 0.120, "dscr_y1": 1.45,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.065, "noi_multiplier": 0.925,
                 "levered_irr": 0.185, "equity_multiple": 1.85,
                 "going_in_cap_rate": 0.120, "dscr_y1": 1.45,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.07, "noi_multiplier": 0.925,
                 "levered_irr": 0.165, "equity_multiple": 1.75,
                 "going_in_cap_rate": 0.120, "dscr_y1": 1.45,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.075, "noi_multiplier": 0.925,
                 "levered_irr": 0.140, "equity_multiple": 1.65,
                 "going_in_cap_rate": 0.120, "dscr_y1": 1.45,
                 "breaches_dscr_floor": False},
                {"exit_cap_pct": 0.08, "noi_multiplier": 0.925,
                 "levered_irr": 0.115, "equity_multiple": 1.55,
                 "going_in_cap_rate": 0.120, "dscr_y1": 1.45,
                 "breaches_dscr_floor": False},
                # NOI 0.85x row (deep downside — DSCR breach)
                {"exit_cap_pct": 0.06, "noi_multiplier": 0.85,
                 "levered_irr": 0.165, "equity_multiple": 1.70,
                 "going_in_cap_rate": 0.110, "dscr_y1": 0.95,
                 "breaches_dscr_floor": True},
                {"exit_cap_pct": 0.065, "noi_multiplier": 0.85,
                 "levered_irr": 0.140, "equity_multiple": 1.60,
                 "going_in_cap_rate": 0.110, "dscr_y1": 0.95,
                 "breaches_dscr_floor": True},
                {"exit_cap_pct": 0.07, "noi_multiplier": 0.85,
                 "levered_irr": 0.110, "equity_multiple": 1.50,
                 "going_in_cap_rate": 0.110, "dscr_y1": 0.95,
                 "breaches_dscr_floor": True},
                {"exit_cap_pct": 0.075, "noi_multiplier": 0.85,
                 "levered_irr": 0.080, "equity_multiple": 1.35,
                 "going_in_cap_rate": 0.110, "dscr_y1": 0.95,
                 "breaches_dscr_floor": True},
                {"exit_cap_pct": 0.08, "noi_multiplier": 0.85,
                 "levered_irr": 0.050, "equity_multiple": 1.25,
                 "going_in_cap_rate": 0.110, "dscr_y1": 0.95,
                 "breaches_dscr_floor": True},
            ],
            "breakeven_exit_cap_pct": 0.0782,
            "breakeven_noi_multiplier": 0.872,
        },
        "max_price": {
            "target_irr": 0.15,
            "target_em": 1.8,
            "max_price_for_irr": 42_800_000,
            "max_price_for_em": 44_100_000,
            "binding_constraint": "irr",
            "final_price_per_key": 324_242,
            "iters": 34,
        },
        "historical_baseline": {
            "look_back_years": 5,
            "coverage_pct": 0.6,
            "gaps": [2020],
            "years": [
                {"fiscal_year": 2022,
                 "occupancy": 0.682, "adr": 348.0, "revpar": 237.0,
                 "rooms_revenue": 11_420_000, "fnb_revenue": 2_980_000,
                 "other_revenue": 640_000, "total_revenue": 15_040_000,
                 "gop": 6_180_000, "noi": 4_140_000,
                 "source_document_ids": ["Monthly_PL_2022.xlsx"]},
                {"fiscal_year": 2023,
                 "occupancy": 0.735, "adr": 372.0, "revpar": 273.0,
                 "rooms_revenue": 13_140_000, "fnb_revenue": 3_140_000,
                 "other_revenue": 690_000, "total_revenue": 16_970_000,
                 "gop": 6_950_000, "noi": 4_650_000,
                 "source_document_ids": ["Monthly_PL_2023.xlsx"]},
                {"fiscal_year": 2024,
                 "occupancy": 0.762, "adr": 385.0, "revpar": 294.0,
                 "rooms_revenue": 14_180_000, "fnb_revenue": 3_240_000,
                 "other_revenue": 720_000, "total_revenue": 18_140_000,
                 "gop": 7_280_000, "noi": 4_181_000,
                 "source_document_ids": ["T12_FinancialStatement.xlsx"]},
            ],
            "walk": [
                {"line": "rooms_revenue", "year": 2023,
                 "value": 13_140_000, "yoy_abs": 1_720_000, "yoy_pct": 0.1506},
                {"line": "noi", "year": 2023,
                 "value": 4_650_000, "yoy_abs": 510_000, "yoy_pct": 0.1232},
                {"line": "total_revenue", "year": 2024,
                 "value": 18_140_000, "yoy_abs": 1_170_000, "yoy_pct": 0.0689},
                {"line": "noi", "year": 2024,
                 "value": 4_181_000, "yoy_abs": -469_000, "yoy_pct": -0.1009},
            ],
        },
        # ────────────── Wave 3 artifacts (W4.2 excel refresh) ─────────────
        # comp_sales: derived exit-cap from 6 transactions (W3.1).
        "comp_sales": {
            "transactions": [
                {
                    "property_name": "The Setai Miami Beach", "city": "Miami Beach",
                    "state": "FL", "sale_date": "2025-08-15", "keys": 130,
                    "sale_price_usd": 245_000_000, "sale_price_per_key_usd": 1_884_615,
                    "noi_usd": 11_760_000, "cap_rate_pct": 4.8,
                    "chain_scale": "luxury", "brand_family": None,
                    "source_document_id": "OM_setai.pdf", "transaction_id": "tx-1",
                    "note": None, "excluded": False,
                },
                {
                    "property_name": "Nautilus by Arlo", "city": "Miami Beach",
                    "state": "FL", "sale_date": "2025-05-10", "keys": 250,
                    "sale_price_usd": 98_000_000, "sale_price_per_key_usd": 392_000,
                    "noi_usd": 6_076_000, "cap_rate_pct": 6.2,
                    "chain_scale": "upper-upscale", "brand_family": "Arlo",
                    "source_document_id": "OM_nautilus.pdf", "transaction_id": "tx-2",
                    "note": None, "excluded": False,
                },
                {
                    "property_name": "Loews Miami Beach", "city": "Miami Beach",
                    "state": "FL", "sale_date": "2025-03-20", "keys": 790,
                    "sale_price_usd": 520_000_000, "sale_price_per_key_usd": 658_228,
                    "noi_usd": 28_080_000, "cap_rate_pct": 5.4,
                    "chain_scale": "upscale", "brand_family": "Loews",
                    "source_document_id": "OM_loews.pdf", "transaction_id": "tx-3",
                    "note": None, "excluded": False,
                },
                {
                    "property_name": "W South Beach", "city": "Miami Beach",
                    "state": "FL", "sale_date": "2025-02-18", "keys": 408,
                    "sale_price_usd": 425_000_000, "sale_price_per_key_usd": 1_041_667,
                    "noi_usd": 21_675_000, "cap_rate_pct": 5.1,
                    "chain_scale": "luxury", "brand_family": "Marriott",
                    "source_document_id": "OM_w.pdf", "transaction_id": "tx-4",
                    "note": None, "excluded": False,
                },
                {
                    "property_name": "SLS South Beach", "city": "Miami Beach",
                    "state": "FL", "sale_date": "2024-12-05", "keys": 140,
                    "sale_price_usd": 95_000_000, "sale_price_per_key_usd": 678_571,
                    "noi_usd": 5_700_000, "cap_rate_pct": 6.0,
                    "chain_scale": "luxury", "brand_family": "Ennismore",
                    "source_document_id": "OM_sls.pdf", "transaction_id": "tx-5",
                    "note": None, "excluded": False,
                },
                {
                    "property_name": "Cadillac Hotel & Beach Club", "city": "Miami Beach",
                    "state": "FL", "sale_date": "2024-11-12", "keys": 357,
                    "sale_price_usd": 130_000_000, "sale_price_per_key_usd": 364_146,
                    "noi_usd": 8_840_000, "cap_rate_pct": 6.8,
                    "chain_scale": "upper-upscale", "brand_family": "Marriott",
                    "source_document_id": "OM_cadillac.pdf", "transaction_id": "tx-6",
                    "note": "Excluded — far outside chain scale",
                    "excluded": True,
                },
            ],
            "total_count": 6,
            "derived_cap_rate_median": 5.55,
            "derived_cap_rate_weighted": 5.32,
            "derived_cap_rate_method": "weighted",
            "weighting_notes": [
                "Recency weight: 0.7 * recency_score",
                "Market weight: 0.2 * MSA match (Miami Beach)",
                "Chain weight: 0.1 * chain_scale match (luxury)",
            ],
            "coverage_quality": "medium",
            "subject_market": "Miami Beach",
            "subject_chain_scale": "luxury",
            "lookback_years": 5,
        },
        # str_forecast: 24 historical + 24 forecast months x 3 scenarios (W3.3).
        "str_forecast": {
            "deal_id": "kimpton-angler-2026",
            "coverage_quality": "high",
            "historical_months": [
                {
                    "period": f"{(2024 + (i // 12))}-{((i % 12) + 1):02d}",
                    "occupancy": 0.74 + 0.005 * (i % 6 - 3),
                    "adr": 372 + 1.2 * i,
                    "revpar": (0.74 + 0.005 * (i % 6 - 3)) * (372 + 1.2 * i),
                    "comp_set_revpar": (0.74 + 0.005 * (i % 6 - 3)) * (372 + 1.2 * i) / 0.96,
                    "revpar_index": 0.96,
                    "is_historical": True,
                }
                for i in range(24)
            ],
            "forecast_months": {
                "downside": [
                    {
                        "period": f"{(2026 + (i // 12))}-{((i % 12) + 1):02d}",
                        "occupancy": 0.68,
                        "adr": 380 - 0.5 * i,
                        "revpar": 0.68 * (380 - 0.5 * i),
                        "comp_set_revpar": (0.68 * (380 - 0.5 * i)) / 0.92,
                        "revpar_index": 0.92,
                        "is_historical": False,
                    }
                    for i in range(24)
                ],
                "base": [
                    {
                        "period": f"{(2026 + (i // 12))}-{((i % 12) + 1):02d}",
                        "occupancy": 0.76,
                        "adr": 395 + 0.8 * i,
                        "revpar": 0.76 * (395 + 0.8 * i),
                        "comp_set_revpar": 0.76 * (395 + 0.8 * i),
                        "revpar_index": 1.00,
                        "is_historical": False,
                    }
                    for i in range(24)
                ],
                "upside": [
                    {
                        "period": f"{(2026 + (i // 12))}-{((i % 12) + 1):02d}",
                        "occupancy": 0.81,
                        "adr": 412 + 1.5 * i,
                        "revpar": 0.81 * (412 + 1.5 * i),
                        "comp_set_revpar": 0.81 * (412 + 1.5 * i) / 1.06,
                        "revpar_index": 1.06,
                        "is_historical": False,
                    }
                    for i in range(24)
                ],
            },
            "scenario_settings": [
                {"name": "downside", "revpar_cagr_pct": -0.02,
                 "revpar_index_target": 0.92, "occupancy_floor": 0.55,
                 "adr_floor": 0.80, "notes": ["Recessionary cycle"]},
                {"name": "base", "revpar_cagr_pct": 0.025,
                 "revpar_index_target": 1.00, "occupancy_floor": 0.60,
                 "adr_floor": 0.88, "notes": ["Mid-cycle"]},
                {"name": "upside", "revpar_cagr_pct": 0.05,
                 "revpar_index_target": 1.06, "occupancy_floor": 0.65,
                 "adr_floor": 0.92, "notes": ["Post-PIP RevPAR lift"]},
            ],
        },
        # named_scenarios: saved what-if scenarios (W3.2).
        "named_scenarios": [
            {
                "name": "Base Case",
                "is_base": True,
                "kpis": {
                    "levered_irr": 0.2348, "equity_multiple": 2.12,
                    "year1_noi_usd": 4_705_000, "stabilized_noi_usd": 6_302_000,
                    "exit_cap_pct": 0.07, "year1_dscr": 1.57,
                },
            },
            {
                "name": "PIP Skinny",
                "is_base": False,
                "description": "$3M PIP only — defer non-PIP FF&E to Y3.",
                "kpis": {
                    "levered_irr": 0.2580, "equity_multiple": 2.28,
                    "year1_noi_usd": 4_950_000, "stabilized_noi_usd": 6_180_000,
                    "exit_cap_pct": 0.07, "year1_dscr": 1.69,
                },
            },
            {
                "name": "Aggressive Exit",
                "is_base": False,
                "description": "6.25% exit cap (vs 7% base).",
                "kpis": {
                    "levered_irr": 0.2710, "equity_multiple": 2.35,
                    "year1_noi_usd": 4_705_000, "stabilized_noi_usd": 6_302_000,
                    "exit_cap_pct": 0.0625, "year1_dscr": 1.57,
                },
            },
            {
                "name": "Downside Stress",
                "is_base": False,
                "description": "10% RevPAR haircut + 50bp cap expansion.",
                "kpis": {
                    "levered_irr": 0.1180, "equity_multiple": 1.55,
                    "year1_noi_usd": 4_180_000, "stabilized_noi_usd": 5_400_000,
                    "exit_cap_pct": 0.075, "year1_dscr": 1.32,
                },
            },
        ],
        "loi_draft": {
            "asset_name": "Kimpton Angler Hotel",
            "asset_address": "660 Washington Ave, Miami Beach, FL 33139",
            "rooms": 132,
            "proposed_price": 42_800_000,
            "proposed_price_per_key": 324_242,
            "binding_constraint": "irr",
            "rendered_markdown": (
                "# LETTER OF INTENT\n\n"
                "**To:** [Seller TBD]\n"
                "**From:** [Buyer Entity TBD]\n"
                "**Re:** Proposed Acquisition of Kimpton Angler Hotel\n"
                "**Property Address:** 660 Washington Ave, Miami Beach, FL 33139\n\n"
                "## 1. Property\n\n"
                "The Property consists of the Kimpton Angler Hotel comprising "
                "132 guest rooms, together with all related fixtures, FF&E, "
                "intangibles, operating licenses, and books and records.\n\n"
                "## 2. Purchase Price\n\n"
                "Buyer offers a purchase price of **$42,800,000** "
                "($324,242 per key), payable in cash at closing.\n\n"
                "## 3. Earnest Money\n\n"
                "Within three (3) business days of mutual execution of a "
                "Purchase and Sale Agreement, Buyer will deposit earnest "
                "money equal to 1.0% of the purchase price ($428,000).\n\n"
                "## 4. Due Diligence\n\n"
                "Buyer will have 30 days from PA execution to conduct "
                "customary due diligence.\n\n"
                "## 5. Closing\n\n"
                "Closing shall occur on or before 60 days following PA "
                "execution, subject to satisfaction of all closing "
                "conditions.\n\n"
                "## 6. Contingencies\n\n"
                "Buyer's obligation to close is contingent upon:\n"
                "   - Satisfactory Phase I ESA\n"
                "   - Satisfactory PIP estimate\n"
                "   - Title commitment review\n\n"
                "## 7. Validity\n\n"
                "This offer is valid until **10 business days from issuance**."
            ),
        },
    }


def kimpton_memo() -> dict[str, Any]:
    return {
        "deal_id": "kimpton-angler-2026",
        "memo_version": "1.0",
        "drafted_at": "2026-04-19T14:42:00Z",
        "drafted_by": "Fondok AI - Investment Memo Engine",
        "header": {
            "title": "Investment Committee Memorandum",
            "subject_property": "Kimpton Angler Hotel",
            "location": "Miami Beach, FL",
            "deal_stage": "Under NDA",
            "recommendation": "PROCEED TO LOI",
            "ic_date": "TBD",
            "lead_analyst": "Eshan Mehta",
            "workspace": "Brookfield Real Estate",
        },
        "sections": [
            {
                "section_id": "executive_summary",
                "title": "Executive Summary",
                "body": "Kimpton Angler is a compelling value-add acquisition in the South Beach submarket at $36.4M ($276K/key) — a 22% discount to recent comparable lifestyle-tier transactions. The basis provides meaningful downside protection and supports a 23.5% levered IRR over a 5-year hold.",
            },
            {
                "section_id": "investment_thesis",
                "title": "Investment Thesis",
                "body": "The Brickell-adjacent location captures both leisure and corporate demand, and Kimpton brand affiliation commands a 14% ADR premium versus independent boutique competitors. STR data shows the asset trailing the comp set on RGI by 4 points relative to top performers, suggesting near-term yield management upside.",
            },
            {
                "section_id": "recommendation",
                "title": "Recommendation",
                "body": "We recommend proceeding to LOI at the current ask. PIP requirement of $5.3M ($40K/key) is in line with brand standards refresh and is captured in Year 1 capital plan. Senior debt sized at 65% LTC delivers 1.57x DSCR with comfortable covenant headroom.",
            },
            {
                "section_id": "key_insights",
                "title": "Key Insights",
                "items": [
                    {"title": "Prime South Beach Location", "body": "Walking distance to ocean and Lincoln Road; positioned for both leisure compression weekends and corporate weekday demand from Brickell."},
                    {"title": "Lifestyle Brand Premium", "body": "Kimpton affiliation delivers a 14% ADR premium versus independent boutique competitors with comparable amenity packages."},
                    {"title": "Seasonal Concentration", "body": "Q1 RevPAR runs 80% above Q3 trough — strong seasonal hedging in revenue model is critical for stable distributions."},
                    {"title": "Attractive Basis", "body": "$276K/key represents a 22% discount to replacement cost and 18% discount to last-trade lifestyle-tier comp set."},
                ],
            },
            {
                "section_id": "risk_assessment",
                "title": "Risk Assessment",
                "overall_risk_score": 24,
                "overall_risk_tier": "Low Risk",
                "subscores": [
                    {"name": "RevPAR Volatility", "tier": "Low Risk", "score": 32},
                    {"name": "Market Supply Risk", "tier": "Medium Risk", "score": 38},
                    {"name": "Operator Risk", "tier": "Low Risk", "score": 18},
                    {"name": "Capital Needs", "tier": "Low Risk", "score": 28},
                ],
            },
            {
                "section_id": "variance_disclosure",
                "title": "Variance Disclosure",
                "body": "Broker proforma NOI of $5.20M is materially above T-12 actual of $4.18M (-19.6 percent variance, CRITICAL flag). Underwriting uses T-12 as base, with broker proforma achievable only after PIP completion in Year 2.",
            },
        ],
        "appendix": {
            "documents_reviewed": [
                "Offering_Memorandum_Final.pdf",
                "T12_FinancialStatement.xlsx",
                "STR_MarketReport_Q1.pdf",
                "Monthly_PL_2024_2025.xlsx",
                "PIP_Estimate_2026.pdf",
                "Lender_Term_Sheet.pdf",
                "STR_Comp_Set_Detail.pdf",
                "Property_Survey_2024.pdf",
            ],
            "engines_run": ["investment", "p_and_l", "debt", "cash_flow", "returns", "partnership"],
            "ai_confidence": 0.87,
        },
    }


def _amortizing_schedule(
    *, loan: float, annual_rate: float, amortization_years: int, months: int
) -> list[dict[str, float | int]]:
    """A level-payment schedule in the debt engine's ``monthly_schedule`` shape."""
    r = annual_rate / 12.0
    n = amortization_years * 12
    pmt = loan * (r * (1 + r) ** n) / ((1 + r) ** n - 1)
    rows: list[dict[str, float | int]] = []
    bal = loan
    for m in range(1, months + 1):
        interest = bal * r
        principal = pmt - interest
        bal -= principal
        rows.append(
            {
                "month": m,
                "interest": round(interest, 2),
                "principal": round(principal, 2),
                "payment": round(pmt, 2),
                "ending_balance": round(bal, 2),
            }
        )
    return rows


def _sensitivity_engine_output() -> dict[str, Any]:
    """A ``SensitivityOutput``-shaped block: 5x5 levered IRR over exit cap x
    RevPAR growth, base cell in the middle (test data)."""
    rows = [0.060, 0.065, 0.070, 0.075, 0.080]
    cols = [0.01, 0.02, 0.03, 0.04, 0.05]
    cells = []
    for i, rv in enumerate(rows):
        for j, cv in enumerate(cols):
            value = round(0.2348 - (i - 2) * 0.021 + (j - 2) * 0.016, 4)
            cells.append(
                {
                    "row_value": rv,
                    "col_value": cv,
                    "value": value,
                    "is_base": i == 2 and j == 2,
                }
            )
    return {
        "row_variable": "exit_cap_rate",
        "col_variable": "revpar_growth",
        "metric": "levered_irr",
        "rows": rows,
        "cols": cols,
        "cells": cells,
    }


__all__ = [
    "kimpton_deal",
    "kimpton_memo",
    "kimpton_model",
]
