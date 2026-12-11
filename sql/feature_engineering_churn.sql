-- ============================================================================
-- Ingenieria de Features para Prediccion de Churn (E-commerce)
-- Motor compatible: DuckDB / SQL Analitico Estandar
--
-- Features principales por usuario:
--   * Recency (recency_days)
--   * Frequency (frequency_orders)
--   * Monetary (monetary_total, avg_order_value)
--   * Trend (last_month_spend, hist_avg_monthly_spend, spend_trend_delta, spend_trend_pct)
--   * Cadencia y ranking con funciones de ventana (LAG, SUM OVER, AVG OVER, DENSE_RANK, NTILE)
-- ============================================================================

WITH params AS (
    -- Fecha de corte al cierre del ultimo mes calendario completo (evita sesgo de mes parcial)
    SELECT
        DATE '2026-11-30' AS snapshot_date,
        DATE '2025-12-01' AS window_start_date,
        DATE '2026-11-01' AS last_month_start
),

calendar_months AS (
    -- Espina calendario de los 12 meses completos de observacion
    SELECT month_start
    FROM (
        VALUES
            (DATE '2025-12-01'),
            (DATE '2026-01-01'),
            (DATE '2026-02-01'),
            (DATE '2026-03-01'),
            (DATE '2026-04-01'),
            (DATE '2026-05-01'),
            (DATE '2026-06-01'),
            (DATE '2026-07-01'),
            (DATE '2026-08-01'),
            (DATE '2026-09-01'),
            (DATE '2026-10-01'),
            (DATE '2026-11-01')
    ) AS cal(month_start)
),

clean_orders AS (
    -- 1. Depuracion estricta: solo pedidos completados, montos positivos y ventana cerrada de 12 meses
    SELECT
        o.order_id,
        o.user_id,
        TRY_CAST(o.order_date AS DATE) AS order_date,
        CAST(DATE_TRUNC('month', TRY_CAST(o.order_date AS DATE)) AS DATE) AS order_month,
        TRY_CAST(o.order_amount AS DOUBLE) AS order_amount
    FROM raw_orders AS o
    CROSS JOIN params AS p
    WHERE LOWER(TRIM(o.status)) = 'completed'
      AND TRY_CAST(o.order_date AS DATE) IS NOT NULL
      AND TRY_CAST(o.order_date AS DATE) BETWEEN p.window_start_date AND p.snapshot_date
      AND TRY_CAST(o.order_amount AS DOUBLE) IS NOT NULL
      AND TRY_CAST(o.order_amount AS DOUBLE) > 0
),

order_sequence AS (
    -- 2. Funciones de ventana a nivel transaccional (LAG y SUM OVER acumulado)
    SELECT
        order_id,
        user_id,
        order_date,
        order_amount,
        LAG(order_date) OVER (
            PARTITION BY user_id
            ORDER BY order_date ASC, order_id ASC
        ) AS prev_order_date,
        SUM(order_amount) OVER (
            PARTITION BY user_id
            ORDER BY order_date ASC, order_id ASC
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS running_monetary_spend
    FROM clean_orders
),

user_rfm_base AS (
    -- 3. Agregacion RFM base por usuario (con GROUP BY explicito)
    SELECT
        user_id,
        MAX(order_date) AS last_order_date,
        COUNT(DISTINCT order_id) AS frequency_orders,
        ROUND(SUM(order_amount), 2) AS monetary_total,
        ROUND(AVG(order_amount), 2) AS avg_order_value,
        ROUND(MAX(running_monetary_spend), 2) AS max_cumulative_spend,
        ROUND(
            AVG(
                CASE
                    WHEN prev_order_date IS NOT NULL
                    THEN DATEDIFF('day', prev_order_date, order_date)
                END
            ),
            2
        ) AS avg_days_between_orders
    FROM order_sequence
    GROUP BY user_id
),

monthly_spend AS (
    -- 4. Gasto mensual agregado por usuario y mes calendario
    SELECT
        user_id,
        order_month,
        ROUND(SUM(order_amount), 2) AS monthly_spend
    FROM clean_orders
    GROUP BY user_id, order_month
),

user_month_grid AS (
    -- 5. Grilla usuario x mes desde el mes de registro (evita sesgar promedios con meses previos al alta)
    SELECT
        u.user_id,
        cm.month_start,
        COALESCE(ms.monthly_spend, 0.0) AS monthly_spend
    FROM raw_users AS u
    CROSS JOIN calendar_months AS cm
    LEFT JOIN monthly_spend AS ms
        ON u.user_id = ms.user_id
       AND cm.month_start = ms.order_month
    WHERE cm.month_start >= CAST(DATE_TRUNC('month', TRY_CAST(u.signup_date AS DATE)) AS DATE)
),

monthly_window_metrics AS (
    -- 6. Funciones de ventana mensuales para Trend (AVG OVER historico previo y LAG mes anterior)
    SELECT
        user_id,
        month_start,
        monthly_spend AS last_month_spend,
        LAG(monthly_spend, 1, 0.0) OVER (
            PARTITION BY user_id
            ORDER BY month_start ASC
        ) AS prev_month_spend,
        ROUND(
            AVG(monthly_spend) OVER (
                PARTITION BY user_id
                ORDER BY month_start ASC
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ),
            2
        ) AS hist_avg_monthly_spend
    FROM user_month_grid
),

user_trends AS (
    -- 7. Delta de tendencia al cierre del ultimo mes completo (2026-11)
    SELECT
        m.user_id,
        ROUND(m.last_month_spend, 2) AS last_month_spend,
        ROUND(m.prev_month_spend, 2) AS prev_month_spend,
        COALESCE(m.hist_avg_monthly_spend, 0.0) AS hist_avg_monthly_spend,
        ROUND(m.last_month_spend - COALESCE(m.hist_avg_monthly_spend, 0.0), 2) AS spend_trend_delta,
        CASE
            WHEN COALESCE(m.hist_avg_monthly_spend, 0.0) > 0
            THEN ROUND(
                ((m.last_month_spend - m.hist_avg_monthly_spend) / m.hist_avg_monthly_spend) * 100.0,
                2
            )
            ELSE 0.0
        END AS spend_trend_pct
    FROM monthly_window_metrics AS m
    CROSS JOIN params AS p
    WHERE m.month_start = p.last_month_start
),

final_features AS (
    -- 8. Union maestra desde raw_users + manejo coherente de nulos para usuarios inactivos
    SELECT
        u.user_id,
        u.segment,
        u.region,
        DATEDIFF('day', TRY_CAST(u.signup_date AS DATE), p.snapshot_date) AS tenure_days,
        DATEDIFF(
            'day',
            COALESCE(r.last_order_date, TRY_CAST(u.signup_date AS DATE)),
            p.snapshot_date
        ) AS recency_days,
        COALESCE(r.frequency_orders, 0) AS frequency_orders,
        COALESCE(r.monetary_total, 0.0) AS monetary_total,
        COALESCE(r.avg_order_value, 0.0) AS avg_order_value,
        COALESCE(r.avg_days_between_orders, 0.0) AS avg_days_between_orders,
        COALESCE(t.last_month_spend, 0.0) AS last_month_spend,
        COALESCE(t.prev_month_spend, 0.0) AS prev_month_spend,
        COALESCE(t.hist_avg_monthly_spend, 0.0) AS hist_avg_monthly_spend,
        COALESCE(t.spend_trend_delta, 0.0) AS spend_trend_delta,
        COALESCE(t.spend_trend_pct, 0.0) AS spend_trend_pct,
        CASE WHEN COALESCE(r.frequency_orders, 0) > 0 THEN 1 ELSE 0 END AS has_purchase_history,
        CASE WHEN COALESCE(t.last_month_spend, 0.0) > 0 THEN 1 ELSE 0 END AS is_active_last_month
    FROM raw_users AS u
    CROSS JOIN params AS p
    LEFT JOIN user_rfm_base AS r
        ON u.user_id = r.user_id
    LEFT JOIN user_trends AS t
        ON u.user_id = t.user_id
)

-- 9. Dataset final de entrenamiento enriquecido con ranking relativo (DENSE_RANK y NTILE)
SELECT
    user_id,
    segment,
    region,
    tenure_days,
    recency_days,
    frequency_orders,
    monetary_total,
    avg_order_value,
    avg_days_between_orders,
    last_month_spend,
    prev_month_spend,
    hist_avg_monthly_spend,
    spend_trend_delta,
    spend_trend_pct,
    has_purchase_history,
    is_active_last_month,
    DENSE_RANK() OVER (ORDER BY monetary_total DESC) AS monetary_rank,
    NTILE(4) OVER (ORDER BY monetary_total DESC, recency_days ASC) AS value_quartile,
    CASE
        WHEN has_purchase_history = 0 THEN 'Sin Compras'
        WHEN recency_days >= 60 AND spend_trend_delta < 0 THEN 'Alto Riesgo Churn'
        WHEN spend_trend_delta < -20 THEN 'En Desaceleracion'
        ELSE 'Saludable / Activo'
    END AS churn_risk_segment
FROM final_features
ORDER BY monetary_total DESC, user_id ASC;
