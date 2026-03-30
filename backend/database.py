"""
database.py — SQLite schema creation and static data seeding.
All carrier rates, boxes, and LTL pricing live here.
"""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "shipping.db"


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    """Create all tables and seed static reference data if the DB is new."""
    conn = get_connection()
    c = conn.cursor()

    c.executescript("""
    CREATE TABLE IF NOT EXISTS carriers (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        name         TEXT NOT NULL,
        service_code TEXT NOT NULL UNIQUE,
        service_name TEXT NOT NULL,
        carrier_type TEXT NOT NULL,   -- parcel | ltl | international
        is_active    INTEGER NOT NULL DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS carrier_rates (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        carrier_id    INTEGER NOT NULL REFERENCES carriers(id),
        zone          INTEGER NOT NULL,
        weight_min_lb REAL    NOT NULL,
        weight_max_lb REAL    NOT NULL,
        base_rate     REAL    NOT NULL,
        per_lb_rate   REAL    NOT NULL,
        transit_days  INTEGER NOT NULL
    );

    CREATE TABLE IF NOT EXISTS ltl_rates (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        carrier_id     INTEGER NOT NULL REFERENCES carriers(id),
        freight_class  INTEGER NOT NULL,
        distance_band  TEXT    NOT NULL,   -- short | medium | long
        rate_per_cwt   REAL    NOT NULL
    );

    CREATE TABLE IF NOT EXISTS boxes (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        name           TEXT NOT NULL,
        length_in      REAL NOT NULL,
        width_in       REAL NOT NULL,
        height_in      REAL NOT NULL,
        max_weight_lb  REAL NOT NULL,
        unit_cost      REAL NOT NULL
    );

    CREATE TABLE IF NOT EXISTS shipments (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        shipment_date       TEXT NOT NULL,
        division            TEXT NOT NULL,
        origin_state        TEXT NOT NULL,
        dest_state          TEXT,
        dest_country        TEXT NOT NULL DEFAULT 'US',
        weight_lb           REAL NOT NULL,
        length_in           REAL NOT NULL,
        width_in            REAL NOT NULL,
        height_in           REAL NOT NULL,
        dim_weight_lb       REAL NOT NULL,
        billable_weight_lb  REAL NOT NULL,
        carrier             TEXT NOT NULL,
        carrier_name        TEXT NOT NULL,
        service_level       TEXT NOT NULL,
        zone                INTEGER NOT NULL,
        freight_class       INTEGER,
        actual_cost         REAL NOT NULL,
        optimal_carrier     TEXT NOT NULL,
        optimal_cost        REAL NOT NULL,
        savings_opportunity REAL NOT NULL,
        was_optimal         INTEGER NOT NULL,
        deadline_days       INTEGER NOT NULL,
        box_id              INTEGER REFERENCES boxes(id)
    );

    CREATE INDEX IF NOT EXISTS idx_ship_division ON shipments(division);
    CREATE INDEX IF NOT EXISTS idx_ship_date     ON shipments(shipment_date);
    CREATE INDEX IF NOT EXISTS idx_ship_carrier  ON shipments(carrier);
    CREATE INDEX IF NOT EXISTS idx_ship_zone     ON shipments(zone);

    CREATE TABLE IF NOT EXISTS transit_routes (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        route_name        TEXT    NOT NULL,
        mode              TEXT    NOT NULL,   -- air | ocean_lcl | ocean_fcl
        origin_region     TEXT    NOT NULL,   -- US_EAST | US_CENTRAL | US_WEST | ANY
        dest_country      TEXT    NOT NULL,
        hub1_city         TEXT,
        hub1_code         TEXT,
        hub2_city         TEXT,
        hub2_code         TEXT,
        dest_port_city    TEXT    NOT NULL,
        dest_port_code    TEXT    NOT NULL,
        transit_days_min  INTEGER NOT NULL,
        transit_days_max  INTEGER NOT NULL,
        carrier           TEXT    NOT NULL,
        rate_per_kg       REAL,
        rate_per_cbm      REAL,
        fcl_20ft_rate     REAL,
        fcl_40ft_rate     REAL,
        min_charge        REAL    NOT NULL DEFAULT 0,
        handling_fee      REAL    NOT NULL DEFAULT 0,
        fuel_surcharge_pct REAL   NOT NULL DEFAULT 0.21,
        co2_per_kg        REAL    NOT NULL,
        reliability_score REAL    NOT NULL,
        notes             TEXT,
        is_active         INTEGER NOT NULL DEFAULT 1
    );
    CREATE INDEX IF NOT EXISTS idx_tr_dest ON transit_routes(dest_country);
    CREATE INDEX IF NOT EXISTS idx_tr_mode ON transit_routes(mode);
    """)

    if c.execute("SELECT COUNT(*) FROM carriers").fetchone()[0] == 0:
        _seed_carriers(conn)
        _seed_boxes(conn)
        _seed_transit_routes(conn)

    conn.commit()
    conn.close()
    print(f"[DB] Ready: {DB_PATH}")


# ──────────────────────────────────────────────────────────────────────────────
# Seeding helpers
# ──────────────────────────────────────────────────────────────────────────────

def _seed_carriers(conn):
    c = conn.cursor()

    carrier_defs = [
        ("UPS",          "UPS_GROUND",      "UPS Ground",                "parcel"),
        ("UPS",          "UPS_2DAY",        "UPS 2Day Air",              "parcel"),
        ("UPS",          "UPS_OVERNIGHT",   "UPS Next Day Air",          "parcel"),
        ("FedEx",        "FEDEX_GROUND",    "FedEx Ground",              "parcel"),
        ("FedEx",        "FEDEX_2DAY",      "FedEx 2Day",                "parcel"),
        ("FedEx",        "FEDEX_OVERNIGHT", "FedEx Priority Overnight",  "parcel"),
        ("DHL",          "DHL_EXPRESS",     "DHL Express Worldwide",     "international"),
        ("DHL",          "DHL_ECONOMY",     "DHL Economy Select",        "international"),
        ("Old Dominion", "ODFL_LTL",        "Old Dominion Standard LTL", "ltl"),
        ("XPO",          "XPO_LTL",         "XPO Standard LTL",         "ltl"),
    ]
    c.executemany(
        "INSERT INTO carriers (name, service_code, service_name, carrier_type) VALUES (?,?,?,?)",
        carrier_defs,
    )

    ids = {row["service_code"]: row["id"]
           for row in c.execute("SELECT service_code, id FROM carriers")}

    # ── Weight brackets (shared across parcel carriers) ──────────────────────
    # Brackets are [min, max) — max=9999 is the open-ended last bracket.
    wt_brackets   = [(0, 5), (5, 10), (10, 20), (20, 40), (40, 70), (70, 150), (150, 9999)]
    per_lb_base   = [0.30,   0.55,    0.75,     0.90,     1.10,     1.35,      1.60]

    # UPS Ground base rates per zone × weight bracket
    ups_g = {
        2: [8.50,  10.20, 13.80, 18.50, 27.00, 38.00,  52.00],
        3: [9.75,  11.50, 15.20, 21.00, 31.00, 44.00,  60.00],
        4: [11.00, 13.20, 17.80, 24.50, 36.00, 52.00,  72.00],
        5: [13.50, 16.00, 21.50, 29.00, 43.00, 62.00,  86.00],
        6: [16.00, 19.50, 26.00, 35.00, 52.00, 76.00, 105.00],
    }
    # FedEx Ground — 3-5% below UPS (zone 3+) creating a genuine cheapest-option winner
    fedex_g = {
        2: [8.20,  9.90,  13.40, 18.00, 26.50, 37.50,  51.00],
        3: [9.30,  11.00, 14.60, 20.00, 29.80, 42.50,  58.00],
        4: [10.50, 12.60, 17.00, 23.50, 34.80, 50.00,  69.00],
        5: [12.80, 15.40, 20.50, 27.80, 41.50, 59.50,  82.00],
        6: [15.20, 18.80, 25.00, 33.80, 50.00, 73.00, 101.00],
    }
    fedex_plb = [0.28, 0.52, 0.72, 0.87, 1.07, 1.31, 1.54]

    # Ground transit days by zone
    ground_transit = {2: 1, 3: 2, 4: 3, 5: 4, 6: 5}

    rate_rows = []
    for zone in range(2, 7):
        td = ground_transit[zone]
        for i, (wmin, wmax) in enumerate(wt_brackets):
            ug = ups_g[zone][i]
            fg = fedex_g[zone][i]
            up = per_lb_base[i]
            fp = fedex_plb[i]

            # Ground
            rate_rows += [
                (ids["UPS_GROUND"],  zone, wmin, wmax, ug, up, td),
                (ids["FEDEX_GROUND"], zone, wmin, wmax, fg, fp, td),
            ]
            # 2Day (~1.45x ground base, flat transit=2)
            rate_rows += [
                (ids["UPS_2DAY"],   zone, wmin, wmax, round(ug * 1.45, 2), round(up * 2.30, 2), 2),
                (ids["FEDEX_2DAY"], zone, wmin, wmax, round(fg * 1.47, 2), round(fp * 2.35, 2), 2),
            ]
            # Overnight (~3.1x ground base, flat transit=1)
            rate_rows += [
                (ids["UPS_OVERNIGHT"],   zone, wmin, wmax, round(ug * 3.10, 2), round(up * 4.30, 2), 1),
                (ids["FEDEX_OVERNIGHT"], zone, wmin, wmax, round(fg * 3.20, 2), round(fp * 4.40, 2), 1),
            ]

    # ── DHL International rates (zone 99) ────────────────────────────────────
    dhl_wt = [(0, 5), (5, 10), (10, 25), (25, 70), (70, 9999)]
    dhl_exp_base = [45.0,  72.0,  115.0, 185.0, 280.0]
    dhl_exp_plb  = [3.50,  4.20,   5.80,  7.20,  8.50]
    dhl_eco_base = [32.0,  51.0,   81.0, 130.0, 196.0]
    dhl_eco_plb  = [2.50,  3.00,   4.10,  5.00,  5.90]

    for i, (wmin, wmax) in enumerate(dhl_wt):
        rate_rows += [
            (ids["DHL_EXPRESS"], 99, wmin, wmax, dhl_exp_base[i], dhl_exp_plb[i], 3),
            (ids["DHL_ECONOMY"], 99, wmin, wmax, dhl_eco_base[i], dhl_eco_plb[i], 6),
        ]

    c.executemany(
        "INSERT INTO carrier_rates (carrier_id,zone,weight_min_lb,weight_max_lb,base_rate,per_lb_rate,transit_days) VALUES (?,?,?,?,?,?,?)",
        rate_rows,
    )

    # ── LTL rates (ODFL and XPO) ─────────────────────────────────────────────
    freight_classes = [50, 55, 65, 70, 77, 85, 92, 100, 110, 125, 150, 175, 200, 250]

    # Anchor points for ODFL short-haul CWT rate
    anchors = {50: 14.50, 100: 22.00, 150: 33.00, 200: 48.00, 250: 68.00}

    def interp(fc, anch):
        keys = sorted(anch)
        if fc <= keys[0]:  return anch[keys[0]]
        if fc >= keys[-1]: return anch[keys[-1]]
        for a, b in zip(keys, keys[1:]):
            if a <= fc <= b:
                t = (fc - a) / (b - a)
                return anch[a] + t * (anch[b] - anch[a])
        return anch[keys[-1]]

    ltl_rows = []
    for fc in freight_classes:
        short = round(interp(fc, anchors), 2)
        med   = round(short * 1.28, 2)
        long_ = round(short * 1.60, 2)
        for band, odfl_r in [("short", short), ("medium", med), ("long", long_)]:
            ltl_rows += [
                (ids["ODFL_LTL"], fc, band, odfl_r),
                (ids["XPO_LTL"],  fc, band, round(odfl_r * 0.962, 2)),  # XPO ~4% cheaper
            ]

    c.executemany(
        "INSERT INTO ltl_rates (carrier_id,freight_class,distance_band,rate_per_cwt) VALUES (?,?,?,?)",
        ltl_rows,
    )


def _seed_boxes(conn):
    c = conn.cursor()
    boxes = [
        ("XS",        8,  6,  4,  10,  0.45),
        ("Small",    12,  9,  6,  20,  0.65),
        ("Med-S",    14, 10,  6,  30,  0.80),
        ("Medium",   16, 12,  8,  40,  0.95),
        ("Med-L",    18, 14, 10,  50,  1.15),
        ("Large",    20, 16, 12,  65,  1.45),
        ("Lg-Tall",  20, 16, 16,  65,  1.60),
        ("XL",       24, 18, 14,  80,  1.85),
        ("XXL",      28, 20, 16, 100,  2.20),
        ("XXXL",     32, 24, 18, 120,  2.75),
        ("Heavy",    24, 20, 20, 150,  3.10),
        ("Oversized",36, 28, 24, 200,  4.50),
    ]
    c.executemany(
        "INSERT INTO boxes (name,length_in,width_in,height_in,max_weight_lb,unit_cost) VALUES (?,?,?,?,?,?)",
        boxes,
    )


def _seed_transit_routes(conn):
    c = conn.cursor()
    # Columns: route_name, mode, origin_region, dest_country,
    #          hub1_city, hub1_code, hub2_city, hub2_code,
    #          dest_port_city, dest_port_code,
    #          transit_days_min, transit_days_max,
    #          carrier, rate_per_kg, rate_per_cbm,
    #          fcl_20ft_rate, fcl_40ft_rate,
    #          min_charge, handling_fee, fuel_surcharge_pct,
    #          co2_per_kg, reliability_score, notes
    #
    # Design: origin-region-specific routes so each origin sees different
    # carriers, hubs, transit times, and prices reflecting real routing logic:
    #   US_EAST → Europe: short Atlantic crossing, cheap & fast
    #   US_WEST → Asia:   short Pacific crossing, cheap & fast
    #   US_EAST → Asia:   long routing via Middle East hubs, more expensive
    #   US_WEST → Europe: long Atlantic crossing, more expensive
    # hub2_city/hub2_code = None for single-hub routes (most air).
    routes = [
        # ══════════════════════════════════════════════════════════════════════
        # GERMANY (DE)
        # EAST: short Atlantic — Lufthansa/Delta/FedEx direct to FRA (~2-3d air, ~14d ocean)
        # CENTRAL: ORD to FRA/AMS, slightly longer
        # WEST: long Atlantic via AMS/LHR, premium rates (~3-5d air, ~22d ocean)
        # ══════════════════════════════════════════════════════════════════════
        ("EAST→FRA·Lufthansa",       "air","US_EAST","DE","Frankfurt","FRA",None,None,"Frankfurt","FRA", 2,3,"Lufthansa Cargo",             5.20,None,None,None, 85.0,45.0,0.21,0.62,9.2,"Lufthansa freighter JFK-FRA, best East Coast option"),
        ("EAST→FRA·Delta",           "air","US_EAST","DE","Frankfurt","FRA",None,None,"Frankfurt","FRA", 2,4,"Delta Cargo",                5.35,None,None,None, 85.0,44.0,0.21,0.62,8.9,"Delta belly cargo JFK-FRA"),
        ("EAST→FRA·FedEx",           "air","US_EAST","DE","Frankfurt","FRA",None,None,"Frankfurt","FRA", 1,3,"FedEx International Priority",6.80,None,None,None, 95.0,48.0,0.21,0.62,9.5,"FedEx priority East Coast — fastest door-to-door"),
        ("CENTRAL→FRA·United",       "air","US_CENTRAL","DE","Frankfurt","FRA",None,None,"Frankfurt","FRA", 2,4,"United Cargo",              5.45,None,None,None, 87.0,45.0,0.21,0.62,9.0,"United ORD-FRA belly freight"),
        ("CENTRAL→AMS·KLM",          "air","US_CENTRAL","DE","Amsterdam","AMS",None,None,"Frankfurt","FRA", 3,5,"KLM Cargo",                5.60,None,None,None, 87.0,46.0,0.21,0.63,8.8,"KLM ORD-AMS then truck to Germany"),
        ("CENTRAL→CDG·AirFrance",    "air","US_CENTRAL","DE","Paris","CDG",None,None,"Frankfurt","FRA", 3,5,"Air France Cargo",           5.50,None,None,None, 87.0,47.0,0.21,0.62,8.7,"Air France ORD-CDG, onward truck to DE"),
        ("WEST→AMS·KLM",             "air","US_WEST","DE","Amsterdam","AMS",None,None,"Frankfurt","FRA", 3,5,"KLM Cargo",                5.70,None,None,None, 90.0,48.0,0.21,0.63,8.7,"KLM LAX-AMS, trucked to Germany"),
        ("WEST→LHR·BA",              "air","US_WEST","DE","London","LHR",None,None,"Frankfurt","FRA", 3,6,"British Airways Cargo",      5.90,None,None,None, 90.0,50.0,0.21,0.63,8.6,"BA LAX-LHR then feeder to DE"),
        ("WEST→FRA·FedEx",           "air","US_WEST","DE","Frankfurt","FRA",None,None,"Frankfurt","FRA", 2,4,"FedEx International Priority",7.20,None,None,None, 95.0,50.0,0.21,0.62,9.3,"FedEx premium from West Coast"),
        ("EAST→RTM·MSC LCL",         "ocean_lcl","US_EAST","DE","Rotterdam","RTM",None,None,"Hamburg","HAM",14,20,"MSC",                  None,82.0,None,None,115.0,92.0,0.21,0.015,9.1,"MSC LCL East Coast, short Atlantic crossing"),
        ("CENTRAL→RTM·Evergreen LCL","ocean_lcl","US_CENTRAL","DE","Rotterdam","RTM",None,None,"Hamburg","HAM",18,25,"Evergreen",           None,86.0,None,None,118.0,95.0,0.21,0.015,8.8,"Evergreen LCL via East Coast port"),
        ("WEST→RTM·Hapag LCL",       "ocean_lcl","US_WEST","DE","Rotterdam","RTM",None,None,"Hamburg","HAM",22,30,"Hapag-Lloyd",          None,76.0,None,None,110.0,90.0,0.21,0.015,8.9,"Hapag-Lloyd LCL West Coast, economy rate compensates transit"),
        ("ANY→HAM·MSC FCL",          "ocean_fcl","ANY","DE","Rotterdam","RTM",None,None,"Hamburg","HAM",16,26,"MSC",                     None,None,1950.0,3400.0,0.0,250.0,0.21,0.012,9.1,"MSC FCL Hamburg gateway"),

        # ══════════════════════════════════════════════════════════════════════
        # UK (GB)
        # EAST: most carriers, shortest crossing (~1-2d air, ~12d ocean)
        # CENTRAL: ORD-LHR well served
        # WEST: LAX-LHR via Virgin & BA
        # ══════════════════════════════════════════════════════════════════════
        ("EAST→LHR·BA",              "air","US_EAST","GB","London","LHR",None,None,"London","LHR", 1,2,"British Airways Cargo",     5.10,None,None,None, 78.0,40.0,0.21,0.61,9.5,"BA direct JFK-LHR, best frequency East Coast"),
        ("EAST→LHR·American",        "air","US_EAST","GB","London","LHR",None,None,"London","LHR", 1,3,"American Airlines Cargo",   5.30,None,None,None, 80.0,42.0,0.21,0.61,9.0,"AA belly cargo JFK-LHR"),
        ("EAST→LHR·FedEx",           "air","US_EAST","GB","London","LHR",None,None,"London","LHR", 1,2,"FedEx International Priority",6.20,None,None,None, 88.0,40.0,0.21,0.61,9.4,"FedEx express JFK-LHR, guaranteed priority"),
        ("CENTRAL→LHR·United",       "air","US_CENTRAL","GB","London","LHR",None,None,"London","LHR", 2,3,"United Cargo",            5.40,None,None,None, 82.0,42.0,0.21,0.61,9.0,"United ORD-LHR"),
        ("CENTRAL→LHR·Delta",        "air","US_CENTRAL","GB","London","LHR",None,None,"London","LHR", 2,3,"Delta Cargo",             5.35,None,None,None, 82.0,42.0,0.21,0.61,8.9,"Delta ATL-LHR"),
        ("CENTRAL→LHR·UPS",          "air","US_CENTRAL","GB","London","LHR",None,None,"London","LHR", 2,3,"UPS Worldwide Express",   6.50,None,None,None, 88.0,40.0,0.21,0.61,9.2,"UPS hub-to-door Louisville-LHR"),
        ("WEST→LHR·Virgin",          "air","US_WEST","GB","London","LHR",None,None,"London","LHR", 2,4,"Virgin Atlantic Cargo",     5.50,None,None,None, 82.0,44.0,0.21,0.62,9.0,"Virgin Atlantic LAX-LHR"),
        ("WEST→LHR·BA",              "air","US_WEST","GB","London","LHR",None,None,"London","LHR", 2,4,"British Airways Cargo",     5.80,None,None,None, 85.0,46.0,0.21,0.62,8.8,"BA LAX-LHR daily"),
        ("WEST→LHR·FedEx",           "air","US_WEST","GB","London","LHR",None,None,"London","LHR", 2,3,"FedEx International Priority",6.80,None,None,None, 90.0,44.0,0.21,0.61,9.2,"FedEx premium West Coast to UK"),
        ("EAST→FXT·Maersk LCL",      "ocean_lcl","US_EAST","GB","Felixstowe","FXT",None,None,"Felixstowe","FXT",12,18,"Maersk",     None,75.0,None,None,108.0,85.0,0.21,0.014,9.3,"Maersk LCL direct East Coast to Felixstowe"),
        ("CENTRAL→FXT·CMACGM LCL",   "ocean_lcl","US_CENTRAL","GB","Felixstowe","FXT",None,None,"Felixstowe","FXT",16,22,"CMA CGM", None,78.0,None,None,110.0,87.0,0.21,0.014,8.8,"CMA CGM via East Coast port to Felixstowe"),
        ("WEST→FXT·MSC LCL",         "ocean_lcl","US_WEST","GB","Felixstowe","FXT",None,None,"Felixstowe","FXT",20,28,"MSC",        None,70.0,None,None,105.0,83.0,0.21,0.014,8.7,"MSC LCL West Coast, longer but lower rate"),
        ("ANY→FXT·Maersk FCL",       "ocean_fcl","ANY","GB","Felixstowe","FXT",None,None,"Felixstowe","FXT",14,22,"Maersk",         None,None,1750.0,3050.0,0.0,230.0,0.21,0.011,9.3,"Maersk FCL to Felixstowe"),

        # ══════════════════════════════════════════════════════════════════════
        # INDIA (IN)
        # EAST: via Middle East (Dubai/Doha/Frankfurt) — 3-6d air, 22-30d ocean via Suez
        # CENTRAL: via Middle East or Europe, slightly longer/pricier
        # WEST: via Pacific (Singapore/HKG/Seoul) — 4-7d air, 18-26d ocean (no Suez!)
        # ══════════════════════════════════════════════════════════════════════
        ("EAST→DXB·Emirates",        "air","US_EAST","IN","Dubai","DXB",None,None,"Mumbai","BOM", 3,5,"Emirates SkyCargo",          5.80,None,None,None, 90.0,55.0,0.21,0.72,9.1,"Emirates JFK-DXB-BOM, natural East Coast routing"),
        ("EAST→DOH·Qatar",           "air","US_EAST","IN","Doha","DOH",None,None,"Mumbai","BOM", 3,5,"Qatar Airways Cargo",        5.95,None,None,None, 90.0,58.0,0.21,0.73,8.9,"Qatar JFK-DOH-BOM"),
        ("EAST→FRA·Lufthansa",       "air","US_EAST","IN","Frankfurt","FRA",None,None,"Delhi","DEL", 4,6,"Lufthansa Cargo",          6.10,None,None,None, 90.0,52.0,0.21,0.68,8.9,"Lufthansa JFK-FRA-DEL, best for North India"),
        ("CENTRAL→DXB·Emirates",     "air","US_CENTRAL","IN","Dubai","DXB",None,None,"Mumbai","BOM", 4,6,"Emirates SkyCargo",          6.00,None,None,None, 92.0,56.0,0.21,0.72,8.9,"Emirates ORD-DXB-BOM, slightly longer from Central US"),
        ("CENTRAL→DOH·Qatar",        "air","US_CENTRAL","IN","Doha","DOH",None,None,"Delhi","DEL", 4,6,"Qatar Airways Cargo",        6.10,None,None,None, 92.0,58.0,0.21,0.73,8.8,"Qatar ORD-DOH-DEL"),
        ("CENTRAL→CDG·AirFrance",    "air","US_CENTRAL","IN","Paris","CDG",None,None,"Mumbai","BOM", 4,6,"Air France Cargo",          6.20,None,None,None, 92.0,57.0,0.21,0.68,8.7,"Air France ORD-CDG-BOM via European hub"),
        ("WEST→SIN·SIA",             "air","US_WEST","IN","Singapore","SIN",None,None,"Mumbai","BOM", 4,6,"Singapore Airlines Cargo",  5.90,None,None,None, 90.0,60.0,0.21,0.74,8.8,"SIA LAX-SIN-BOM, natural Pacific routing from West Coast"),
        ("WEST→HKG·Cathay",          "air","US_WEST","IN","Hong Kong","HKG",None,None,"Mumbai","BOM", 4,7,"Cathay Pacific Cargo",      6.00,None,None,None, 90.0,60.0,0.21,0.73,8.7,"Cathay Pacific LAX-HKG-BOM"),
        ("WEST→ICN·KoreanAir",       "air","US_WEST","IN","Seoul","ICN",None,None,"Mumbai","BOM", 4,7,"Korean Air Cargo",           5.85,None,None,None, 90.0,58.0,0.21,0.73,8.8,"Korean Air LAX-ICN-BOM, best value West Coast"),
        ("EAST→CMB·Evergreen LCL",   "ocean_lcl","US_EAST","IN","Colombo","CMB",None,None,"Nhava Sheva","JNPT",22,30,"Evergreen",    None,110.0,None,None,140.0,105.0,0.21,0.018,8.6,"Evergreen via Suez/Colombo — East Coast gateway to India"),
        ("CENTRAL→CMB·MSC LCL",      "ocean_lcl","US_CENTRAL","IN","Colombo","CMB",None,None,"Nhava Sheva","JNPT",24,32,"MSC",       None,115.0,None,None,145.0,108.0,0.21,0.018,8.5,"MSC via Suez/Colombo, Central uses East Coast ports"),
        ("WEST→SIN·CMACGM LCL",      "ocean_lcl","US_WEST","IN","Singapore","SIN",None,None,"Nhava Sheva","JNPT",18,26,"CMA CGM",    None,98.0,None,None,130.0,100.0,0.21,0.017,8.9,"CMA CGM Pacific route via SIN — shorter, no Suez"),
        ("ANY→JNPT·Evergreen FCL",   "ocean_fcl","ANY","IN","Colombo","CMB",None,None,"Nhava Sheva","JNPT",20,32,"Evergreen",       None,None,2400.0,4200.0,0.0,280.0,0.21,0.015,8.8,"Evergreen FCL to Nhava Sheva"),

        # ══════════════════════════════════════════════════════════════════════
        # CHINA (CN)
        # EAST: Long routing via Panama or Suez — expensive (~4-6d air, ~22-30d ocean)
        # CENTRAL: ORD-ICN/NRT — Korean Air & ANA competitive
        # WEST: Short Pacific hop — cheapest & fastest (~3-4d air, ~12-18d ocean)
        # ══════════════════════════════════════════════════════════════════════
        ("EAST→HKG·Cathay",          "air","US_EAST","CN","Hong Kong","HKG",None,None,"Shanghai","PVG", 4,6,"Cathay Pacific Cargo",      6.20,None,None,None, 95.0,60.0,0.21,0.68,8.9,"Cathay JFK-HKG-PVG, best East Coast option"),
        ("EAST→HKG·FedEx",           "air","US_EAST","CN","Hong Kong","HKG",None,None,"Shanghai","PVG", 3,5,"FedEx International Priority",7.50,None,None,None, 98.0,62.0,0.21,0.68,9.2,"FedEx express JFK-HKG-PVG"),
        ("EAST→ICN·KoreanAir",       "air","US_EAST","CN","Seoul","ICN",None,None,"Shanghai","PVG", 4,6,"Korean Air Cargo",           6.00,None,None,None, 95.0,58.0,0.21,0.68,8.7,"Korean Air JFK-ICN-PVG"),
        ("CENTRAL→ICN·KoreanAir",    "air","US_CENTRAL","CN","Seoul","ICN",None,None,"Shanghai","PVG", 3,5,"Korean Air Cargo",           5.70,None,None,None, 95.0,55.0,0.21,0.68,9.0,"Korean Air ORD-ICN-PVG, excellent Central US service"),
        ("CENTRAL→HKG·UPS",          "air","US_CENTRAL","CN","Hong Kong","HKG",None,None,"Guangzhou","CAN", 3,5,"UPS Worldwide Express",   6.80,None,None,None, 95.0,60.0,0.21,0.67,9.0,"UPS ORD-HKG-CAN, South China gateway"),
        ("CENTRAL→NRT·ANA",          "air","US_CENTRAL","CN","Tokyo","NRT",None,None,"Shanghai","PVG", 3,5,"ANA Cargo",                5.80,None,None,None, 95.0,56.0,0.21,0.68,8.8,"ANA ORD-NRT-PVG"),
        ("WEST→HKG·Cathay",          "air","US_WEST","CN","Hong Kong","HKG",None,None,"Shanghai","PVG", 3,4,"Cathay Pacific Cargo",      5.50,None,None,None, 92.0,56.0,0.21,0.67,9.2,"Cathay LAX-HKG-PVG — best rates, shortest routing"),
        ("WEST→ICN·KoreanAir",       "air","US_WEST","CN","Seoul","ICN",None,None,"Shanghai","PVG", 3,5,"Korean Air Cargo",           5.65,None,None,None, 92.0,55.0,0.21,0.68,9.0,"Korean Air LAX-ICN-PVG"),
        ("WEST→HKG·FedEx",           "air","US_WEST","CN","Hong Kong","HKG",None,None,"Shanghai","PVG", 2,4,"FedEx International Priority",6.80,None,None,None, 95.0,58.0,0.21,0.67,9.3,"FedEx express LAX-HKG-PVG, fastest from West Coast"),
        ("EAST→PUS·Evergreen LCL",   "ocean_lcl","US_EAST","CN","Busan","PUS",None,None,"Shanghai","PVG",22,30,"Evergreen",            None,95.0,None,None,125.0,92.0,0.21,0.015,8.6,"Evergreen via Panama Canal — long haul from East Coast"),
        ("CENTRAL→PUS·MSC LCL",      "ocean_lcl","US_CENTRAL","CN","Busan","PUS",None,None,"Shanghai","PVG",22,30,"MSC",              None,95.0,None,None,125.0,92.0,0.21,0.015,8.5,"MSC via Panama Canal, Central uses Gulf/East Coast port"),
        ("WEST→PUS·COSCO LCL",       "ocean_lcl","US_WEST","CN","Busan","PUS",None,None,"Shanghai","PVG",12,18,"COSCO",               None,85.0,None,None,115.0,88.0,0.21,0.014,9.1,"COSCO trans-Pacific LCL — very fast from West Coast"),
        ("ANY→PVG·COSCO FCL",        "ocean_fcl","ANY","CN","Busan","PUS",None,None,"Shanghai","PVG",14,24,"COSCO",                   None,None,1800.0,3200.0,0.0,260.0,0.21,0.012,9.1,"COSCO FCL to Shanghai"),

        # ══════════════════════════════════════════════════════════════════════
        # AUSTRALIA (AU)
        # EAST: must route via West Coast or Pacific (~4-6d air, ~28-36d ocean via Panama)
        # CENTRAL: via LAX connection, slightly better
        # WEST: direct Pacific crossing — huge advantage (~3-5d air, ~16-22d ocean)
        # ══════════════════════════════════════════════════════════════════════
        ("EAST→LAX·United",          "air","US_EAST","AU","Los Angeles","LAX",None,None,"Sydney","SYD", 4,6,"United Cargo",             7.00,None,None,None,105.0,65.0,0.21,0.77,8.6,"United JFK-LAX-SYD — East Coast routes through West"),
        ("EAST→LAX·Qantas",          "air","US_EAST","AU","Los Angeles","LAX",None,None,"Sydney","SYD", 4,6,"Qantas Freight",           7.20,None,None,None,105.0,65.0,0.21,0.76,8.8,"Qantas via LAX — standard East Coast to Australia"),
        ("EAST→DFW·American",        "air","US_EAST","AU","Dallas","DFW",None,None,"Sydney","SYD", 4,7,"American Airlines Cargo",   7.40,None,None,None,105.0,68.0,0.21,0.77,8.4,"American via DFW hub, longest routing"),
        ("CENTRAL→LAX·United",       "air","US_CENTRAL","AU","Los Angeles","LAX",None,None,"Sydney","SYD", 3,5,"United Cargo",            6.80,None,None,None,100.0,63.0,0.21,0.77,8.7,"United ORD-LAX-SYD"),
        ("CENTRAL→LAX·Delta",        "air","US_CENTRAL","AU","Los Angeles","LAX",None,None,"Sydney","SYD", 4,6,"Delta Cargo",             6.90,None,None,None,100.0,64.0,0.21,0.77,8.5,"Delta via LAX connection"),
        ("CENTRAL→LAX·Qantas",       "air","US_CENTRAL","AU","Los Angeles","LAX",None,None,"Melbourne","MEL", 4,6,"Qantas Freight",        7.00,None,None,None,102.0,64.0,0.21,0.76,8.7,"Qantas via LAX to Melbourne"),
        ("WEST→SYD·Qantas",          "air","US_WEST","AU","Sydney","SYD",None,None,"Sydney","SYD", 3,5,"Qantas Freight",           6.50,None,None,None, 98.0,62.0,0.21,0.76,8.9,"Qantas LAX-SYD direct, best West Coast option"),
        ("WEST→AKL·AirNZ",           "air","US_WEST","AU","Auckland","AKL",None,None,"Sydney","SYD", 4,6,"Air New Zealand Cargo",    6.30,None,None,None, 98.0,60.0,0.21,0.76,8.7,"Air NZ via Auckland, alternative Pacific routing"),
        ("WEST→MEL·QantasEco",       "air","US_WEST","AU","Melbourne","MEL",None,None,"Melbourne","MEL", 3,5,"Qantas Freight",          6.10,None,None,None, 98.0,60.0,0.21,0.76,8.6,"Qantas economy LAX-MEL"),
        ("EAST→PTY·Maersk LCL",      "ocean_lcl","US_EAST","AU","Panama City","PTY",None,None,"Sydney","SYD",28,36,"Maersk",            None,118.0,None,None,150.0,112.0,0.21,0.021,8.4,"Maersk LCL via Panama Canal — very long from East Coast"),
        ("CENTRAL→PTY·MSC LCL",      "ocean_lcl","US_CENTRAL","AU","Panama City","PTY",None,None,"Sydney","SYD",26,34,"MSC",            None,112.0,None,None,145.0,108.0,0.21,0.020,8.5,"MSC LCL via Panama Canal"),
        ("WEST→AKL·MSC LCL",         "ocean_lcl","US_WEST","AU","Auckland","AKL",None,None,"Sydney","SYD",16,22,"MSC",                None,105.0,None,None,135.0,105.0,0.21,0.019,9.0,"MSC LCL via Auckland — short Pacific from West Coast"),
        ("ANY→SYD·MSC FCL",          "ocean_fcl","ANY","AU","Auckland","AKL",None,None,"Sydney","SYD",18,30,"MSC",                   None,None,2600.0,4600.0,0.0,300.0,0.21,0.016,8.9,"MSC FCL to Sydney"),

        # ══════════════════════════════════════════════════════════════════════
        # SINGAPORE (SG)
        # EAST: Long via Middle East (~4-7d air, ~24-32d ocean via Suez)
        # CENTRAL: Pacific via Korean Air/ANA or Middle East, competitive
        # WEST: Short Pacific hop — best rates, 3-5d air, 14-20d ocean
        # ══════════════════════════════════════════════════════════════════════
        ("EAST→DXB·Emirates",        "air","US_EAST","SG","Dubai","DXB",None,None,"Singapore","SIN", 4,6,"Emirates SkyCargo",          6.20,None,None,None, 92.0,58.0,0.21,0.71,8.8,"Emirates JFK-DXB-SIN"),
        ("EAST→DOH·Qatar",           "air","US_EAST","SG","Doha","DOH",None,None,"Singapore","SIN", 4,6,"Qatar Airways Cargo",        6.30,None,None,None, 92.0,60.0,0.21,0.71,8.7,"Qatar JFK-DOH-SIN"),
        ("EAST→FRA·Lufthansa",       "air","US_EAST","SG","Frankfurt","FRA",None,None,"Singapore","SIN", 4,7,"Lufthansa Cargo",          6.40,None,None,None, 92.0,58.0,0.21,0.70,8.7,"Lufthansa JFK-FRA-SIN, two-hub routing"),
        ("CENTRAL→ICN·KoreanAir",    "air","US_CENTRAL","SG","Seoul","ICN",None,None,"Singapore","SIN", 4,6,"Korean Air Cargo",           5.90,None,None,None, 90.0,58.0,0.21,0.70,8.9,"Korean Air ORD-ICN-SIN, Pacific route competitive"),
        ("CENTRAL→DOH·Qatar",        "air","US_CENTRAL","SG","Doha","DOH",None,None,"Singapore","SIN", 4,6,"Qatar Airways Cargo",        6.10,None,None,None, 92.0,60.0,0.21,0.71,8.7,"Qatar ORD-DOH-SIN, Middle East routing"),
        ("CENTRAL→NRT·ANA",          "air","US_CENTRAL","SG","Tokyo","NRT",None,None,"Singapore","SIN", 4,6,"ANA Cargo",                5.95,None,None,None, 90.0,56.0,0.21,0.70,8.8,"ANA ORD-NRT-SIN"),
        ("WEST→SIN·SIA",             "air","US_WEST","SG","Singapore","SIN",None,None,"Singapore","SIN", 3,5,"Singapore Airlines Cargo",  5.80,None,None,None, 88.0,55.0,0.21,0.69,9.3,"SIA LAX-SIN direct, best West Coast option"),
        ("WEST→ICN·KoreanAir",       "air","US_WEST","SG","Seoul","ICN",None,None,"Singapore","SIN", 3,5,"Korean Air Cargo",           5.70,None,None,None, 88.0,54.0,0.21,0.70,9.0,"Korean Air LAX-ICN-SIN, very competitive"),
        ("WEST→HKG·Cathay",          "air","US_WEST","SG","Hong Kong","HKG",None,None,"Singapore","SIN", 3,5,"Cathay Pacific Cargo",      5.85,None,None,None, 88.0,56.0,0.21,0.69,9.1,"Cathay LAX-HKG-SIN"),
        ("EAST→CMB·Maersk LCL",      "ocean_lcl","US_EAST","SG","Colombo","CMB",None,None,"Singapore","SIN",24,32,"Maersk",            None,108.0,None,None,138.0,105.0,0.21,0.017,8.5,"Maersk LCL via Suez/Colombo — long from East Coast"),
        ("CENTRAL→CMB·Hapag LCL",    "ocean_lcl","US_CENTRAL","SG","Colombo","CMB",None,None,"Singapore","SIN",26,34,"Hapag-Lloyd",      None,110.0,None,None,140.0,106.0,0.21,0.017,8.4,"Hapag-Lloyd via Suez/Colombo"),
        ("WEST→SIN·COSCO LCL",       "ocean_lcl","US_WEST","SG","Singapore","SIN",None,None,"Singapore","SIN",14,20,"COSCO",             None,90.0,None,None,120.0,90.0,0.21,0.015,9.1,"COSCO trans-Pacific LCL direct — West Coast big advantage"),
        ("ANY→SIN·PIL FCL",          "ocean_fcl","ANY","SG","Singapore","SIN",None,None,"Singapore","SIN",16,26,"PIL",                  None,None,2100.0,3700.0,0.0,265.0,0.21,0.013,9.1,"PIL FCL to Singapore"),

        # ══════════════════════════════════════════════════════════════════════
        # NETHERLANDS (NL)
        # Very competitive transatlantic — similar pattern to Germany
        # EAST: 1-3d air, ~12d ocean; WEST: 3-5d air, ~22d ocean
        # ══════════════════════════════════════════════════════════════════════
        ("EAST→AMS·KLM",             "air","US_EAST","NL","Amsterdam","AMS",None,None,"Amsterdam","AMS", 1,3,"KLM Cargo",               5.15,None,None,None, 80.0,42.0,0.21,0.61,9.4,"KLM direct JFK-AMS, best East Coast rates"),
        ("EAST→AMS·Delta",           "air","US_EAST","NL","Amsterdam","AMS",None,None,"Amsterdam","AMS", 2,3,"Delta Cargo",             5.25,None,None,None, 80.0,43.0,0.21,0.61,9.0,"Delta JFK-AMS"),
        ("EAST→AMS·FedEx",           "air","US_EAST","NL","Amsterdam","AMS",None,None,"Amsterdam","AMS", 1,2,"FedEx International Priority",6.50,None,None,None, 88.0,42.0,0.21,0.61,9.5,"FedEx express JFK-AMS, guaranteed"),
        ("CENTRAL→AMS·United",       "air","US_CENTRAL","NL","Amsterdam","AMS",None,None,"Amsterdam","AMS", 2,4,"United Cargo",            5.35,None,None,None, 82.0,43.0,0.21,0.62,9.0,"United ORD-AMS"),
        ("CENTRAL→CDG·AirFrance",    "air","US_CENTRAL","NL","Paris","CDG",None,None,"Amsterdam","AMS", 2,4,"Air France Cargo",          5.40,None,None,None, 82.0,44.0,0.21,0.62,8.8,"Air France ORD-CDG, truck to AMS"),
        ("CENTRAL→AMS·FedEx",        "air","US_CENTRAL","NL","Amsterdam","AMS",None,None,"Amsterdam","AMS", 2,3,"FedEx International Priority",6.90,None,None,None, 88.0,43.0,0.21,0.61,9.3,"FedEx priority from ORD"),
        ("WEST→AMS·KLM",             "air","US_WEST","NL","Amsterdam","AMS",None,None,"Amsterdam","AMS", 3,5,"KLM Cargo",               5.55,None,None,None, 84.0,46.0,0.21,0.63,8.8,"KLM LAX-AMS direct"),
        ("WEST→LHR·BA",              "air","US_WEST","NL","London","LHR",None,None,"Amsterdam","AMS", 3,5,"British Airways Cargo",     5.70,None,None,None, 84.0,48.0,0.21,0.63,8.7,"BA via LHR then truck to Netherlands"),
        ("WEST→AMS·FedEx",           "air","US_WEST","NL","Amsterdam","AMS",None,None,"Amsterdam","AMS", 2,4,"FedEx International Priority",7.20,None,None,None, 90.0,47.0,0.21,0.61,9.2,"FedEx premium West Coast to AMS"),
        ("EAST→RTM·Maersk LCL",      "ocean_lcl","US_EAST","NL","Rotterdam","RTM",None,None,"Rotterdam","RTM",12,18,"Maersk",           None,78.0,None,None,108.0,85.0,0.21,0.013,9.4,"Maersk LCL direct NYC-Rotterdam, shortest crossing"),
        ("CENTRAL→RTM·Hapag LCL",    "ocean_lcl","US_CENTRAL","NL","Rotterdam","RTM",None,None,"Rotterdam","RTM",16,22,"Hapag-Lloyd",    None,80.0,None,None,110.0,87.0,0.21,0.013,9.0,"Hapag-Lloyd via East Coast port to Rotterdam"),
        ("WEST→RTM·MSC LCL",         "ocean_lcl","US_WEST","NL","Rotterdam","RTM",None,None,"Rotterdam","RTM",22,30,"MSC",              None,73.0,None,None,105.0,83.0,0.21,0.013,8.8,"MSC LCL West Coast, longer but economy rate"),
        ("ANY→RTM·Maersk FCL",       "ocean_fcl","ANY","NL","Rotterdam","RTM",None,None,"Rotterdam","RTM",14,24,"Maersk",               None,None,1850.0,3200.0,0.0,235.0,0.21,0.011,9.4,"Maersk FCL direct to Rotterdam"),

        # ══════════════════════════════════════════════════════════════════════
        # BRAZIL (BR)
        # Miami (MIA) is the main US-Brazil gateway
        # EAST: Close to MIA, best rates and shortest ocean transit (~14d Atlantic)
        # CENTRAL: Via Houston IAH or MIA connection
        # WEST: Long routing via MIA or Panama Canal (~22d ocean)
        # ══════════════════════════════════════════════════════════════════════
        ("EAST→MIA·LATAM",           "air","US_EAST","BR","Miami","MIA",None,None,"São Paulo","GRU", 2,4,"LATAM Cargo",               6.80,None,None,None,100.0,58.0,0.21,0.65,9.0,"LATAM MIA-GRU, closest US gateway for East Coast"),
        ("EAST→MIA·American",        "air","US_EAST","BR","Miami","MIA",None,None,"São Paulo","GRU", 3,5,"American Airlines Cargo",   7.00,None,None,None,100.0,60.0,0.21,0.66,8.7,"American Airlines via MIA hub"),
        ("EAST→MIA·FedEx",           "air","US_EAST","BR","Miami","MIA",None,None,"São Paulo","GRU", 2,4,"FedEx International Priority",8.20,None,None,None,105.0,60.0,0.21,0.65,9.1,"FedEx express via MIA to São Paulo"),
        ("CENTRAL→IAH·United",       "air","US_CENTRAL","BR","Houston","IAH",None,None,"São Paulo","GRU", 3,5,"United Cargo",            7.20,None,None,None,102.0,62.0,0.21,0.65,8.7,"United IAH-GRU direct from Central US"),
        ("CENTRAL→MIA·LATAM",        "air","US_CENTRAL","BR","Miami","MIA",None,None,"São Paulo","GRU", 3,5,"LATAM Cargo",              7.00,None,None,None,102.0,60.0,0.21,0.65,8.8,"LATAM via MIA from Central US"),
        ("CENTRAL→ATL·Delta",        "air","US_CENTRAL","BR","Atlanta","ATL",None,None,"São Paulo","GRU", 3,5,"Delta Cargo",              7.10,None,None,None,102.0,62.0,0.21,0.65,8.6,"Delta ATL-GRU direct"),
        ("WEST→LAX·LATAM",           "air","US_WEST","BR","Los Angeles","LAX",None,None,"São Paulo","GRU", 4,7,"LATAM Cargo",              8.00,None,None,None,105.0,65.0,0.21,0.66,8.5,"LATAM LAX-GRU, long from West Coast"),
        ("WEST→IAH·United",          "air","US_WEST","BR","Houston","IAH",None,None,"São Paulo","GRU", 4,7,"United Cargo",              8.20,None,None,None,105.0,65.0,0.21,0.66,8.4,"United via Houston hub from West Coast"),
        ("WEST→MIA·American",        "air","US_WEST","BR","Miami","MIA",None,None,"São Paulo","GRU", 4,6,"American Airlines Cargo",   7.90,None,None,None,105.0,65.0,0.21,0.66,8.5,"American via MIA from West Coast"),
        ("EAST→SSZ·Maersk LCL",      "ocean_lcl","US_EAST","BR","Santos","SSZ",None,None,"Santos","SSZ",14,20,"Maersk",               None,105.0,None,None,135.0,100.0,0.21,0.017,8.9,"Maersk LCL direct East Coast-Santos, shortest Brazil route"),
        ("CENTRAL→SSZ·Hapag LCL",    "ocean_lcl","US_CENTRAL","BR","Santos","SSZ",None,None,"Santos","SSZ",16,22,"Hapag-Lloyd",         None,112.0,None,None,140.0,105.0,0.21,0.018,8.6,"Hapag-Lloyd via East Coast port to Santos"),
        ("WEST→SSZ·MSC LCL",         "ocean_lcl","US_WEST","BR","Santos","SSZ",None,None,"Santos","SSZ",22,30,"MSC",                  None,120.0,None,None,148.0,110.0,0.21,0.019,8.4,"MSC via Panama Canal to Santos — long from West Coast"),
        ("ANY→SSZ·Hapag FCL",        "ocean_fcl","ANY","BR","Santos","SSZ",None,None,"Santos","SSZ",16,26,"Hapag-Lloyd",              None,None,2800.0,4900.0,0.0,320.0,0.21,0.016,8.6,"Hapag-Lloyd FCL to Santos"),

        # ══════════════════════════════════════════════════════════════════════
        # CANADA (CA)
        # Short distances, almost domestic
        # EAST: Toronto very close; CENTRAL: ORD-YYZ near-domestic
        # WEST: Vancouver closest Canadian city to US West Coast
        # Ocean: Very short — WEST ~4-8d Seattle-Vancouver, EAST ~6-10d
        # ══════════════════════════════════════════════════════════════════════
        ("EAST→YYZ·AirCanada Exp",   "air","US_EAST","CA","Toronto","YYZ",None,None,"Toronto","YYZ", 1,2,"Air Canada Cargo",          4.80,None,None,None, 55.0,30.0,0.21,0.28,9.7,"Air Canada express JFK-YYZ"),
        ("EAST→YYZ·AirCanada Std",   "air","US_EAST","CA","Toronto","YYZ",None,None,"Toronto","YYZ", 1,2,"Air Canada Cargo",          3.80,None,None,None, 55.0,30.0,0.21,0.28,9.6,"Air Canada standard JFK-YYZ"),
        ("EAST→YYZ·FedEx",           "air","US_EAST","CA","Toronto","YYZ",None,None,"Toronto","YYZ", 1,2,"FedEx International Priority",5.20,None,None,None, 58.0,32.0,0.21,0.28,9.4,"FedEx Canada express from East Coast"),
        ("CENTRAL→YYZ·AirCanada",    "air","US_CENTRAL","CA","Toronto","YYZ",None,None,"Toronto","YYZ", 1,2,"Air Canada Cargo",          3.90,None,None,None, 55.0,30.0,0.21,0.28,9.5,"Air Canada ORD-YYZ, near-domestic"),
        ("CENTRAL→YYZ·United",       "air","US_CENTRAL","CA","Toronto","YYZ",None,None,"Toronto","YYZ", 1,2,"United Cargo",              4.00,None,None,None, 55.0,30.0,0.21,0.28,9.3,"United ORD-YYZ belly cargo"),
        ("CENTRAL→YWG·AirCanada",    "air","US_CENTRAL","CA","Winnipeg","YWG",None,None,"Winnipeg","YWG", 1,2,"Air Canada Cargo",         3.70,None,None,None, 52.0,28.0,0.21,0.27,9.2,"Air Canada to Winnipeg, Central Canada gateway"),
        ("WEST→YVR·AirCanada",       "air","US_WEST","CA","Vancouver","YVR",None,None,"Vancouver","YVR", 1,2,"Air Canada Cargo",          3.70,None,None,None, 50.0,28.0,0.21,0.27,9.6,"Air Canada SEA-YVR, closest US-Canada crossing"),
        ("WEST→YVR·FedEx",           "air","US_WEST","CA","Vancouver","YVR",None,None,"Vancouver","YVR", 1,2,"FedEx International Priority",4.50,None,None,None, 55.0,30.0,0.21,0.27,9.3,"FedEx express West Coast to Vancouver"),
        ("WEST→YVR·United",          "air","US_WEST","CA","Vancouver","YVR",None,None,"Vancouver","YVR", 1,2,"United Cargo",              3.85,None,None,None, 50.0,28.0,0.21,0.27,9.2,"United LAX/SEA-YVR"),
        ("EAST→MON·MSC LCL",         "ocean_lcl","US_EAST","CA","Montreal","MON",None,None,"Montreal","MON", 6,10,"MSC",                None,48.0,None,None, 75.0,62.0,0.21,0.009,9.2,"MSC LCL NYC-Montreal"),
        ("CENTRAL→YHZ·Zim LCL",      "ocean_lcl","US_CENTRAL","CA","Halifax","YHZ",None,None,"Halifax","YHZ", 8,14,"Zim",              None,52.0,None,None, 78.0,64.0,0.21,0.010,9.0,"Zim LCL to Halifax, Central Canada gateway"),
        ("WEST→YVR·Evergreen LCL",   "ocean_lcl","US_WEST","CA","Vancouver","YVR",None,None,"Vancouver","YVR", 4,8,"Evergreen",          None,40.0,None,None, 65.0,55.0,0.21,0.008,9.3,"Evergreen LCL Seattle-Vancouver, shortest ocean route anywhere"),
        ("ANY→YHZ·Zim FCL",          "ocean_fcl","ANY","CA","Halifax","YHZ",None,None,"Halifax","YHZ", 7,14,"Zim",                    None,None,900.0,1600.0,0.0,150.0,0.21,0.008,9.3,"Zim FCL Halifax gateway"),
    ]
    c.executemany(
        """INSERT INTO transit_routes (
            route_name, mode, origin_region, dest_country,
            hub1_city, hub1_code, hub2_city, hub2_code,
            dest_port_city, dest_port_code,
            transit_days_min, transit_days_max,
            carrier, rate_per_kg, rate_per_cbm,
            fcl_20ft_rate, fcl_40ft_rate,
            min_charge, handling_fee, fuel_surcharge_pct,
            co2_per_kg, reliability_score, notes
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        routes,
    )


if __name__ == "__main__":
    init_db()
