"""
international_routes.py — International transit hub selection & pricing.

Replaces the DHL Express/Economy black-box with real multi-hub routing:
  - Air freight: via Dubai, Frankfurt, Singapore, London, Seoul, Hong Kong, etc.
  - Ocean LCL:   less-than-container-load, priced per CBM
  - Ocean FCL:   full container (20ft / 40ft), flat rate

Pricing models
──────────────
Air freight:
  chargeable_kg = max(actual_kg, volume_kg)
  volume_kg = (L_cm × W_cm × H_cm) / 6000       ← IATA volumetric standard
  total = max(min_charge, chargeable_kg × rate_per_kg) × (1+fuel) + handling

Ocean LCL (W/M ratio — 1 metric ton = 1 CBM):
  chargeable_cbm = max(volume_cbm, weight_metric_ton)
  total = max(min_charge, chargeable_cbm × rate_per_cbm) × (1+fuel) + handling

Ocean FCL (flat rate per container):
  total = fcl_20ft_rate or fcl_40ft_rate × (1+fuel) + handling
  container chosen by volume: <10 CBM → 20ft, ≥10 CBM → 40ft
"""

import math
from typing import Optional

# ── Unit conversion constants ────────────────────────────────────────────────
LB_TO_KG            = 0.453592
IN_TO_CM            = 2.54
CUBIC_IN_TO_CBM     = 0.0000163871   # 1 in³ = 1.639×10⁻⁵ m³
LB_TO_METRIC_TON    = 0.000453592

# LCL threshold: below this volume, LCL becomes uneconomical vs air (min charges)
LCL_MIN_WEIGHT_LB   = 100.0
LCL_MIN_DEADLINE    = 12            # days — must have enough time for ocean

# FCL eligible thresholds
FCL_MIN_VOLUME_CBM  = 3.0           # below this, LCL is cheaper than FCL
FCL_MIN_DEADLINE    = 18

# Container capacity (usable, not gross)
FCL_20FT_MAX_CBM    = 25.0
FCL_40FT_MAX_CBM    = 55.0


# ── Origin region mapping ────────────────────────────────────────────────────

_EAST_STATES = {
    'ME','NH','VT','MA','RI','CT','NY','NJ','PA','DE','MD','DC',
    'VA','WV','NC','SC','GA','FL','AL','MS','TN','KY',
}
_WEST_STATES = {
    'WA','OR','CA','AK','HI','MT','ID','WY','CO','NM','AZ','UT','NV',
}

def get_us_origin_region(state: str) -> str:
    """Map US state → 'US_EAST' | 'US_CENTRAL' | 'US_WEST'."""
    s = state.upper()
    if s in _EAST_STATES: return 'US_EAST'
    if s in _WEST_STATES: return 'US_WEST'
    return 'US_CENTRAL'


# ── Weight & volume calculations ─────────────────────────────────────────────

def calc_air_weights(weight_lb: float, length_in: float,
                     width_in: float, height_in: float) -> dict:
    """Returns actual_kg, volume_kg, chargeable_kg for air freight."""
    actual_kg  = weight_lb * LB_TO_KG
    l_cm = length_in * IN_TO_CM
    w_cm = width_in  * IN_TO_CM
    h_cm = height_in * IN_TO_CM
    volume_kg  = (l_cm * w_cm * h_cm) / 6000.0
    chargeable = max(actual_kg, volume_kg)
    return {
        'actual_kg':      round(actual_kg,  3),
        'volume_kg':      round(volume_kg,  3),
        'chargeable_kg':  round(chargeable, 3),
        'dim_applies':    volume_kg > actual_kg,
    }


def calc_volume_cbm(length_in: float, width_in: float, height_in: float) -> float:
    """Convert cubic inches to cubic metres (CBM)."""
    return round(length_in * width_in * height_in * CUBIC_IN_TO_CBM, 5)


def get_container_type(volume_cbm: float, weight_lb: float) -> str:
    """Recommend LCL, 20ft FCL, or 40ft FCL."""
    # FCL triggered by either volume or heavy weight (>= 2200 lbs ≈ 1 metric ton)
    fcl_by_volume = volume_cbm >= FCL_MIN_VOLUME_CBM
    fcl_by_weight = weight_lb >= 2200
    if not fcl_by_volume and not fcl_by_weight:
        return 'LCL'
    return '20ft FCL' if volume_cbm < FCL_40FT_MAX_CBM / 2 else '40ft FCL'


# ── Per-route cost calculators ───────────────────────────────────────────────

def _price_air(route: dict, weights: dict) -> float:
    chargeable = weights['chargeable_kg']
    base  = max(route['min_charge'] or 0.0,
                chargeable * (route['rate_per_kg'] or 0.0))
    fuel  = base * (route['fuel_surcharge_pct'] or 0.0)
    total = base + fuel + (route['handling_fee'] or 0.0)
    return round(total, 2)


def _price_lcl(route: dict, volume_cbm: float, weight_lb: float) -> float:
    weight_ton     = weight_lb * LB_TO_METRIC_TON
    chargeable_cbm = max(volume_cbm, weight_ton)   # W/M ratio
    base  = max(route['min_charge'] or 0.0,
                chargeable_cbm * (route['rate_per_cbm'] or 0.0))
    fuel  = base * (route['fuel_surcharge_pct'] or 0.0)
    total = base + fuel + (route['handling_fee'] or 0.0)
    return round(total, 2)


def _price_fcl(route: dict, container_type: str) -> float:
    if '40ft' in container_type:
        base = route['fcl_40ft_rate'] or (route['fcl_20ft_rate'] or 0) * 1.55
    else:
        base = route['fcl_20ft_rate'] or 0.0
    fuel  = base * (route['fuel_surcharge_pct'] or 0.0)
    total = base + fuel + (route['handling_fee'] or 0.0)
    return round(total, 2)


# ── Main public function ─────────────────────────────────────────────────────

def get_international_routes(
    origin_state: str,
    dest_country: str,
    weight_lb: float,
    length_in: float,
    width_in: float,
    height_in: float,
    deadline_days: int,
    product_category: Optional[str] = None,
    packaging_info: Optional[dict] = None,
    conn = None,
) -> dict:
    """
    Returns a recommendations list + shipment_details dict for international
    shipments, using the transit_routes table.

    packaging_info — if provided (from recommender.apply_packaging), the
    effective (padded) dimensions/weight are used for calculation.
    """
    from database import get_connection
    close = conn is None
    if close:
        conn = get_connection()

    try:
        # Use padded dimensions/weight if packaging was applied
        if packaging_info:
            eff_weight = packaging_info['adj_weight_lb']
            eff_l = packaging_info['adj_length_in']
            eff_w = packaging_info['adj_width_in']
            eff_h = packaging_info['adj_height_in']
        else:
            eff_weight, eff_l, eff_w, eff_h = weight_lb, length_in, width_in, height_in

        origin_region = get_us_origin_region(origin_state)
        air_weights   = calc_air_weights(eff_weight, eff_l, eff_w, eff_h)
        volume_cbm    = calc_volume_cbm(eff_l, eff_w, eff_h)
        container_type = get_container_type(volume_cbm, eff_weight)

        # Fragile categories → suppress ocean (rough LCL handling)
        FRAGILE_CATS = {'electronics', 'sensors', 'control_panels', 'glass_optical'}
        is_fragile   = (product_category or '') in FRAGILE_CATS

        eligible_modes = ['air']
        if (not is_fragile and eff_weight >= LCL_MIN_WEIGHT_LB
                and deadline_days >= LCL_MIN_DEADLINE):
            eligible_modes.append('ocean_lcl')
        if (not is_fragile and deadline_days >= FCL_MIN_DEADLINE
                and (volume_cbm >= FCL_MIN_VOLUME_CBM
                     or eff_weight >= 2200)):
            eligible_modes.append('ocean_fcl')

        # ── Query matching routes ────────────────────────────────────────────
        placeholders = ','.join('?' * len(eligible_modes))
        rows = conn.execute(f"""
            SELECT * FROM transit_routes
            WHERE dest_country = ?
              AND (origin_region = ? OR origin_region = 'ANY')
              AND mode IN ({placeholders})
              AND transit_days_max <= ?
              AND is_active = 1
            ORDER BY mode, transit_days_min
        """, (dest_country.upper(), origin_region, *eligible_modes, deadline_days)
        ).fetchall()

        # ── Price each route ────────────────────────────────────────────────
        pkg_material = (packaging_info or {}).get('material_cost_usd', 0.0)
        pkg_surcharge = (packaging_info or {}).get('carrier_surcharge_usd', 0.0)

        recommendations = []
        for row in rows:
            r = dict(row)
            mode = r['mode']

            if mode == 'air':
                freight_cost = _price_air(r, air_weights)
                cost_detail = {
                    'chargeable_kg':  air_weights['chargeable_kg'],
                    'actual_kg':      air_weights['actual_kg'],
                    'volume_kg':      air_weights['volume_kg'],
                    'rate_per_kg':    r['rate_per_kg'],
                    'base_rate':      round(max(r['min_charge'] or 0,
                                               air_weights['chargeable_kg'] * (r['rate_per_kg'] or 0)), 2),
                    'fuel_surcharge_amt': round(
                        max(r['min_charge'] or 0,
                            air_weights['chargeable_kg'] * (r['rate_per_kg'] or 0))
                        * (r['fuel_surcharge_pct'] or 0), 2),
                    'handling_fee':   r['handling_fee'],
                }
                transit_days = r['transit_days_min']

            elif mode == 'ocean_lcl':
                freight_cost = _price_lcl(r, volume_cbm, eff_weight)
                wt = eff_weight * LB_TO_METRIC_TON
                chargeable_cbm = max(volume_cbm, wt)
                cost_detail = {
                    'volume_cbm':      round(volume_cbm, 4),
                    'weight_ton':      round(wt, 4),
                    'chargeable_cbm':  round(chargeable_cbm, 4),
                    'rate_per_cbm':    r['rate_per_cbm'],
                    'base_rate':       round(max(r['min_charge'] or 0,
                                                chargeable_cbm * (r['rate_per_cbm'] or 0)), 2),
                    'fuel_surcharge_amt': round(
                        max(r['min_charge'] or 0,
                            chargeable_cbm * (r['rate_per_cbm'] or 0))
                        * (r['fuel_surcharge_pct'] or 0), 2),
                    'handling_fee':   r['handling_fee'],
                }
                transit_days = r['transit_days_min']

            else:  # ocean_fcl
                freight_cost = _price_fcl(r, container_type)
                cost_detail = {
                    'container_type':  container_type,
                    'volume_cbm':      round(volume_cbm, 4),
                    'fcl_base_rate':   r['fcl_40ft_rate'] if '40ft' in container_type else r['fcl_20ft_rate'],
                    'fuel_surcharge_amt': round(
                        (r['fcl_40ft_rate'] if '40ft' in container_type else r['fcl_20ft_rate'])
                        * (r['fuel_surcharge_pct'] or 0), 2),
                    'handling_fee':   r['handling_fee'],
                }
                transit_days = r['transit_days_min']

            # Add packaging surcharge to freight cost
            total_freight = round(freight_cost + pkg_surcharge, 2)
            total_with_pkg = round(total_freight + pkg_material, 2)

            recommendations.append({
                # Standard fields (same shape as domestic)
                'carrier':              r['carrier'],
                'carrier_name':         r['carrier'],
                'carrier_type':         mode,
                'freight_cost':         freight_cost,
                'packaging_surcharge':  pkg_surcharge,
                'cost':                 total_freight,
                'total_with_packaging': total_with_pkg,
                'transit_days':         transit_days,
                'transit_label':        f"{r['transit_days_min']}–{r['transit_days_max']} days",
                'cost_detail':          cost_detail,
                'badges':               [],
                'is_recommended':       False,
                # International-specific fields
                'mode':                 mode,
                'route_name':           r['route_name'],
                'hub1_city':            r['hub1_city'],
                'hub1_code':            r['hub1_code'],
                'hub2_city':            r['hub2_city'],
                'hub2_code':            r['hub2_code'],
                'dest_port_city':       r['dest_port_city'],
                'dest_port_code':       r['dest_port_code'],
                'co2_per_kg':           r['co2_per_kg'],
                'reliability_score':    r['reliability_score'],
                'notes':                r['notes'],
            })

        # ── Sort and badge ───────────────────────────────────────────────────
        recommendations.sort(key=lambda x: (x['cost'], x['transit_days']))

        if recommendations:
            recommendations[0]['is_recommended'] = True
            recommendations[0]['badges'].append('Best Rate')

            fastest = min(recommendations, key=lambda x: x['transit_days'])
            if fastest['carrier'] != recommendations[0]['carrier']:
                fastest['badges'].append('Fastest')

            # Eco badge: cheapest ocean route
            ocean_opts = [r for r in recommendations if 'ocean' in r['mode']]
            if ocean_opts:
                eco = min(ocean_opts, key=lambda x: x['co2_per_kg'])
                eco['badges'].append('Eco Choice')

        return {
            'recommendations': recommendations,
            'shipment_details': {
                'actual_weight_lb':   weight_lb,
                'eff_weight_lb':      eff_weight,
                'actual_kg':          air_weights['actual_kg'],
                'chargeable_kg':      air_weights['chargeable_kg'],
                'volume_kg':          air_weights['volume_kg'],
                'dim_applies_air':    air_weights['dim_applies'],
                'volume_cbm':         round(volume_cbm, 5),
                'container_recommendation': container_type,
                'zone':               99,
                'is_international':   True,
                'origin_region':      origin_region,
                'dest_country':       dest_country.upper(),
                'eligible_modes':     eligible_modes,
                'ocean_suppressed':   is_fragile,
            },
        }

    finally:
        if close:
            conn.close()
