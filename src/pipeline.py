import logging
import time
from pathlib import Path
from typing import Any

import duckdb

from src.config import EXPECTED_COLUMNS, VALID_RISK_SEGMENTS

logger = logging.getLogger(__name__)


def register_csv_views(
    con: duckdb.DuckDBPyConnection,
    users_csv: Path,
    orders_csv: Path,
) -> None:
    # Registra los CSV fuente como vistas virtuales en DuckDB (:memory:).
    if not users_csv.exists():
        raise FileNotFoundError(f"Archivo de usuarios no encontrado: {users_csv}")
    if not orders_csv.exists():
        raise FileNotFoundError(f"Archivo de pedidos no encontrado: {orders_csv}")

    con.execute(
        f"CREATE OR REPLACE TEMP VIEW raw_users AS "
        f"SELECT * FROM read_csv_auto('{users_csv.resolve().as_posix()}', header = true);"
    )
    con.execute(
        f"CREATE OR REPLACE TEMP VIEW raw_orders AS "
        f"SELECT * FROM read_csv_auto('{orders_csv.resolve().as_posix()}', header = true);"
    )


def execute_sql_file(
    con: duckdb.DuckDBPyConnection,
    sql_path: Path,
) -> dict[str, Any]:
    # Ejecuta un archivo SQL y devuelve columnas, filas y tiempo de respuesta en ms.
    if not sql_path.exists():
        raise FileNotFoundError(f"Archivo SQL no encontrado: {sql_path}")

    query = sql_path.read_text(encoding="utf-8")
    start = time.perf_counter()
    cur = con.execute(query)
    rows = cur.fetchall()
    columns = [desc[0] for desc in cur.description] if cur.description else []
    elapsed_ms = (time.perf_counter() - start) * 1000

    return {
        "query": query,
        "columns": columns,
        "rows": rows,
        "elapsed_ms": elapsed_ms,
    }


def validate_domain_rules(
    columns: list[str],
    rows: list[tuple[Any, ...]],
    expected_user_count: int,
) -> None:
    # Valida reglas de calidad de datos y consistencia de dominio para entrenamiento ML.
    if not rows:
        raise ValueError("El dataset de features esta vacio.")

    if columns != EXPECTED_COLUMNS:
        raise ValueError(
            f"Esquema invalido. Esperado: {EXPECTED_COLUMNS} | Obtenido: {columns}"
        )

    if len(rows) != expected_user_count:
        raise ValueError(
            f"Cardinalidad inconsistente: esperados {expected_user_count} usuarios, obtenidos {len(rows)}."
        )

    col_idx = {name: i for i, name in enumerate(columns)}
    seen_users: set[str] = set()

    for row in rows:
        if any(val is None for val in row):
            raise ValueError(f"Se detecto valor NULL en la fila del usuario {row[col_idx['user_id']]}.")

        uid = str(row[col_idx["user_id"]])
        if uid in seen_users:
            raise ValueError(f"Usuario duplicado en dataset final: {uid}")
        seen_users.add(uid)

        recency = row[col_idx["recency_days"]]
        tenure = row[col_idx["tenure_days"]]
        freq = row[col_idx["frequency_orders"]]
        monetary = row[col_idx["monetary_total"]]
        has_hist = row[col_idx["has_purchase_history"]]
        quartile = row[col_idx["value_quartile"]]
        risk_seg = row[col_idx["churn_risk_segment"]]

        if recency < 0 or tenure < 0:
            raise ValueError(f"Valores temporales negativos para {uid}: recency={recency}, tenure={tenure}.")
        if freq < 0 or monetary < 0:
            raise ValueError(f"Metricas RFM negativas para {uid}: freq={freq}, monetary={monetary}.")
        if (freq > 0 and has_hist != 1) or (freq == 0 and has_hist != 0):
            raise ValueError(f"Inconsistencia entre frequency_orders y has_purchase_history en {uid}.")
        if quartile not in (1, 2, 3, 4):
            raise ValueError(f"Cuartil fuera de rango [1-4] en {uid}: {quartile}.")
        if risk_seg not in VALID_RISK_SEGMENTS:
            raise ValueError(f"Segmento de riesgo no reconocido en {uid}: {risk_seg}.")


def export_features_parquet(
    con: duckdb.DuckDBPyConnection,
    sql_query: str,
    output_path: Path,
) -> Path:
    # Exporta el resultado de la consulta de features a Parquet comprimido con Snappy.
    output_path.parent.mkdir(parents=True, exist_ok=True)
    clean_sql = sql_query.strip().rstrip(";")
    con.execute(
        f"COPY ({clean_sql}) TO '{output_path.resolve().as_posix()}' "
        f"(FORMAT PARQUET, COMPRESSION SNAPPY);"
    )
    return output_path
