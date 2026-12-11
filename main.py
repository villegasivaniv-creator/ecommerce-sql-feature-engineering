import logging
import sys

import duckdb

from src.config import AUDIT_SQL, FEATURES_SQL, ORDERS_CSV, OUTPUT_PARQUET, USERS_CSV
from src.formatter import format_table
from src.pipeline import (
    execute_sql_file,
    export_features_parquet,
    register_csv_views,
    validate_domain_rules,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("sql_feature_engineering")


def run_pipeline() -> None:
    logger.info("=== Iniciando Ingenieria de Features con SQL Analitico (DuckDB :memory:) ===")

    try:
        with duckdb.connect(database=":memory:") as con:
            register_csv_views(con, USERS_CSV, ORDERS_CSV)

            # 1. Auditoria de filtros temporales y calidad
            audit_res = execute_sql_file(con, AUDIT_SQL)
            print("\n=== 1. Auditoria de Filtros Temporales y Calidad de Datos ===")
            print(format_table(audit_res["columns"], audit_res["rows"]))

            # 2. Ejecucion de la consulta principal de features
            feat_res = execute_sql_file(con, FEATURES_SQL)
            feat_cols = feat_res["columns"]
            feat_rows = feat_res["rows"]

            # 3. Validacion automatica de reglas de dominio (0 NULLs, cardinalidad y rangos)
            total_users = con.execute("SELECT COUNT(*) FROM raw_users").fetchone()[0]
            validate_domain_rules(feat_cols, feat_rows, expected_user_count=total_users)

            logger.info(
                "Consulta ejecutada en %.2f ms | %d usuarios x %d features | Validacion de dominio OK.",
                feat_res["elapsed_ms"],
                len(feat_rows),
                len(feat_cols),
            )

            # Vista previa compacta de variables principales
            preview_names = (
                "user_id",
                "recency_days",
                "frequency_orders",
                "monetary_total",
                "last_month_spend",
                "hist_avg_monthly_spend",
                "spend_trend_delta",
                "monetary_rank",
                "churn_risk_segment",
            )
            preview_idx = [feat_cols.index(c) for c in preview_names]
            preview_rows = [tuple(row[i] for i in preview_idx) for row in feat_rows]
            print("\n=== 2. Vista Previa de Features Generadas (Top 10 por Monetary) ===")
            print(format_table(list(preview_names), preview_rows, max_rows=10))

            # Distribucion de segmentos de riesgo
            seg_idx = feat_cols.index("churn_risk_segment")
            counts: dict[str, int] = {}
            for row in feat_rows:
                seg = str(row[seg_idx])
                counts[seg] = counts.get(seg, 0) + 1
            print("\n=== 3. Distribucion de Segmentos de Riesgo de Churn ===")
            print(format_table(["churn_risk_segment", "users_count"], sorted(counts.items())))

            # 4. Exportacion a Parquet local
            output_file = export_features_parquet(con, feat_res["query"], OUTPUT_PARQUET)
            logger.info("Dataset de entrenamiento exportado en: %s", output_file)

    except Exception as err:
        logger.critical("Fallo durante la ejecucion del pipeline SQL: %s", err)
        sys.exit(1)


if __name__ == "__main__":
    run_pipeline()
