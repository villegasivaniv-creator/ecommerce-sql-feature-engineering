-- ============================================================================
-- Auditoria de Filtros Temporales y Calidad de Pedidos
-- Verifica cuantos registros se excluyen antes de calcular RFM y Trend para
-- evitar sesgos por mes incompleto, estados invalidos o valores nulos.
-- ============================================================================

WITH params AS (
    SELECT
        DATE '2026-11-30' AS snapshot_date,
        DATE '2025-12-01' AS window_start_date
)
SELECT
    COUNT(*) AS total_raw_orders,
    COUNT(*) FILTER (
        WHERE LOWER(TRIM(o.status)) = 'completed'
          AND TRY_CAST(o.order_date AS DATE) BETWEEN p.window_start_date AND p.snapshot_date
          AND TRY_CAST(o.order_amount AS DOUBLE) > 0
    ) AS valid_orders_in_window,
    COUNT(*) FILTER (
        WHERE LOWER(TRIM(o.status)) <> 'completed'
    ) AS excluded_non_completed,
    COUNT(*) FILTER (
        WHERE TRY_CAST(o.order_date AS DATE) > p.snapshot_date
    ) AS excluded_incomplete_month,
    COUNT(*) FILTER (
        WHERE TRY_CAST(o.order_date AS DATE) < p.window_start_date
    ) AS excluded_before_window,
    COUNT(*) FILTER (
        WHERE TRY_CAST(o.order_amount AS DOUBLE) IS NULL
           OR TRY_CAST(o.order_amount AS DOUBLE) <= 0
    ) AS excluded_null_or_invalid_amount
FROM raw_orders AS o
CROSS JOIN params AS p;
