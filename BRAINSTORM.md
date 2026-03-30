# Barry-Wehmiller AI Shipping Optimization — Brainstorm & Plan
_Date: 2026-03-30_

---

## 1. Who Is Barry-Wehmiller?

| Attribute | Detail |
|---|---|
| HQ | St. Louis, MO |
| Revenue | $3.6B+ |
| Employees | 12,000+ worldwide |
| Model | Acquisition-driven conglomerate (145+ acquired companies, never sold) |
| Key Platforms | BW Packaging, BW Converting, BW Papersystems, BW Design Group, BW Forsyth Partners |
| ERP | Infor XA (iSeries) + Infor CloudSuite Industrial (SyteLine) — **not SAP, not Oracle** |
| Global Footprint | US, UK, Netherlands, Italy, Germany, Brazil, India, Singapore, China, Australia, Hungary |

**What they ship:**
- Capital equipment (packaging machines, converting lines) — oversized/project cargo
- Spare parts, sensors, electronics, field service kits — parcel
- Sub-assemblies — LTL/FTL

---

## 2. Current State (Pain Points)

### 2a. Core Problem
Manual decision-making across all shipping dimensions:
- Which carrier to use (UPS, DHL, FedEx, LTL providers)?
- What box size to pick?
- Which route/service level?
- What will it cost?

### 2b. Structural Pain Points (BW-Specific)

| # | Pain Point | Root Cause | Estimated Impact |
|---|---|---|---|
| 1 | **Fragmented carrier contracts** | 145+ acquired entities negotiate independently — no volume consolidation | 10–20% cost savings unrealized |
| 2 | **DIM weight overcharges** | Non-optimized box selection leaves 30–40% void fill; DIM charges inflate costs | 21–35% parcel cost inflation |
| 3 | **Expedited freight overuse** | No demand forecasting link to shipping — last-minute air/express decisions | 5–10x cost vs. planned ground |
| 4 | **Zero cross-divisional visibility** | No centralized TMS across 40+ BW Packaging locations alone | Reactive ops, missed SLAs |
| 5 | **Carrier invoice leakage** | No systematic parcel audit across divisions | 2–5% of total parcel spend unrecovered |
| 6 | **International compliance friction** | 4-continent operations, customs docs, HS codes, hazmat — manual per shipment | Delays, fines, rework |
| 7 | **Data fragmentation** | Each acquisition runs different ERP/WMS instances, different shipping data schemas | Cannot train unified AI model without harmonization |
| 8 | **Heavy equipment routing** | Oversized loads, permits, RoRo ocean freight — completely manual, no AI tools apply | High labor cost, errors |

### 2c. What They DON'T Have Today
- No centralized TMS (Transportation Management System)
- No AI-based carrier selection engine
- No automated cartonization / box sizing
- No cross-divisional shipping spend visibility dashboard
- No predictive cost modeling
- No real-time carrier performance tracking (on-time % by lane)

---

## 3. Data Available

**3+ years of historical shipment data** — this is the gold. Assuming it contains:

| Field | Notes |
|---|---|
| Shipment date | Enables seasonality, day-of-week patterns |
| Origin / Destination (ZIP/country) | Lane-level analysis |
| Package weight + dimensions | DIM vs. actual weight analysis |
| Carrier + service level used | Training target for carrier selection |
| Actual cost billed | Training target for cost prediction |
| Requested delivery date | Enables urgency scoring |
| Division / business unit | Enables division-level benchmarking |
| On-time delivery flag (if tracked) | Carrier performance scoring |

---

## 4. Solution Architecture (Proposed)

```
┌─────────────────────────────────────────────────────────┐
│                    DATA LAYER                           │
│  Infor XA / SyteLine  ──►  ETL / Data Harmonization    │
│  Historical Shipment CSVs  ──►  Unified Schema          │
│  Carrier Rate API feeds (UPS, DHL, FedEx)               │
└────────────────────┬────────────────────────────────────┘
                     │
┌────────────────────▼────────────────────────────────────┐
│                  AI ENGINE (4 modules)                  │
│                                                         │
│  ┌─────────────────┐  ┌──────────────────────────────┐  │
│  │  1. CARTONIZATION│  │  2. CARRIER SELECTION        │  │
│  │  3D Bin Packing  │  │  XGBoost/LightGBM            │  │
│  │  + ML heuristics │  │  + Rules Engine              │  │
│  └─────────────────┘  └──────────────────────────────┘  │
│                                                         │
│  ┌─────────────────┐  ┌──────────────────────────────┐  │
│  │  3. COST PREDICT │  │  4. ROUTE OPTIMIZATION       │  │
│  │  Ensemble Regress│  │  OR-Tools / heuristic VRP    │  │
│  │  XGBoost + LSTM  │  │  (for multi-stop / LTL)      │  │
│  └─────────────────┘  └──────────────────────────────┘  │
└────────────────────┬────────────────────────────────────┘
                     │
┌────────────────────▼────────────────────────────────────┐
│              MULTI-CARRIER API LAYER                    │
│  EasyPost / nShift / Banyan Technology                  │
│  Real-time rate shopping across 100+ carriers           │
└────────────────────┬────────────────────────────────────┘
                     │
┌────────────────────▼────────────────────────────────────┐
│           DECISION INTERFACE                            │
│  • Web UI: recommendation shown to shipping clerk       │
│  • API: ERP push-back for automated booking             │
│  • Analytics Dashboard: spend visibility, savings       │
└─────────────────────────────────────────────────────────┘
```

---

## 5. The Four AI Modules

### Module 1: Cartonization (Box Sizing)
**Problem:** Pick the right box to minimize DIM weight charges and material cost.

- **Approach:** 3D Bin Packing algorithm (NP-hard, use heuristics for real-time)
  - Phase 1: Solve offline over historical orders → identify optimal box set (SKU of boxes to stock)
  - Phase 2: Real-time lookup table trained on historical order compositions
  - Phase 3 (stretch): Reinforcement Learning for dynamic box fleet optimization
- **Input:** List of items in order (L×W×H, weight), fragility flags
- **Output:** Recommended box type, void fill estimate, predicted DIM weight
- **Quick Win:** Even a simple rule-based approach (item volume → nearest box tier) beats manual selection

### Module 2: Carrier Selection
**Problem:** Choose the best carrier+service for each shipment.

- **Approach:** XGBoost classifier trained on historical shipments
- **Features:**
  - Origin/destination ZIP
  - Package weight, DIM weight
  - Service level required (ground / 2-day / overnight / international)
  - Declared value
  - Carrier historical on-time % on this lane
  - Current fuel surcharge index
  - Day of week / seasonality
  - Division/account (negotiated rate tier)
- **Output:** Ranked list of carrier+service options with:
  - Predicted cost
  - Predicted transit days
  - Carrier reliability score
- **Overlay:** Hard rules engine (hazmat exclusions, carrier coverage gaps, division preferences)

### Module 3: Cost Prediction
**Problem:** Predict actual landed cost before booking.

- **Approach:** Ensemble regression (XGBoost point estimate + LSTM for rate trend)
- **Why it matters:** Budget accuracy, "should-cost" benchmarking, catching invoice discrepancies
- **Key features:** Same as carrier selection + fuel index time series + carrier rate change history
- **Target accuracy:** R² > 0.90 (research shows 0.96 achievable with sufficient data)
- **Stretch:** Predict accessorial charges (residential delivery surcharge, fuel, liftgate)

### Module 4: Route Optimization (Phase 2)
**Problem:** For multi-stop or LTL shipments, find the optimal route/consolidation.

- **Approach:** Google OR-Tools (VRP solver) for initial implementation
- **Use case at BW:** Field service parts dispatch, multi-plant LTL consolidation
- **Input:** Set of shipments to move, time windows, carrier capacity constraints
- **Output:** Optimal stop sequence, carrier assignment, estimated cost savings vs. individual bookings

---

## 6. Build vs. Buy Decision

| Approach | Pros | Cons | Verdict |
|---|---|---|---|
| **Buy Enterprise TMS** (Oracle OTM, Descartes) | Feature-rich, proven | $500K–$2M+ setup, 12–18 month deployment, forces process change | Too slow, too expensive for MVP |
| **Buy Multi-Carrier SaaS** (EasyPost, Shipium) | API-first, fast, 100+ carriers | Black-box AI, limited customization, recurring per-shipment fees | Good for carrier API layer only |
| **Build Custom AI Engine** | Full control, trained on BW data, competitive moat | Requires ML engineering, data pipeline work | RIGHT CALL — leverage 3yr history |
| **Hybrid (recommended)** | Custom AI brain + EasyPost for carrier API + Infor integration | Best of both | **RECOMMENDED** |

**Recommended stack:**
- Custom AI models (Python: scikit-learn, XGBoost, LightGBM)
- EasyPost or nShift for live carrier rate API
- React/Next.js for decision UI
- FastAPI backend
- PostgreSQL for data warehouse
- Infor XA integration via REST/EDI

---

## 7. Phased Implementation Plan

### Phase 1 — Foundation (Months 1–2)
**Goal:** Data pipeline + proof of concept

- [ ] Define unified shipment data schema
- [ ] ETL historical data from all available sources (3yr history)
- [ ] Data quality audit: missing fields, carrier mapping, cost normalization
- [ ] Exploratory Data Analysis: lane volume, carrier distribution, cost drivers, DIM charge frequency
- [ ] Set up data warehouse (PostgreSQL / cloud)
- [ ] Baseline metrics: current cost per shipment, DIM charge %, carrier mix, on-time %

**Deliverable:** Clean dataset + EDA report + baseline cost model

---

### Phase 2 — AI Models (Months 2–4)
**Goal:** Train and validate the three core models

- [ ] Carrier Selection model: Train XGBoost, validate with holdout data, measure accuracy
- [ ] Cost Prediction model: Train ensemble regression, measure MAPE
- [ ] Cartonization: Implement 3D bin packing heuristic, validate against historical box choices
- [ ] Build offline simulation: what would savings have been over last 12 months if AI was used?

**Deliverable:** Model accuracy report + simulated savings estimate ($$)

---

### Phase 3 — Integration & UI (Months 3–5)
**Goal:** Working recommendation engine

- [ ] FastAPI backend with /recommend endpoint
- [ ] Integrate EasyPost (or nShift for EU) for live rate shopping
- [ ] Build React web UI: shipping clerk enters order details → gets AI recommendation
- [ ] Integrate with Infor XA (read shipment data, push carrier selection back)
- [ ] Parcel audit module: flag billing discrepancies vs. predicted cost

**Deliverable:** Working MVP deployed to one pilot division

---

### Phase 4 — Analytics & Rollout (Months 5–8)
**Goal:** Prove savings, expand to all divisions

- [ ] Savings dashboard: AI-recommended vs. actual, cost saved, DIM improvement
- [ ] Carrier performance tracking by lane
- [ ] Roll out to additional BW divisions
- [ ] Feedback loop: capture overrides (when did clerk override AI? why?) to retrain models
- [ ] Route optimization module for LTL consolidation

**Deliverable:** Enterprise-wide rollout + ROI report

---

## 8. Expected ROI

| Optimization Area | Mechanism | Estimated Savings |
|---|---|---|
| Carrier consolidation (enterprise rates) | Volume aggregation across 145+ entities → better contracts | 10–20% of total shipping spend |
| DIM weight optimization (cartonization) | Better box selection → lower DIM charges | 15–25% of parcel shipping cost |
| Expedited freight reduction | Predictive shipping → shift air to ground | 5–10% of total shipping spend |
| Parcel audit / invoice recovery | AI cost prediction → catch billing errors | 2–5% of parcel spend |
| **Total estimated savings** | | **20–35% of total shipping spend** |

At a $3B manufacturing company, shipping spend is typically 1.5–3% of revenue = **$45M–$90M/year in shipping**.
→ 20–35% savings = **$9M–$31M/year potential impact**

---

## 9. Key Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Data quality / fragmentation across acquired companies | Phase 1 dedicated entirely to data harmonization |
| Change management — shipping clerks resist AI | UI shows explanation ("why this carrier"), allows override, builds trust gradually |
| Carrier API rate accuracy (quoted ≠ billed) | Parcel audit module; retrain cost model on billed actuals |
| Heavy equipment shipments don't fit parcel model | Separate workflow/model for oversized cargo (Phase 2+) |
| International carrier API coverage gaps | Use nShift for EU carriers + regional carrier integration |
| Model drift as carrier rates/contracts change | Scheduled model retraining (monthly) on fresh shipment data |

---

## 10. First Questions to Resolve

Before writing a single line of code, we need answers to:

1. **What format is the 3-year historical data in?** (ERP export CSVs? Excel? Direct DB access?)
2. **How many distinct divisions will be in scope for Phase 1?** (Pilot 1–2 divisions first?)
3. **Which carriers are currently most used?** (UPS, DHL, FedEx? Any LTL?)
4. **Do we have actual billed costs in the data, or just quoted rates?**
5. **What is the primary shipment type in scope?** (Parcel/small package first, or LTL too?)
6. **Is there a preferred cloud provider?** (AWS, Azure, GCP — for hosting the AI engine)
7. **What is the integration expectation with Infor XA?** (Real-time API push? Daily batch? Manual export/import?)
8. **Who is the end user?** (Shipping clerks at each division? Central team? Both?)

---

## Next Steps

1. **Answer the 10 questions above** — Sridharan to provide data samples and scope clarity
2. **Set up project repo** — Python monorepo: `data/`, `models/`, `api/`, `ui/`
3. **Start with EDA** — load historical shipment data, profile it, find the biggest cost drivers
4. **Define MVP scope** — recommend: Carrier Selection for parcel (UPS/DHL/FedEx) for 1–2 pilot divisions

---
_Built with Claude Code — AI Shipping Optimization for Barry-Wehmiller_
