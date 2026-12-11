from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
USERS_CSV = PROJECT_ROOT / "data" / "sample" / "users.csv"
ORDERS_CSV = PROJECT_ROOT / "data" / "sample" / "orders.csv"
AUDIT_SQL = PROJECT_ROOT / "sql" / "audit_filters.sql"
FEATURES_SQL = PROJECT_ROOT / "sql" / "feature_engineering_churn.sql"
OUTPUT_PARQUET = PROJECT_ROOT / "data" / "output" / "user_features_churn.parquet"

EXPECTED_COLUMNS = [
    "user_id",
    "segment",
    "region",
    "tenure_days",
    "recency_days",
    "frequency_orders",
    "monetary_total",
    "avg_order_value",
    "avg_days_between_orders",
    "last_month_spend",
    "prev_month_spend",
    "hist_avg_monthly_spend",
    "spend_trend_delta",
    "spend_trend_pct",
    "has_purchase_history",
    "is_active_last_month",
    "monetary_rank",
    "value_quartile",
    "churn_risk_segment",
]

VALID_RISK_SEGMENTS = {
    "Saludable / Activo",
    "En Desaceleracion",
    "Alto Riesgo Churn",
    "Sin Compras",
}
