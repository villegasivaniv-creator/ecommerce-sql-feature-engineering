from pathlib import Path

import duckdb
import pytest

from src.config import AUDIT_SQL, EXPECTED_COLUMNS, FEATURES_SQL, ORDERS_CSV, USERS_CSV
from src.pipeline import (
    execute_sql_file,
    export_features_parquet,
    register_csv_views,
    validate_domain_rules,
)


def _rows_by_user(columns: list[str], rows: list[tuple]) -> dict[str, dict]:
    return {row[0]: dict(zip(columns, row)) for row in rows}


def test_sample_dataset_schema_and_domain_rules() -> None:
    # Valida ejecucion completa sobre el dataset de muestra: 50 usuarios, 19 columnas, 0 NULLs.
    with duckdb.connect(database=":memory:") as con:
        register_csv_views(con, USERS_CSV, ORDERS_CSV)
        res = execute_sql_file(con, FEATURES_SQL)

        assert res["columns"] == EXPECTED_COLUMNS
        assert len(res["rows"]) == 50
        validate_domain_rules(res["columns"], res["rows"], expected_user_count=50)


def test_audit_filters_detect_all_bias_sources() -> None:
    # Confirma que los filtros detecten y excluyan cancelados, mes incompleto, fuera de ventana y nulos.
    with duckdb.connect(database=":memory:") as con:
        register_csv_views(con, USERS_CSV, ORDERS_CSV)
        audit = execute_sql_file(con, AUDIT_SQL)
        metrics = dict(zip(audit["columns"], audit["rows"][0]))

        assert metrics["total_raw_orders"] > metrics["valid_orders_in_window"]
        assert metrics["excluded_non_completed"] > 0
        assert metrics["excluded_incomplete_month"] > 0
        assert metrics["excluded_before_window"] > 0
        assert metrics["excluded_null_or_invalid_amount"] > 0


def test_rfm_trend_and_null_handling_on_controlled_fixture() -> None:
    # Prueba matematica exacta de Recency, Frequency, Monetary, Trend y usuarios sin compras.
    with duckdb.connect(database=":memory:") as con:
        con.execute(
            """
            CREATE TEMP TABLE raw_users (
                user_id VARCHAR,
                signup_date VARCHAR,
                segment VARCHAR,
                region VARCHAR
            );
            CREATE TEMP TABLE raw_orders (
                order_id VARCHAR,
                user_id VARCHAR,
                order_date VARCHAR,
                order_amount DOUBLE,
                status VARCHAR
            );
            INSERT INTO raw_users VALUES
                ('UA', '2025-12-01', 'Enterprise', 'Mendoza'),
                ('UB', '2026-09-01', 'Consumer', 'Cordoba'),
                ('UC', '2026-06-01', 'Small Business', 'Rosario');

            INSERT INTO raw_orders VALUES
                -- UA: 220 en 11 meses previos (prom 20.00/mes) + 200 en nov -> delta +180.00
                ('O1', 'UA', '2026-01-10', 110.0, 'completed'),
                ('O2', 'UA', '2026-02-10', 110.0, 'completed'),
                ('O3', 'UA', '2026-11-20', 200.0, 'completed'),
                -- UB: 200 en 2 meses previos (prom 100.00/mes) + 0 validos en nov -> delta -100.00
                -- Incluye 1 pedido cancelado y 1 pedido en mes parcial (dic) que deben ignorarse
                ('O4', 'UB', '2026-09-15', 100.0, 'completed'),
                ('O5', 'UB', '2026-10-15', 100.0, 'completed'),
                ('O6', 'UB', '2026-11-10', 500.0, 'cancelled'),
                ('O7', 'UB', '2026-12-05', 300.0, 'completed');
            """
        )

        res = execute_sql_file(con, FEATURES_SQL)
        validate_domain_rules(res["columns"], res["rows"], expected_user_count=3)
        by_user = _rows_by_user(res["columns"], res["rows"])

        # Usuario A: crecimiento positivo y cadencia exacta
        ua = by_user["UA"]
        assert ua["recency_days"] == 10
        assert ua["frequency_orders"] == 3
        assert ua["monetary_total"] == pytest.approx(420.0)
        assert ua["avg_days_between_orders"] == pytest.approx(157.0)
        assert ua["last_month_spend"] == pytest.approx(200.0)
        assert ua["hist_avg_monthly_spend"] == pytest.approx(20.0)
        assert ua["spend_trend_delta"] == pytest.approx(180.0)
        assert ua["monetary_rank"] == 1

        # Usuario B: filtros excluyen cancelado y mes incompleto de diciembre
        ub = by_user["UB"]
        assert ub["recency_days"] == 46
        assert ub["frequency_orders"] == 2
        assert ub["monetary_total"] == pytest.approx(200.0)
        assert ub["last_month_spend"] == pytest.approx(0.0)
        assert ub["hist_avg_monthly_spend"] == pytest.approx(100.0)
        assert ub["spend_trend_delta"] == pytest.approx(-100.0)
        assert ub["churn_risk_segment"] == "En Desaceleracion"

        # Usuario C: sin compras -> 0 en agregaciones, recency desde signup (no 0)
        uc = by_user["UC"]
        assert uc["recency_days"] == 182
        assert uc["frequency_orders"] == 0
        assert uc["monetary_total"] == pytest.approx(0.0)
        assert uc["spend_trend_delta"] == pytest.approx(0.0)
        assert uc["has_purchase_history"] == 0
        assert uc["churn_risk_segment"] == "Sin Compras"


def test_export_parquet_roundtrip(tmp_path: Path) -> None:
    # Verifica que la salida exportada a Parquet sea legible y conserve las 50 filas.
    out_file = tmp_path / "features_test.parquet"
    with duckdb.connect(database=":memory:") as con:
        register_csv_views(con, USERS_CSV, ORDERS_CSV)
        res = execute_sql_file(con, FEATURES_SQL)
        export_features_parquet(con, res["query"], out_file)

        assert out_file.exists()
        parquet_count = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{out_file.resolve().as_posix()}')"
        ).fetchone()[0]
        assert parquet_count == 50


def test_validate_domain_rules_rejects_empty_and_invalid_inputs() -> None:
    # Confirma que el validador quiebre con ValueError ante entradas vacias, NULL o inconsistentes.
    with pytest.raises(ValueError, match="vacio"):
        validate_domain_rules(EXPECTED_COLUMNS, [], expected_user_count=1)

    row_with_null = (
        "U001", "Consumer", "Mendoza", 100, 10, 2, None, 50.0, 15.0,
        50.0, 50.0, 50.0, 0.0, 0.0, 1, 1, 1, 1, "Saludable / Activo",
    )
    with pytest.raises(ValueError, match="NULL"):
        validate_domain_rules(EXPECTED_COLUMNS, [row_with_null], expected_user_count=1)

    row_negative_monetary = (
        "U001", "Consumer", "Mendoza", 100, 10, 2, -10.0, 50.0, 15.0,
        50.0, 50.0, 50.0, 0.0, 0.0, 1, 1, 1, 1, "Saludable / Activo",
    )
    with pytest.raises(ValueError, match="negativas"):
        validate_domain_rules(EXPECTED_COLUMNS, [row_negative_monetary], expected_user_count=1)


def test_missing_input_files_raise_file_not_found(tmp_path: Path) -> None:
    with duckdb.connect(database=":memory:") as con:
        with pytest.raises(FileNotFoundError):
            register_csv_views(con, tmp_path / "no_users.csv", tmp_path / "no_orders.csv")
