"""
generate_data.py — Generates ~30,000 synthetic BW shipments into SQLite.

Each division has a realistic "bias" that results in suboptimal carrier choices,
creating a measurable savings_opportunity on the analytics dashboard.

Run:
    python generate_data.py          # generates 30 000 shipments
    python generate_data.py --small  # generates 5 000 (quick test)
"""

import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

# Allow running directly from the backend/ folder
sys.path.insert(0, str(Path(__file__).parent))

from constants import (
    DIVISIONS,
    US_DEST_STATES_WEIGHTED,
    INTL_DEST_COUNTRIES_WEIGHTED,
    LTL_MIN_WEIGHT_LB,
)
from database import get_connection, init_db, DB_PATH
from recommender import (
    get_zone,
    calc_dim_weight,
    get_freight_class,
    get_distance_band,
    calculate_parcel_cost,
    calculate_ltl_cost,
)

random.seed(42)

# ──────────────────────────────────────────────────────────────────────────────
# Shipment attribute samplers
# ──────────────────────────────────────────────────────────────────────────────

def sample_weight() -> float:
    """Bimodal weight distribution: 65% light parts, 25% medium, 10% LTL."""
    r = random.random()
    if r < 0.65:
        return round(max(0.5, random.lognormvariate(math.log(8), 0.80)), 1)
    elif r < 0.90:
        return round(max(25.0, random.lognormvariate(math.log(55), 0.60)), 1)
    else:
        return round(random.uniform(150, 480), 1)


def sample_dims(weight_lb: float) -> tuple:
    """Returns (L, W, H) in inches sized realistically for the weight."""
    if weight_lb < 5:
        l = random.uniform(6, 16);  w = random.uniform(4, 12);  h = random.uniform(2, 8)
    elif weight_lb < 25:
        l = random.uniform(12, 22); w = random.uniform(9, 18);  h = random.uniform(5, 14)
    elif weight_lb < 75:
        l = random.uniform(18, 30); w = random.uniform(14, 24); h = random.uniform(8, 20)
    elif weight_lb < 150:
        l = random.uniform(24, 40); w = random.uniform(18, 32); h = random.uniform(12, 24)
    else:
        l = random.uniform(36, 72); w = random.uniform(24, 48); h = random.uniform(18, 36)

    # ~35% chance of void-fill waste: item packed in one size larger box
    if random.random() < 0.35:
        l *= random.uniform(1.15, 1.30)
        w *= random.uniform(1.10, 1.25)

    return round(l, 1), round(w, 1), round(h, 1)


def sample_date() -> date:
    """Uniform over 3 years, Monday–Saturday, Q4 slightly heavier."""
    start = date(2023, 1, 1)
    end   = date(2025, 12, 31)
    d = start + timedelta(days=random.randint(0, (end - start).days))
    if d.weekday() == 6:          # no Sundays
        d += timedelta(days=1)
    return d


def sample_deadline(div_bias: str, is_intl: bool, weight_lb: float) -> int:
    if is_intl:
        return random.choices([3, 5, 8], weights=[40, 35, 25])[0]
    if weight_lb >= LTL_MIN_WEIGHT_LB:
        return random.choices([3, 4, 5], weights=[20, 40, 40])[0]
    if div_bias == "expedite_heavy":
        # This division sets tight deadlines that force expensive services
        return random.choices([1, 2, 3, 5], weights=[25, 30, 25, 20])[0]
    return random.choices([1, 2, 3, 5], weights=[15, 20, 25, 40])[0]


# ──────────────────────────────────────────────────────────────────────────────
# In-memory rate engine  (avoids per-shipment DB round trips)
# ──────────────────────────────────────────────────────────────────────────────

def preload(conn) -> dict:
    carriers = {
        row["id"]: {"service_code": row["service_code"], "carrier_type": row["carrier_type"]}
        for row in conn.execute("SELECT id,service_code,carrier_type FROM carriers")
    }
    # reverse lookup
    sc_to_id = {v["service_code"]: k for k, v in carriers.items()}

    parcel_rates = {}
    for row in conn.execute(
        "SELECT carrier_id,zone,weight_min_lb,weight_max_lb,base_rate,per_lb_rate,transit_days "
        "FROM carrier_rates"
    ):
        key = (row["carrier_id"], row["zone"], row["weight_min_lb"], row["weight_max_lb"])
        parcel_rates[key] = {
            "base_rate":   row["base_rate"],
            "per_lb_rate": row["per_lb_rate"],
            "transit_days":row["transit_days"],
            "weight_min_lb": row["weight_min_lb"],
        }

    ltl_rates = {
        (row["carrier_id"], row["freight_class"], row["distance_band"]): row["rate_per_cwt"]
        for row in conn.execute("SELECT carrier_id,freight_class,distance_band,rate_per_cwt FROM ltl_rates")
    }

    boxes = [dict(b) for b in conn.execute(
        "SELECT id,name,length_in,width_in,height_in,max_weight_lb "
        "FROM boxes ORDER BY length_in*width_in*height_in ASC"
    )]

    return {
        "carriers":     carriers,
        "sc_to_id":     sc_to_id,
        "parcel_rates": parcel_rates,
        "ltl_rates":    ltl_rates,
        "boxes":        boxes,
    }


def all_options(origin_state, dest_state, dest_country,
                weight_lb, l, w, h, deadline_days, data: dict):
    """Returns list of (service_code, cost, transit_days) for all eligible carriers."""
    is_intl = dest_country != "US"
    zone    = get_zone(origin_state, dest_state, dest_country)
    dim_w   = calc_dim_weight(l, w, h, is_intl)
    bill_w  = max(weight_lb, float(dim_w))
    is_ltl  = bill_w >= LTL_MIN_WEIGHT_LB and not is_intl

    opts = []

    for (cid, czone, wmin, wmax), rd in data["parcel_rates"].items():
        if czone != zone:                                   continue
        if not (wmin <= bill_w and wmax > bill_w):          continue
        cinfo = data["carriers"].get(cid)
        if not cinfo:                                       continue
        ctype = cinfo["carrier_type"]
        if ctype == "international" and not is_intl:        continue
        if ctype == "parcel"        and is_intl:            continue
        if ctype == "ltl":                                  continue
        if ctype == "parcel"        and is_ltl:             continue
        cost   = calculate_parcel_cost(rd["base_rate"], rd["per_lb_rate"],
                                        wmin, bill_w, is_intl)
        transit = rd["transit_days"]
        if transit > deadline_days:                         continue
        opts.append((cinfo["service_code"], cost, transit))

    if is_ltl:
        fc   = get_freight_class(weight_lb, l, w, h)
        band = get_distance_band(zone)
        ltl_transit = {2: 2, 3: 2, 4: 3, 5: 4, 6: 5}
        transit = ltl_transit.get(zone, 3)
        if transit <= deadline_days:
            for (cid, _fc, _band), rwt in data["ltl_rates"].items():
                if _fc != fc or _band != band:              continue
                cinfo = data["carriers"].get(cid)
                if not cinfo or cinfo["carrier_type"] != "ltl": continue
                cost = calculate_ltl_cost(rwt, bill_w, band)
                opts.append((cinfo["service_code"], cost, transit))

    return opts


def find_box_id(weight_lb, l, w, h, boxes) -> int:
    for box in boxes:
        if (box["length_in"] >= l and box["width_in"] >= w
                and box["height_in"] >= h and box["max_weight_lb"] >= weight_lb):
            return box["id"]
    return boxes[-1]["id"]


# ──────────────────────────────────────────────────────────────────────────────
# Division bias logic
# ──────────────────────────────────────────────────────────────────────────────

SL_MAP = {
    "UPS_GROUND":      "ground",
    "FEDEX_GROUND":    "ground",
    "UPS_2DAY":        "2day",
    "FEDEX_2DAY":      "2day",
    "UPS_OVERNIGHT":   "overnight",
    "FEDEX_OVERNIGHT": "overnight",
    "DHL_EXPRESS":     "intl_express",
    "DHL_ECONOMY":     "intl_economy",
    "ODFL_LTL":        "ltl",
    "XPO_LTL":         "ltl",
}


def pick_carrier(bias: str, options: list, bill_w: float) -> tuple:
    """
    Applies division bias to select a (potentially suboptimal) carrier.
    Returns (service_code, cost, transit_days).
    """
    if not options:
        return None
    optimal = min(options, key=lambda x: x[1])

    if bias == "ups_heavy":
        if random.random() < 0.42:
            return optimal
        ups = [o for o in options if o[0].startswith("UPS")]
        if ups:
            return min(ups, key=lambda x: x[1])
        return optimal

    elif bias == "fedex_loyal":
        if random.random() < 0.38:
            return optimal
        fedex = [o for o in options if o[0].startswith("FEDEX")]
        if fedex:
            return min(fedex, key=lambda x: x[1])
        return optimal

    elif bias == "expedite_heavy":
        # 22% of shipments are needlessly upgraded to Overnight/2Day
        if random.random() < 0.22:
            express = [o for o in options
                       if "OVERNIGHT" in o[0] or "2DAY" in o[0]]
            if express:
                if random.random() < 0.55:
                    overnight = [o for o in express if "OVERNIGHT" in o[0]]
                    if overnight:
                        return overnight[0]
                return express[0]
        return optimal

    elif bias == "overnight_tendency":
        # BW Forsyth: 15% of shipments use Overnight when not needed
        if random.random() < 0.15:
            overnight = [o for o in options if "OVERNIGHT" in o[0]]
            if overnight:
                return overnight[0]
        return optimal

    else:  # optimal
        if random.random() < 0.92:
            return optimal
        return random.choice(options)


# ──────────────────────────────────────────────────────────────────────────────
# Main generation function
# ──────────────────────────────────────────────────────────────────────────────

DIVISION_TARGETS = {
    "BW Packaging":    8500,
    "BW Converting":   6500,
    "BW Papersystems": 5500,
    "BW Design Group": 5000,
    "BW Forsyth":      4500,
}


def generate(total: int = 30000, verbose: bool = True) -> int:
    init_db()
    conn = get_connection()
    conn.execute("DELETE FROM shipments")
    conn.commit()

    data = preload(conn)
    rows = []
    inserted = 0

    for div in DIVISIONS:
        target = min(DIVISION_TARGETS[div["name"]], total // len(DIVISIONS) + 2000)
        div_rows = []

        for _ in range(target):
            weight_lb = sample_weight()
            l, w, h   = sample_dims(weight_lb)

            # Destination
            is_intl = random.random() < div["intl_rate"]
            if is_intl:
                dest_country = random.choice(INTL_DEST_COUNTRIES_WEIGHTED)
                dest_state   = None
            else:
                dest_country = "US"
                dest_state   = random.choice(US_DEST_STATES_WEIGHTED)
                # avoid shipping to same state as origin
                while dest_state == div["state"] and random.random() < 0.80:
                    dest_state = random.choice(US_DEST_STATES_WEIGHTED)

            deadline = sample_deadline(div["bias"], is_intl, weight_lb)
            ship_date = sample_date()

            opts = all_options(
                div["state"], dest_state, dest_country,
                weight_lb, l, w, h, deadline, data,
            )
            if not opts:
                continue

            optimal_sc, optimal_raw, _ = min(opts, key=lambda x: x[1])

            is_intl_fl = dest_country != "US"
            bill_w = max(weight_lb, float(calc_dim_weight(l, w, h, is_intl_fl)))

            chosen = pick_carrier(div["bias"], opts, bill_w)
            if not chosen:
                continue
            chosen_sc, chosen_raw, transit_days = chosen

            # Yearly inflation (3 % per year from 2023)
            inflation = 1.0 + 0.03 * (ship_date.year - 2023)
            # ±5 % random noise (accessorials, adjustments)
            noise = random.uniform(0.95, 1.05)

            actual_cost  = round(chosen_raw  * inflation * noise, 2)
            optimal_cost = round(optimal_raw * inflation * noise, 2)
            savings      = round(max(0.0, actual_cost - optimal_cost), 2)
            was_optimal  = 1 if chosen_sc == optimal_sc else 0

            zone      = get_zone(div["state"], dest_state, dest_country)
            dim_weight_val = calc_dim_weight(l, w, h, is_intl_fl)

            fc = None
            if bill_w >= LTL_MIN_WEIGHT_LB and not is_intl_fl:
                fc = get_freight_class(weight_lb, l, w, h)

            box_id   = find_box_id(weight_lb, l, w, h, data["boxes"])
            svc_level = SL_MAP.get(chosen_sc, "ground")

            div_rows.append((
                ship_date.isoformat(),
                div["name"],
                div["state"],
                dest_state,
                dest_country,
                weight_lb, l, w, h,
                float(dim_weight_val),
                bill_w,
                chosen_sc,   # carrier (service_code)
                chosen_sc,   # carrier_name (same for now; UI resolves via /carriers)
                svc_level,
                zone,
                fc,
                actual_cost,
                optimal_sc,
                optimal_cost,
                savings,
                was_optimal,
                deadline,
                box_id,
            ))

        rows.extend(div_rows)
        inserted += len(div_rows)
        if verbose:
            savings_total = sum(r[19] for r in div_rows)
            spend_total   = sum(r[16] for r in div_rows)
            savings_pct   = savings_total / spend_total * 100 if spend_total else 0
            print(f"  {div['name']:22s} {len(div_rows):6,} shipments  "
                  f"savings_opportunity ${savings_total:,.0f} ({savings_pct:.1f}%)")

    conn.executemany("""
        INSERT INTO shipments (
            shipment_date, division, origin_state, dest_state, dest_country,
            weight_lb, length_in, width_in, height_in,
            dim_weight_lb, billable_weight_lb,
            carrier, carrier_name, service_level, zone, freight_class,
            actual_cost, optimal_carrier, optimal_cost,
            savings_opportunity, was_optimal, deadline_days, box_id
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, rows)

    conn.commit()
    conn.close()

    if verbose:
        total_spend    = sum(r[16] for r in rows)
        total_savings  = sum(r[19] for r in rows)
        print(f"\n{'─'*60}")
        print(f"  Total shipments  : {inserted:,}")
        print(f"  Total spend      : ${total_spend:,.2f}")
        print(f"  Savings opp.     : ${total_savings:,.2f}  ({total_savings/total_spend*100:.1f}%)")
        print(f"  DB               : {DB_PATH}")

    return inserted


if __name__ == "__main__":
    small = "--small" in sys.argv
    n = 5000 if small else 30000
    print(f"Generating {n:,} synthetic shipments…\n")
    generate(n)
    print("\nDone. Run:  uvicorn main:app --reload")
