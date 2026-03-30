# ──────────────────────────────────────────────────────────────────────────────
# Geographic constants: US state → region (1-7), then region pair → zone (2-6)
# ──────────────────────────────────────────────────────────────────────────────

STATE_REGIONS = {
    # Northeast (1)
    "ME": 1, "NH": 1, "VT": 1, "MA": 1, "RI": 1, "CT": 1,
    "NY": 1, "NJ": 1, "PA": 1, "DE": 1, "MD": 1, "DC": 1,
    # Southeast (2)
    "VA": 2, "WV": 2, "NC": 2, "SC": 2, "GA": 2, "FL": 2,
    "AL": 2, "MS": 2, "TN": 2, "KY": 2,
    # Midwest-East (3)
    "OH": 3, "IN": 3, "MI": 3, "IL": 3, "WI": 3, "MN": 3,
    # Midwest-West / Plains (4)
    "IA": 4, "MO": 4, "ND": 4, "SD": 4, "NE": 4, "KS": 4,
    # South-Central (5)
    "AR": 5, "LA": 5, "OK": 5, "TX": 5,
    # Mountain (6)
    "MT": 6, "ID": 6, "WY": 6, "CO": 6, "NM": 6, "AZ": 6,
    "UT": 6, "NV": 6,
    # Pacific (7)
    "WA": 7, "OR": 7, "CA": 7, "AK": 7, "HI": 7,
}

# (origin_region, dest_region) → UPS/FedEx-style zone (2-6)
ZONE_MATRIX = {
    (1, 1): 2, (1, 2): 3, (1, 3): 4, (1, 4): 5, (1, 5): 5, (1, 6): 6, (1, 7): 6,
    (2, 1): 3, (2, 2): 2, (2, 3): 3, (2, 4): 4, (2, 5): 4, (2, 6): 5, (2, 7): 6,
    (3, 1): 4, (3, 2): 3, (3, 3): 2, (3, 4): 3, (3, 5): 4, (3, 6): 5, (3, 7): 5,
    (4, 1): 5, (4, 2): 4, (4, 3): 3, (4, 4): 2, (4, 5): 3, (4, 6): 4, (4, 7): 5,
    (5, 1): 5, (5, 2): 4, (5, 3): 4, (5, 4): 3, (5, 5): 2, (5, 6): 4, (5, 7): 5,
    (6, 1): 6, (6, 2): 5, (6, 3): 5, (6, 4): 4, (6, 5): 4, (6, 6): 2, (6, 7): 3,
    (7, 1): 6, (7, 2): 6, (7, 3): 5, (7, 4): 5, (7, 5): 5, (7, 6): 3, (7, 7): 2,
}

ZONE_INTL = 99  # sentinel for all international shipments

# ──────────────────────────────────────────────────────────────────────────────
# DIM weight divisors (cubic inches per pound)
# ──────────────────────────────────────────────────────────────────────────────
DIM_DIVISOR_DOMESTIC = 139
DIM_DIVISOR_INTL = 166

# ──────────────────────────────────────────────────────────────────────────────
# Fuel surcharges (applied to raw rate)
# ──────────────────────────────────────────────────────────────────────────────
FUEL_SURCHARGE_DOMESTIC = 0.1625   # 16.25% — realistic 2024-era domestic
FUEL_SURCHARGE_INTL = 0.2100       # 21.00% — international

# ──────────────────────────────────────────────────────────────────────────────
# LTL threshold
# ──────────────────────────────────────────────────────────────────────────────
LTL_MIN_WEIGHT_LB = 150.0

# ──────────────────────────────────────────────────────────────────────────────
# BW Divisions used in the POC
# bias values:
#   ups_heavy       – prefers UPS Ground even when FedEx is cheaper
#   fedex_loyal     – prefers FedEx regardless of UPS being cheaper
#   expedite_heavy  – frequently uses 2Day/Overnight when Ground would arrive in time
#   optimal         – near-optimal selection (benchmark division)
#   overnight_tendency – overuses Overnight for non-urgent shipments
# ──────────────────────────────────────────────────────────────────────────────
DIVISIONS = [
    {"name": "BW Packaging",    "state": "WI", "bias": "ups_heavy",          "intl_rate": 0.05, "expedite_rate": 0.08},
    {"name": "BW Converting",   "state": "VA", "bias": "fedex_loyal",         "intl_rate": 0.03, "expedite_rate": 0.12},
    {"name": "BW Papersystems", "state": "MN", "bias": "expedite_heavy",      "intl_rate": 0.04, "expedite_rate": 0.22},
    {"name": "BW Design Group", "state": "IL", "bias": "optimal",             "intl_rate": 0.06, "expedite_rate": 0.07},
    {"name": "BW Forsyth",      "state": "TX", "bias": "overnight_tendency",  "intl_rate": 0.08, "expedite_rate": 0.09},
]

# ──────────────────────────────────────────────────────────────────────────────
# Destination sampling pools (weighted by manufacturing / customer volume)
# ──────────────────────────────────────────────────────────────────────────────
US_DEST_STATES_WEIGHTED = (
    ["CA"] * 12 + ["TX"] * 9 + ["FL"] * 8 + ["NY"] * 7 + ["OH"] * 5 +
    ["IL"] * 5 + ["PA"] * 5 + ["MI"] * 4 + ["GA"] * 4 + ["NC"] * 4 +
    ["WA"] * 3 + ["AZ"] * 3 + ["MA"] * 3 + ["TN"] * 3 + ["MO"] * 2 +
    ["IN"] * 2 + ["WI"] * 2 + ["MN"] * 2 + ["CO"] * 2 + ["VA"] * 2 +
    ["NJ"] * 2 + ["OR"] * 2 + ["KY"] * 1 + ["AL"] * 1 + ["SC"] * 1 +
    ["UT"] * 1 + ["NV"] * 1 + ["KS"] * 1 + ["NE"] * 1 + ["IA"] * 1
)

INTL_DEST_COUNTRIES_WEIGHTED = (
    ["DE"] * 25 + ["GB"] * 20 + ["CA"] * 15 + ["NL"] * 10 + ["BR"] * 8 +
    ["IN"] * 7 + ["CN"] * 7 + ["AU"] * 5 + ["SG"] * 3
)

# Human-readable country names for display
COUNTRY_NAMES = {
    "US": "United States", "DE": "Germany", "GB": "United Kingdom",
    "CA": "Canada", "NL": "Netherlands", "BR": "Brazil",
    "IN": "India", "CN": "China", "AU": "Australia", "SG": "Singapore",
    "FR": "France", "IT": "Italy", "MX": "Mexico", "JP": "Japan",
}

# ──────────────────────────────────────────────────────────────────────────────
# Currency
# ──────────────────────────────────────────────────────────────────────────────
USD_TO_INR = 83.5   # fixed reference rate for POC display

# ──────────────────────────────────────────────────────────────────────────────
# Product categories — BW-relevant items with default handling tier
#
# handling_tier:
#   "standard"  – no special packing
#   "fragile"   – bubble wrap + foam; adds padding and special-handling fee
#   "high_value"– fragile treatment + declared-value surcharge recommended
#   "heavy"     – industrial parts; no special wrap but may need strapping
#
# padding_per_side_in: extra inches added to EACH side (so total L grows by 2×)
# extra_weight_lb:     weight of packaging materials added
# material_cost_usd:   cost of packing materials (bubble wrap, foam, inserts)
# carrier_surcharge_usd: per-shipment "special handling" fee (UPS/FedEx)
# ltl_not_recommended: True → warn user that LTL is risky for this category
# ──────────────────────────────────────────────────────────────────────────────
PRODUCT_CATEGORIES = {
    "standard_parts": {
        "label":               "Standard Mechanical Parts",
        "handling_tier":       "standard",
        "padding_per_side_in": 0.0,
        "extra_weight_lb":     0.0,
        "material_cost_usd":   0.0,
        "carrier_surcharge_usd": 0.0,
        "ltl_not_recommended": False,
        "icon":                "⚙️",
    },
    "electronics": {
        "label":               "Electronics / PCBs / Controllers",
        "handling_tier":       "fragile",
        "padding_per_side_in": 2.0,    # 2" foam on every face
        "extra_weight_lb":     1.0,
        "material_cost_usd":   5.50,
        "carrier_surcharge_usd": 4.50, # UPS/FedEx special handling
        "ltl_not_recommended": True,
        "icon":                "🔌",
    },
    "sensors": {
        "label":               "Sensors & Precision Instruments",
        "handling_tier":       "fragile",
        "padding_per_side_in": 1.5,
        "extra_weight_lb":     0.5,
        "material_cost_usd":   4.00,
        "carrier_surcharge_usd": 4.50,
        "ltl_not_recommended": True,
        "icon":                "📡",
    },
    "control_panels": {
        "label":               "Control Panels / HMI Displays",
        "handling_tier":       "fragile",
        "padding_per_side_in": 2.5,
        "extra_weight_lb":     3.0,
        "material_cost_usd":   12.00,
        "carrier_surcharge_usd": 10.00,
        "ltl_not_recommended": False,  # panels often need LTL anyway
        "icon":                "🖥️",
    },
    "glass_optical": {
        "label":               "Glass / Optical Components",
        "handling_tier":       "high_value",
        "padding_per_side_in": 3.0,    # thick foam + custom insert
        "extra_weight_lb":     2.0,
        "material_cost_usd":   18.00,
        "carrier_surcharge_usd": 10.00,
        "ltl_not_recommended": True,
        "icon":                "🔬",
    },
    "hydraulic": {
        "label":               "Hydraulic / Pneumatic Components",
        "handling_tier":       "heavy",
        "padding_per_side_in": 0.5,    # just end caps / bag
        "extra_weight_lb":     0.5,
        "material_cost_usd":   2.00,
        "carrier_surcharge_usd": 0.0,
        "ltl_not_recommended": False,
        "icon":                "🔧",
    },
    "sub_assemblies": {
        "label":               "Mechanical Sub-Assemblies",
        "handling_tier":       "heavy",
        "padding_per_side_in": 0.5,
        "extra_weight_lb":     1.0,
        "material_cost_usd":   3.00,
        "carrier_surcharge_usd": 0.0,
        "ltl_not_recommended": False,
        "icon":                "🏭",
    },
    "field_service_kit": {
        "label":               "Field Service / Spare Parts Kit",
        "handling_tier":       "standard",
        "padding_per_side_in": 1.0,
        "extra_weight_lb":     0.5,
        "material_cost_usd":   1.50,
        "carrier_surcharge_usd": 0.0,
        "ltl_not_recommended": False,
        "icon":                "🧰",
    },
}
