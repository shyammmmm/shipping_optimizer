"""
main.py — FastAPI application for the BW Shipping Optimizer POC.

Endpoints:
  POST /api/recommend              — core recommendation engine
  GET  /api/carriers               — list all carriers
  GET  /api/boxes                  — list all box sizes
  GET  /api/analytics/summary      — KPI summary
  GET  /api/analytics/spend-by-carrier
  GET  /api/analytics/monthly-spend
  GET  /api/analytics/by-division
  GET  /api/shipments              — paginated history

Static:
  GET  /  → serves frontend/index.html (and other static assets)

Run:
    cd backend
    uvicorn main:app --reload --port 8000
"""

import sys
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).parent))

from database import get_connection, init_db, DB_PATH
from recommender import get_recommendations
from international_routes import get_international_routes
from constants import PRODUCT_CATEGORIES, COUNTRY_NAMES

# ──────────────────────────────────────────────────────────────────────────────
# App setup
# ──────────────────────────────────────────────────────────────────────────────

app = FastAPI(title="BW Shipping Optimizer", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).parent.parent / "frontend"


# ──────────────────────────────────────────────────────────────────────────────
# DB dependency
# ──────────────────────────────────────────────────────────────────────────────

def get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────────────────────
# Request / Response models
# ──────────────────────────────────────────────────────────────────────────────

class ShipmentRequest(BaseModel):
    origin_state:     str   = Field(..., example="WI")
    dest_state:       Optional[str] = Field(None, example="CA")
    dest_country:     str   = Field("US", example="US")
    weight_lb:        float = Field(..., gt=0, example=15.5)
    length_in:        float = Field(..., gt=0, example=18.0)
    width_in:         float = Field(..., gt=0, example=12.0)
    height_in:        float = Field(..., gt=0, example=8.0)
    deadline_days:    int   = Field(..., ge=1, le=90, example=3)
    product_category: Optional[str] = Field(None, example="electronics")
    division:         Optional[str] = None


# ──────────────────────────────────────────────────────────────────────────────
# Health
# ──────────────────────────────────────────────────────────────────────────────

@app.get("/api/health")
def health():
    return {"status": "ok", "db": str(DB_PATH), "version": "1.0.0"}


@app.get("/api/meta")
def meta():
    """Static reference data the frontend needs on startup."""
    from constants import DIVISIONS
    return {
        "country_names": COUNTRY_NAMES,
        "divisions": [{"name": d["name"], "state": d["state"]} for d in DIVISIONS],
        "usd_to_inr": 83.5,
    }


# ──────────────────────────────────────────────────────────────────────────────
# Reference data
# ──────────────────────────────────────────────────────────────────────────────

@app.get("/api/carriers")
def list_carriers(db=Depends(get_db)):
    rows = db.execute(
        "SELECT id,name,service_code,service_name,carrier_type FROM carriers WHERE is_active=1"
    ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/product-categories")
def list_product_categories():
    return [
        {"key": k, "label": v["label"], "handling_tier": v["handling_tier"], "icon": v["icon"]}
        for k, v in PRODUCT_CATEGORIES.items()
    ]


@app.get("/api/boxes")
def list_boxes(db=Depends(get_db)):
    rows = db.execute(
        "SELECT id,name,length_in,width_in,height_in,max_weight_lb,unit_cost "
        "FROM boxes ORDER BY length_in*width_in*height_in ASC"
    ).fetchall()
    return [dict(r) for r in rows]


# ──────────────────────────────────────────────────────────────────────────────
# Core recommendation endpoint
# ──────────────────────────────────────────────────────────────────────────────

@app.post("/api/recommend")
def recommend(req: ShipmentRequest, db=Depends(get_db)):
    if req.dest_country.upper() == "US" and not req.dest_state:
        raise HTTPException(400, "dest_state is required for domestic shipments")

    is_international = req.dest_country.upper() != "US"

    if is_international:
        from recommender import apply_packaging
        pkg = apply_packaging(req.weight_lb, req.length_in, req.width_in,
                               req.height_in, req.product_category)
        result = get_international_routes(
            origin_state=req.origin_state,
            dest_country=req.dest_country,
            weight_lb=req.weight_lb,
            length_in=req.length_in,
            width_in=req.width_in,
            height_in=req.height_in,
            deadline_days=req.deadline_days,
            product_category=req.product_category,
            packaging_info=pkg,
            conn=db,
        )
        # Attach packaging info (same shape as domestic)
        result["packaging"] = {
            "category":              pkg["category_label"],
            "handling_tier":         pkg["handling_tier"],
            "padding_per_side_in":   pkg["padding_per_side_in"],
            "extra_weight_lb":       pkg["extra_weight_lb"],
            "material_cost_usd":     pkg["material_cost_usd"],
            "carrier_surcharge_usd": pkg["carrier_surcharge_usd"],
            "total_packaging_cost":  pkg["total_packaging_cost"],
            "ltl_suppressed":        pkg["ltl_not_recommended"],
        }
        # Add total_with_packaging to each recommendation
        for r in result["recommendations"]:
            r["total_with_packaging"] = round(r["cost"] + pkg["material_cost_usd"], 2)
    else:
        result = get_recommendations(
            origin_state=req.origin_state,
            dest_state=req.dest_state,
            dest_country=req.dest_country,
            weight_lb=req.weight_lb,
            length_in=req.length_in,
            width_in=req.width_in,
            height_in=req.height_in,
            deadline_days=req.deadline_days,
            product_category=req.product_category,
            conn=db,
        )

    if not result["recommendations"]:
        raise HTTPException(422, "No carrier options found for the given parameters")

    # Attach historical lane context (typical spend on same zone)
    zone = result["shipment_details"]["zone"]
    row = db.execute(
        "SELECT ROUND(AVG(actual_cost),2) as avg, ROUND(MIN(actual_cost),2) as mn "
        "FROM shipments WHERE zone=?", (zone,)
    ).fetchone()
    if row and row["avg"]:
        cheapest = result["recommendations"][0]["cost"]
        result["lane_context"] = {
            "zone":              zone,
            "historical_avg":    row["avg"],
            "historical_min":    row["mn"],
            "vs_historical_avg": round(cheapest - row["avg"], 2),
        }

    return result


# ──────────────────────────────────────────────────────────────────────────────
# Analytics endpoints
# ──────────────────────────────────────────────────────────────────────────────

@app.get("/api/analytics/summary")
def analytics_summary(db=Depends(get_db)):
    row = db.execute("""
        SELECT
            COUNT(*)                                            AS total_shipments,
            ROUND(SUM(actual_cost), 2)                         AS total_spend,
            ROUND(SUM(savings_opportunity), 2)                 AS total_savings_opp,
            ROUND(SUM(savings_opportunity)/SUM(actual_cost)*100, 1) AS savings_pct,
            ROUND(SUM(was_optimal)*100.0/COUNT(*), 1)          AS pct_optimal,
            ROUND(AVG(actual_cost), 2)                         AS avg_cost,
            MIN(shipment_date)                                  AS date_start,
            MAX(shipment_date)                                  AS date_end
        FROM shipments
    """).fetchone()

    dim_row = db.execute("""
        SELECT ROUND(AVG((billable_weight_lb - weight_lb)/weight_lb*100), 1)
        FROM shipments WHERE billable_weight_lb > weight_lb
    """).fetchone()

    return {
        "total_shipments":        row["total_shipments"],
        "total_spend":            row["total_spend"],
        "total_savings_opp":      row["total_savings_opp"],
        "savings_pct":            row["savings_pct"],
        "pct_optimal_choices":    row["pct_optimal"],
        "avg_cost_per_shipment":  row["avg_cost"],
        "avg_dim_uplift_pct":     dim_row[0] or 0.0,
        "date_range": {
            "start": row["date_start"],
            "end":   row["date_end"],
        },
    }


@app.get("/api/analytics/spend-by-carrier")
def spend_by_carrier(db=Depends(get_db)):
    rows = db.execute("""
        SELECT
            s.carrier                                           AS service_code,
            COALESCE(c.service_name, s.carrier)                AS carrier_name,
            COUNT(*)                                           AS shipment_count,
            ROUND(SUM(s.actual_cost), 2)                       AS total_spend,
            ROUND(AVG(s.actual_cost), 2)                       AS avg_cost,
            ROUND(SUM(s.savings_opportunity), 2)               AS savings_opp,
            ROUND(SUM(s.was_optimal)*100.0/COUNT(*), 1)        AS pct_optimal
        FROM shipments s
        LEFT JOIN carriers c ON c.service_code = s.carrier
        GROUP BY s.carrier
        ORDER BY total_spend DESC
    """).fetchall()
    total_spend = sum(r["total_spend"] for r in rows)
    return [
        {**dict(r), "pct_of_total": round(r["total_spend"] / total_spend * 100, 1)}
        for r in rows
    ]


@app.get("/api/analytics/monthly-spend")
def monthly_spend(
    division: Optional[str] = Query(None),
    db=Depends(get_db),
):
    where = "WHERE division=?" if division else ""
    params = (division,) if division else ()
    rows = db.execute(f"""
        SELECT
            SUBSTR(shipment_date, 1, 7)        AS month,
            COUNT(*)                            AS shipment_count,
            ROUND(SUM(actual_cost), 2)          AS total_spend,
            ROUND(AVG(actual_cost), 2)          AS avg_cost,
            ROUND(SUM(savings_opportunity), 2)  AS savings_opp
        FROM shipments {where}
        GROUP BY month
        ORDER BY month
    """, params).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/analytics/by-division")
def by_division(db=Depends(get_db)):
    rows = db.execute("""
        SELECT
            division,
            COUNT(*)                                            AS shipment_count,
            ROUND(SUM(actual_cost), 2)                         AS total_spend,
            ROUND(AVG(actual_cost), 2)                         AS avg_cost,
            ROUND(SUM(savings_opportunity), 2)                 AS savings_opp,
            ROUND(SUM(savings_opportunity)/SUM(actual_cost)*100,1) AS savings_pct,
            ROUND(SUM(was_optimal)*100.0/COUNT(*), 1)          AS pct_optimal
        FROM shipments
        GROUP BY division
        ORDER BY total_spend DESC
    """).fetchall()

    result = []
    for r in rows:
        d = dict(r)
        top = db.execute(
            "SELECT s.carrier, COALESCE(c.service_name, s.carrier) AS carrier_name, COUNT(*) AS n "
            "FROM shipments s LEFT JOIN carriers c ON c.service_code = s.carrier "
            "WHERE s.division=? GROUP BY s.carrier ORDER BY n DESC LIMIT 1",
            (r["division"],),
        ).fetchone()
        d["top_carrier"] = top["carrier_name"] if top else ""
        result.append(d)
    return result


# ──────────────────────────────────────────────────────────────────────────────
# Shipment history
# ──────────────────────────────────────────────────────────────────────────────

@app.get("/api/shipments")
def list_shipments(
    page:          int = Query(1, ge=1),
    page_size:     int = Query(50, ge=1, le=200),
    division:      Optional[str] = None,
    carrier:       Optional[str] = None,
    date_from:     Optional[str] = None,
    date_to:       Optional[str] = None,
    suboptimal_only: bool = False,
    db=Depends(get_db),
):
    conditions = []
    params     = []

    if division:
        conditions.append("division=?");       params.append(division)
    if carrier:
        conditions.append("carrier=?");        params.append(carrier)
    if date_from:
        conditions.append("shipment_date>=?"); params.append(date_from)
    if date_to:
        conditions.append("shipment_date<=?"); params.append(date_to)
    if suboptimal_only:
        conditions.append("was_optimal=0")

    where  = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    offset = (page - 1) * page_size

    rows = db.execute(f"""
        SELECT
            s.id, s.shipment_date, s.division, s.origin_state,
            COALESCE(s.dest_state, s.dest_country)  AS destination,
            s.dest_country,
            s.weight_lb, s.billable_weight_lb, s.dim_weight_lb,
            s.carrier,
            COALESCE(c.service_name, s.carrier)     AS carrier_name,
            s.service_level,
            s.zone, s.actual_cost, s.optimal_carrier, s.optimal_cost,
            s.savings_opportunity, s.was_optimal, s.deadline_days,
            COALESCE(oc.service_name, s.optimal_carrier) AS optimal_carrier_name
        FROM shipments s
        LEFT JOIN carriers c  ON c.service_code = s.carrier
        LEFT JOIN carriers oc ON oc.service_code = s.optimal_carrier
        {where}
        ORDER BY s.shipment_date DESC
        LIMIT ? OFFSET ?
    """, (*params, page_size, offset)).fetchall()

    total = db.execute(
        f"SELECT COUNT(*) FROM shipments {where}", params
    ).fetchone()[0]

    return {
        "total":     total,
        "page":      page,
        "page_size": page_size,
        "data":      [dict(r) for r in rows],
    }


# ──────────────────────────────────────────────────────────────────────────────
# Serve frontend (must be LAST — after all /api routes)
# ──────────────────────────────────────────────────────────────────────────────

if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="static")


# ──────────────────────────────────────────────────────────────────────────────
# Dev runner
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    if not DB_PATH.exists():
        print("DB not found — initialising …")
        init_db()

    print(f"Starting server → http://localhost:8000")
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
