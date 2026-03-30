"""
train_models.py — Phase 2: ML-based carrier selection & cost prediction.

USAGE:
    python train_models.py

Trains two XGBoost models on the synthetic shipment data and saves them to
backend/models/.  Once trained, the models can be plugged into recommender.py
by importing predict_carrier() and predict_cost() from this module.

Current status: PHASE 2 — not yet wired into /recommend endpoint.
The rule-based recommender (recommender.py) is used in production.
"""

import os
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import LabelEncoder
from sklearn.metrics import accuracy_score, mean_absolute_percentage_error
from xgboost import XGBClassifier, XGBRegressor

sys.path.insert(0, str(Path(__file__).parent))
from database import get_connection, DB_PATH

MODEL_DIR = Path(__file__).parent / "models"
MODEL_DIR.mkdir(exist_ok=True)

CARRIER_MODEL_PATH = MODEL_DIR / "carrier_model.pkl"
COST_MODEL_PATH    = MODEL_DIR / "cost_model.pkl"
ENCODER_PATH       = MODEL_DIR / "label_encoders.pkl"


# ──────────────────────────────────────────────────────────────────────────────
# Feature Engineering
# ──────────────────────────────────────────────────────────────────────────────

FEATURE_COLS = [
    "zone",
    "billable_weight_lb",
    "dim_weight_lb",
    "weight_lb",
    "deadline_days",
    "is_international",
    "month",
    "day_of_week",
    "freight_class_enc",   # 0 if parcel, actual class if LTL
    "division_enc",
]


def load_training_data() -> pd.DataFrame:
    """Pull shipment history from SQLite and engineer features."""
    conn = get_connection()
    df = pd.read_sql_query("""
        SELECT
            shipment_date,
            division,
            weight_lb,
            dim_weight_lb,
            billable_weight_lb,
            zone,
            freight_class,
            deadline_days,
            dest_country,
            carrier,          -- used_carrier  (what was actually shipped)
            optimal_carrier,  -- target for carrier selection model
            actual_cost,      -- target for cost prediction model
            savings_opportunity
        FROM shipments
    """, conn)
    conn.close()

    # Parse dates
    df["shipment_date"] = pd.to_datetime(df["shipment_date"])
    df["month"]         = df["shipment_date"].dt.month
    df["day_of_week"]   = df["shipment_date"].dt.dayofweek

    # Boolean flags
    df["is_international"] = (df["dest_country"] != "US").astype(int)

    # Fill missing freight_class (parcel = 0)
    df["freight_class_enc"] = df["freight_class"].fillna(0).astype(int)

    return df


def encode_labels(df: pd.DataFrame):
    """Label-encode categorical columns. Returns (df, encoders_dict)."""
    encoders = {}

    for col in ("division", "optimal_carrier", "carrier"):
        le = LabelEncoder()
        df[f"{col}_enc"] = le.fit_transform(df[col].astype(str))
        encoders[col] = le

    return df, encoders


def build_feature_matrix(df: pd.DataFrame) -> np.ndarray:
    return df[FEATURE_COLS].values


# ──────────────────────────────────────────────────────────────────────────────
# Model Training
# ──────────────────────────────────────────────────────────────────────────────

def train_carrier_selector(X_train, y_train, X_val, y_val, n_classes: int):
    """
    XGBoost multi-class classifier: predicts the OPTIMAL carrier code given
    shipment features.  We train on `optimal_carrier` (not the historically used
    carrier) so the model learns cost-optimal decisions, not historical bias.
    """
    model = XGBClassifier(
        n_estimators=300,
        max_depth=6,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.8,
        num_class=n_classes,
        use_label_encoder=False,
        eval_metric="mlogloss",
        random_state=42,
        n_jobs=-1,
    )
    model.fit(
        X_train, y_train,
        eval_set=[(X_val, y_val)],
        verbose=False,
    )
    preds = model.predict(X_val)
    acc = accuracy_score(y_val, preds)
    print(f"  Carrier selector accuracy : {acc:.3f}")
    return model


def train_cost_predictor(X_train, y_train, X_val, y_val):
    """
    XGBoost regressor: predicts actual shipment cost.
    Training on actual_cost (not optimal_cost) so the model also captures
    the effect of suboptimal carrier choices.
    """
    model = XGBRegressor(
        n_estimators=400,
        max_depth=6,
        learning_rate=0.04,
        subsample=0.8,
        colsample_bytree=0.8,
        random_state=42,
        n_jobs=-1,
    )
    model.fit(
        X_train, y_train,
        eval_set=[(X_val, y_val)],
        verbose=False,
    )
    preds = model.predict(X_val)
    mape = mean_absolute_percentage_error(y_val, preds) * 100
    print(f"  Cost predictor MAPE       : {mape:.2f}%")
    return model


# ──────────────────────────────────────────────────────────────────────────────
# Inference helpers (used once models are wired into recommender.py)
# ──────────────────────────────────────────────────────────────────────────────

def _load_artifacts():
    with open(CARRIER_MODEL_PATH, "rb") as f:
        carrier_model = pickle.load(f)
    with open(COST_MODEL_PATH, "rb") as f:
        cost_model = pickle.load(f)
    with open(ENCODER_PATH, "rb") as f:
        encoders = pickle.load(f)
    return carrier_model, cost_model, encoders


def predict_carrier(features: dict) -> str:
    """
    Given a feature dict (same keys as FEATURE_COLS), returns the predicted
    optimal carrier service_code.
    """
    carrier_model, _, encoders = _load_artifacts()
    X = np.array([[features[c] for c in FEATURE_COLS]])
    pred_enc = carrier_model.predict(X)[0]
    return encoders["optimal_carrier"].inverse_transform([pred_enc])[0]


def predict_cost(features: dict) -> float:
    """
    Given a feature dict, returns predicted shipment cost in USD.
    """
    _, cost_model, _ = _load_artifacts()
    X = np.array([[features[c] for c in FEATURE_COLS]])
    return float(cost_model.predict(X)[0])


# ──────────────────────────────────────────────────────────────────────────────
# Entry point
# ──────────────────────────────────────────────────────────────────────────────

def main():
    if not DB_PATH.exists():
        print("ERROR: shipping.db not found. Run generate_data.py first.")
        sys.exit(1)

    print("Loading training data …")
    df = load_training_data()
    print(f"  {len(df):,} shipments loaded")

    df, encoders = encode_labels(df)

    X = build_feature_matrix(df)
    y_carrier = df["optimal_carrier_enc"].values
    y_cost    = df["actual_cost"].values

    X_tr, X_val, yc_tr, yc_val, ycost_tr, ycost_val = train_test_split(
        X, y_carrier, y_cost, test_size=0.15, random_state=42
    )

    n_classes = df["optimal_carrier_enc"].nunique()

    print("\nTraining carrier selection model …")
    carrier_model = train_carrier_selector(X_tr, yc_tr, X_val, yc_val, n_classes)

    print("Training cost prediction model …")
    cost_model = train_cost_predictor(X_tr, ycost_tr, X_val, ycost_val)

    # Save artifacts
    with open(CARRIER_MODEL_PATH, "wb") as f:
        pickle.dump(carrier_model, f)
    with open(COST_MODEL_PATH, "wb") as f:
        pickle.dump(cost_model, f)
    with open(ENCODER_PATH, "wb") as f:
        pickle.dump(encoders, f)

    print(f"\nModels saved to {MODEL_DIR}")
    print("To use ML predictions, import predict_carrier / predict_cost from train_models.")


if __name__ == "__main__":
    main()
