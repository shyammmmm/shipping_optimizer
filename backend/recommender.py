"""
recommender.py — Phase 1 rule-based carrier recommendation engine.

Core logic:
  1. Calculate DIM weight and billed weight.
  2. Resolve shipping zone from origin/destination.
  3. For each eligible carrier, look up rates from SQLite and compute total cost.
  4. Filter by deadline, sort by cost, attach badges.

Phase 2 (ML) will replace step 3 with model inference while keeping the
same input/output contract.
"""

import math
from typing import Optional

from constants import (
    STATE_REGIONS, ZONE_MATRIX, ZONE_INTL,
    DIM_DIVISOR_DOMESTIC, DIM_DIVISOR_INTL,
    FUEL_SURCHARGE_DOMESTIC, FUEL_SURCHARGE_INTL,
    LTL_MIN_WEIGHT_LB, PRODUCT_CATEGORIES,
)
from database import get_connection


# ──────────────────────────────────────────────────────────────────────────────
# Pure helper functions (no DB, importable by generate_data.py)
# ──────────────────────────────────────────────────────────────────────────────

def get_zone(origin_state: str, dest_state: Optional[str], dest_country: str) -> int:
    if dest_country.upper() != "US":
        return ZONE_INTL
    r_orig = STATE_REGIONS.get(origin_state.upper(), 3)
    r_dest = STATE_REGIONS.get((dest_state or "IL").upper(), 3)
    return ZONE_MATRIX.get((r_orig, r_dest), 4)


def calc_dim_weight(length_in: float, width_in: float, height_in: float, is_intl: bool) -> float:
    divisor = DIM_DIVISOR_INTL if is_intl else DIM_DIVISOR_DOMESTIC
    return math.ceil((length_in * width_in * height_in) / divisor)


def get_freight_class(weight_lb: float, length_in: float, width_in: float, height_in: float) -> int:
    """NMFC freight class from shipment density."""
    volume_cuft = (length_in * width_in * height_in) / 1728.0
    if volume_cuft <= 0:
        return 100
    density = weight_lb / volume_cuft
    thresholds = [
        (50, 50), (35, 55), (30, 65), (22.5, 70), (15, 77),
        (13.5, 85), (12, 92), (10, 100), (8, 110), (6, 125),
        (4, 150), (2, 175), (1, 200),
    ]
    for min_d, fc in thresholds:
        if density >= min_d:
            return fc
    return 250


def get_distance_band(zone: int) -> str:
    if zone <= 3:   return "short"
    if zone == 4:   return "medium"
    return "long"


def calculate_parcel_cost(base_rate: float, per_lb_rate: float,
                           weight_min: float, billable_weight: float,
                           is_intl: bool) -> float:
    fuel = FUEL_SURCHARGE_INTL if is_intl else FUEL_SURCHARGE_DOMESTIC
    raw = base_rate + (billable_weight - weight_min) * per_lb_rate
    return round(raw * (1 + fuel), 2)


def calculate_ltl_cost(rate_per_cwt: float, billable_weight: float,
                        distance_band: str) -> float:
    min_charges = {"short": 75.0, "medium": 125.0, "long": 175.0}
    raw = (billable_weight / 100.0) * rate_per_cwt
    raw = max(raw, min_charges.get(distance_band, 75.0))
    return round(raw * (1 + FUEL_SURCHARGE_DOMESTIC), 2)


# ──────────────────────────────────────────────────────────────────────────────
# Box recommendation
# ──────────────────────────────────────────────────────────────────────────────

def get_box_recommendation(weight_lb: float, length_in: float,
                             width_in: float, height_in: float,
                             conn) -> dict:
    boxes = conn.execute(
        "SELECT id,name,length_in,width_in,height_in,max_weight_lb,unit_cost "
        "FROM boxes ORDER BY length_in*width_in*height_in ASC"
    ).fetchall()
    for box in boxes:
        if (box["length_in"] >= length_in and box["width_in"] >= width_in
                and box["height_in"] >= height_in
                and box["max_weight_lb"] >= weight_lb):
            return dict(box)
    return dict(boxes[-1])  # fallback: largest box


# ──────────────────────────────────────────────────────────────────────────────
# Main recommendation function
# ──────────────────────────────────────────────────────────────────────────────

def apply_packaging(
    weight_lb: float,
    length_in: float,
    width_in: float,
    height_in: float,
    product_category: Optional[str],
) -> dict:
    """
    Returns adjusted dimensions/weight and all packaging cost components.
    """
    spec = PRODUCT_CATEGORIES.get(product_category or "standard_parts",
                                   PRODUCT_CATEGORIES["standard_parts"])
    pad = spec["padding_per_side_in"]
    adj_length = length_in + pad * 2
    adj_width  = width_in  + pad * 2
    adj_height = height_in + pad * 2
    adj_weight = weight_lb + spec["extra_weight_lb"]

    return {
        "adj_length_in":         adj_length,
        "adj_width_in":          adj_width,
        "adj_height_in":         adj_height,
        "adj_weight_lb":         adj_weight,
        "material_cost_usd":     spec["material_cost_usd"],
        "carrier_surcharge_usd": spec["carrier_surcharge_usd"],
        "total_packaging_cost":  round(spec["material_cost_usd"] + spec["carrier_surcharge_usd"], 2),
        "handling_tier":         spec["handling_tier"],
        "ltl_not_recommended":   spec["ltl_not_recommended"],
        "category_label":        spec["label"],
        "padding_per_side_in":   pad,
        "extra_weight_lb":       spec["extra_weight_lb"],
    }


def get_recommendations(
    origin_state: str,
    dest_state: Optional[str],
    dest_country: str,
    weight_lb: float,
    length_in: float,
    width_in: float,
    height_in: float,
    deadline_days: int,
    product_category: Optional[str] = None,
    conn=None,
) -> dict:
    """
    Returns a dict with:
      - recommendations: list sorted cheapest first
      - shipment_details: weight, zone, DIM info
      - packaging: packaging cost breakdown
      - recommended_box: best-fit box from catalog
    """
    close_conn = conn is None
    if close_conn:
        conn = get_connection()

    try:
        # ── Apply packaging adjustments first ───────────────────────────────
        pkg = apply_packaging(weight_lb, length_in, width_in, height_in, product_category)
        eff_length = pkg["adj_length_in"]
        eff_width  = pkg["adj_width_in"]
        eff_height = pkg["adj_height_in"]
        eff_weight = pkg["adj_weight_lb"]

        is_intl = dest_country.upper() != "US"
        zone = get_zone(origin_state, dest_state, dest_country)
        dim_weight = calc_dim_weight(eff_length, eff_width, eff_height, is_intl)
        billable_weight = max(eff_weight, float(dim_weight))

        is_ltl_eligible = (billable_weight >= LTL_MIN_WEIGHT_LB and not is_intl)
        if pkg["ltl_not_recommended"]:
            is_ltl_eligible = False     # suppress LTL for fragile categories

        freight_class = None
        distance_band = get_distance_band(zone)

        if is_ltl_eligible:
            freight_class = get_freight_class(eff_weight, eff_length, eff_width, eff_height)

        # ── Load carrier meta ────────────────────────────────────────────────
        carriers = conn.execute(
            "SELECT id,name,service_code,service_name,carrier_type FROM carriers WHERE is_active=1"
        ).fetchall()

        # ── Parcel rates for this zone / weight ──────────────────────────────
        parcel_rates = {}
        for row in conn.execute(
            "SELECT carrier_id,weight_min_lb,weight_max_lb,base_rate,per_lb_rate,transit_days "
            "FROM carrier_rates WHERE zone=? AND weight_min_lb<=? AND weight_max_lb>?",
            (zone, billable_weight, billable_weight),
        ):
            parcel_rates[row["carrier_id"]] = dict(row)

        # ── LTL rates ────────────────────────────────────────────────────────
        ltl_rates = {}
        if is_ltl_eligible and freight_class:
            for row in conn.execute(
                "SELECT carrier_id,rate_per_cwt FROM ltl_rates "
                "WHERE freight_class=? AND distance_band=?",
                (freight_class, distance_band),
            ):
                ltl_rates[row["carrier_id"]] = row["rate_per_cwt"]

        # ── Build option list ────────────────────────────────────────────────
        recommendations = []
        ltl_transit = {2: 2, 3: 2, 4: 3, 5: 4, 6: 5}

        for c in carriers:
            ctype = c["carrier_type"]
            cid   = c["id"]

            # Type filters
            if ctype == "international" and not is_intl:   continue
            if ctype == "parcel"        and is_intl:       continue
            if ctype == "ltl"           and not is_ltl_eligible: continue
            if ctype == "parcel"        and is_ltl_eligible:    continue

            # Cost + transit
            if ctype == "ltl":
                rate = ltl_rates.get(cid)
                if rate is None: continue
                cost = calculate_ltl_cost(rate, billable_weight, distance_band)
                transit = ltl_transit.get(zone, 3)
                cost_detail = {
                    "rate_per_cwt": rate,
                    "freight_class": freight_class,
                    "distance_band": distance_band,
                }
            else:
                rate = parcel_rates.get(cid)
                if rate is None: continue
                cost = calculate_parcel_cost(
                    rate["base_rate"], rate["per_lb_rate"],
                    rate["weight_min_lb"], billable_weight, is_intl,
                )
                transit = rate["transit_days"]
                fuel_pct = FUEL_SURCHARGE_INTL if is_intl else FUEL_SURCHARGE_DOMESTIC
                raw = rate["base_rate"] + (billable_weight - rate["weight_min_lb"]) * rate["per_lb_rate"]
                cost_detail = {
                    "base_rate":      round(rate["base_rate"], 2),
                    "per_lb_charge":  round((billable_weight - rate["weight_min_lb"]) * rate["per_lb_rate"], 2),
                    "fuel_surcharge": round(raw * fuel_pct, 2),
                }

            if transit > deadline_days:
                continue

            # Add carrier special-handling surcharge for fragile categories
            surcharge = pkg["carrier_surcharge_usd"]
            total_cost = round(cost + surcharge, 2)

            recommendations.append({
                "carrier":              c["service_code"],
                "carrier_name":         c["service_name"],
                "carrier_type":         ctype,
                "freight_cost":         cost,
                "packaging_surcharge":  surcharge,
                "cost":                 total_cost,   # freight + carrier surcharge
                "transit_days":         transit,
                "cost_detail":          cost_detail,
                "badges":               [],
                "is_recommended":       False,
            })

        # ── Sort and badge ───────────────────────────────────────────────────
        recommendations.sort(key=lambda x: (x["cost"], x["transit_days"]))

        if recommendations:
            recommendations[0]["is_recommended"] = True
            recommendations[0]["badges"].append("Best Rate")

            fastest = min(recommendations, key=lambda x: x["transit_days"])
            if fastest["carrier"] != recommendations[0]["carrier"]:
                fastest["badges"].append("Fastest")

        # ── Box recommendation (sized for padded dimensions) ─────────────────
        box = get_box_recommendation(eff_weight, eff_length, eff_width, eff_height, conn)

        # Total landed cost = carrier cost + packaging materials
        if recommendations:
            for r in recommendations:
                r["total_with_packaging"] = round(r["cost"] + pkg["material_cost_usd"], 2)

        return {
            "recommendations": recommendations,
            "shipment_details": {
                "actual_weight_lb":    weight_lb,
                "eff_weight_lb":       eff_weight,
                "dim_weight_lb":       float(dim_weight),
                "billable_weight_lb":  billable_weight,
                "dim_applies":         dim_weight > eff_weight,
                "zone":                zone,
                "is_international":    is_intl,
                "freight_class":       freight_class,
                "distance_band":       distance_band,
                "eff_dims":            f"{eff_length:.1f}\" × {eff_width:.1f}\" × {eff_height:.1f}\"",
            },
            "packaging": {
                "category":            pkg["category_label"],
                "handling_tier":       pkg["handling_tier"],
                "padding_per_side_in": pkg["padding_per_side_in"],
                "extra_weight_lb":     pkg["extra_weight_lb"],
                "material_cost_usd":   pkg["material_cost_usd"],
                "carrier_surcharge_usd": pkg["carrier_surcharge_usd"],
                "total_packaging_cost": pkg["total_packaging_cost"],
                "ltl_suppressed":      pkg["ltl_not_recommended"],
            },
            "recommended_box": box,
        }

    finally:
        if close_conn:
            conn.close()
