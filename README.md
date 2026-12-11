# Ingeniería de Features para Predicción de Churn con SQL Analítico Avanzado

## Objetivo Operativo
Transformar registros transaccionales crudos de e-commerce (`raw_users` y `raw_orders`) en una tabla analítica de entrenamiento a nivel usuario (1 fila por cliente) mediante **SQL analítico avanzado** (CTEs, agregaciones y funciones de ventana), lista para **entrenar modelos supervisados de predicción de abandono (Churn) y priorizar campañas de retención**.

## Hipótesis Analíticas (Enfoque Neutro)
- **H1:** Los usuarios con un incremento en `recency_days` acompañado de un `spend_trend_delta` negativo presentan mayor probabilidad de abandono en el siguiente ciclo comercial que los usuarios con tendencia estable o creciente.
- **H2:** Los clientes que desaceleran su cadencia de compra (`avg_days_between_orders`) y caen en `last_month_spend` respecto a su promedio histórico (`hist_avg_monthly_spend`) pueden detectarse antes de alcanzar una inactividad prolongada.

---

## Arquitectura del Repositorio

```text
ecommerce-sql-feature-engineering/
├── data/
│   ├── sample/
│   │   ├── users.csv                        # Maestro de 50 usuarios (6 arquetipos)
│   │   └── orders.csv                       # 418 pedidos con casos borde controlados
│   └── output/
│       └── .gitkeep                         # Destino local del Parquet generado (ignorado en Git)
├── sql/
│   ├── feature_engineering_churn.sql        # Consulta SQL principal (9 CTEs + RFM + Trend + Window Functions)
│   └── audit_filters.sql                    # Auditoría de exclusión de registros sesgados o inválidos
├── src/
│   ├── __init__.py
│   ├── config.py                            # Rutas, esquema esperado y segmentos de dominio
│   ├── pipeline.py                          # Ejecución DuckDB (:memory:), reglas de dominio y exportación Parquet
│   └── formatter.py                         # Renderizado tabular limpio para consola
├── tests/
│   ├── __init__.py
│   └── test_feature_engineering.py          # Suite pytest (matemática RFM/Trend, nulos, sesgos y entradas inválidas)
├── .gitignore                               # Excluye artefactos generados, *.duckdb, .pytest_cache y .venv/
├── main.py                                  # Orquestador del flujo completo
├── README.md                                # Documentación de lógica de negocio, muestra de salida y ejecución
└── requirements.txt                         # Dependencias mínimas (duckdb, pytest)
```

---

## Diccionario de Features y Relación con Predicción de Churn

La consulta principal (`sql/feature_engineering_churn.sql`) estructura el cálculo en **9 CTEs secuenciales** produciendo 19 columnas por usuario:

### 1. Métricas Clásicas de Comportamiento (RFM)
| Feature | Lógica SQL | Utilidad para el Modelo de Churn |
| :--- | :--- | :--- |
| `recency_days` | `DATEDIFF('day', COALESCE(last_order_date, signup_date), snapshot_date)` | Principal predictor de abandono: a mayor cantidad de días desde la última compra, mayor probabilidad de pérdida del cliente. |
| `frequency_orders` | `COALESCE(COUNT(DISTINCT order_id), 0)` | Mide el hábito de compra. Clientes con baja frecuencia tienen menor barrera de salida frente a la competencia. |
| `monetary_total` | `COALESCE(SUM(order_amount), 0.0)` | Cuantifica el valor histórico del cliente para priorizar acciones de retención sobre cuentas de alto impacto económico. |
| `avg_order_value` | `COALESCE(AVG(order_amount), 0.0)` | Distingue compradores de tickets altos y esporádicos frente a compradores frecuentes de bajo ticket. |

### 2. Tendencia, Cadencia y Posición Relativa (Funciones de Ventana)
| Feature | Función de Ventana Aplicada | Utilidad para el Modelo de Churn |
| :--- | :--- | :--- |
| `hist_avg_monthly_spend` | `AVG(monthly_spend) OVER (PARTITION BY user_id ORDER BY month_start ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)` | Establece la línea base histórica mensual del usuario **sin contaminarla con el último mes**, acotada a meses posteriores a su fecha de registro. |
| `prev_month_spend` | `LAG(monthly_spend, 1, 0.0) OVER (PARTITION BY user_id ORDER BY month_start)` | Permite comparar el rendimiento del mes cerrado contra el mes inmediatamente anterior. |
| `spend_trend_delta` | `last_month_spend - hist_avg_monthly_spend` | **Alerta temprana de churn:** un delta fuertemente negativo detecta caída de consumo incluso antes de que `recency_days` se dispare. |
| `spend_trend_pct` | `((last_month_spend - hist_avg_monthly_spend) / hist_avg_monthly_spend) * 100` | Normaliza la caída relativa entre clientes Enterprise y Consumer para algoritmos sensibles a escala. |
| `avg_days_between_orders` | `LAG(order_date) OVER (PARTITION BY user_id ORDER BY order_date, order_id)` | Mide la cadencia natural de recompra del cliente; superar ese intervalo histórico señala enfriamiento real. |
| `monetary_rank` / `value_quartile` | `DENSE_RANK() OVER (...)` y `NTILE(4) OVER (...)` | Posiciona a cada cliente dentro de la cartera (Cuartil 1 = Top 25 % VIP) para estrategias de retención diferenciadas. |

*(Adicionalmente, la CTE `order_sequence` utiliza `SUM(order_amount) OVER (PARTITION BY user_id ORDER BY order_date, order_id)` para construir la curva de gasto acumulado transaccional).*

### 3. Variables de Control e Indicadores de Actividad
| Feature | Lógica SQL | Propósito Analítico |
| :--- | :--- | :--- |
| `tenure_days` | `DATEDIFF('day', signup_date, snapshot_date)` | Controla la antigüedad de la cuenta para diferenciar usuarios nuevos de clientes consolidados. |
| `has_purchase_history` | `1` si `frequency_orders > 0`, `0` en caso contrario | Permite al modelo diferenciar usuarios que nunca convirtieron de compradores históricos inactivos. |
| `is_active_last_month` | `1` si `last_month_spend > 0`, `0` en caso contrario | Señal binaria directa de retención en el último período cerrado. |
| `churn_risk_segment` | Regla de negocio combinando historial, `recency_days` y `spend_trend_delta` | Etiqueta descriptiva interpretable para monitoreo operativo (`Saludable / Activo`, `En Desaceleracion`, `Alto Riesgo Churn`, `Sin Compras`). |

---

## Decisiones Analíticas Críticas (Control de Sesgos, Nulos y Validación de Dominio)

1. **Prevención de sesgo en `Trend` por períodos incompletos:**
   - Se fija una fecha de corte determinística al cierre del último mes calendario completo (`snapshot_date = DATE '2026-11-30'`) y una ventana uniforme de 12 meses (`2025-12-01` a `2026-11-30`).
   - Se excluyen pedidos del mes en curso incompleto (`> 2026-11-30`), pedidos fuera de ventana (`< 2025-12-01`), pedidos `cancelled`/`refunded` y montos nulos o no positivos.
2. **Grilla usuario × mes respetando fecha de alta:**
   - Al construir `user_month_grid` con `cm.month_start >= DATE_TRUNC('month', signup_date)`, los usuarios recientes no son penalizados con meses de gasto `$0` anteriores a su registro.
3. **Tratamiento coherente de nulos (`LEFT JOIN` + `COALESCE`):**
   - La consulta parte de `raw_users` mediante `LEFT JOIN` para preservar a todos los usuarios sin compras.
   - Todas las métricas monetarias, de conteo y tendencia reemplazan `NULL` por `0` / `0.0`.
   - **Decisión clave sobre `recency_days`:** No se imputa `0` a usuarios sin compras (porque `0` significaría "compró hoy"). Se calcula los días desde `signup_date` acompañado del flag binario `has_purchase_history = 0`.
4. **Validación de reglas de dominio (`src/pipeline.py`):**
   - Antes de exportar el Parquet, `validate_domain_rules()` verifica esquema exacto, cardinalidad 1:1 contra `raw_users`, **0 celdas `NULL`**, ausencia de métricas negativas y consistencia entre `frequency_orders` y `has_purchase_history`.

---

## Instalación, Ejecución y Tests Automatizados

1. Clonar el repositorio:
```bash
git clone https://github.com/villegasivaniv-creator/ecommerce-sql-feature-engineering.git
cd ecommerce-sql-feature-engineering
```

2. Crear y activar el entorno virtual:
```bash
py -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux / macOS:
source .venv/bin/activate
```

3. Instalar dependencias:
```bash
python -m pip install -r requirements.txt
```

4. Ejecutar el pipeline SQL completo:
```bash
python main.py
```

5. Ejecutar la suite de pruebas automatizadas (`pytest`):
```bash
python -m pytest -v
```

---

## Resultados Reales, Muestra de Salida y Validación (`pytest`)

### 1. Auditoría de Filtros Temporales y Calidad (`sql/audit_filters.sql`)
| Métrica de Auditoría | Cantidad | Impacto Analítico |
| :--- | :---: | :--- |
| Pedidos crudos totales (`raw_orders`) | **418** | Universo de entrada antes de depuración. |
| Pedidos válidos en ventana de 12 meses | **390** | Base limpia utilizada para RFM y `Trend`. |
| Excluidos por estado (`cancelled` / `refunded`) | **9** | Evita inflar `monetary_total` y `frequency_orders`. |
| Excluidos por mes parcial (`> 2026-11-30`) | **10** | Evita sesgo artificial negativo en `spend_trend_delta`. |
| Excluidos fuera de ventana (`< 2025-12-01`) | **6** | Mantiene comparabilidad estricta en 12 meses cerrados. |
| Excluidos por monto `NULL` o inválido | **3** | Protege integridad de promedios y acumulados. |

### 2. Muestra Real de la Salida (`user_features_churn.parquet` - 2 ejemplos por segmento)
| `user_id` | `recency_days` | `frequency_orders` | `monetary_total` | `last_month_spend` | `hist_avg_monthly_spend` | `spend_trend_delta` | `monetary_rank` | `churn_risk_segment` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `U011` | 5 | 20 | 3130.01 | 739.00 | 217.36 | +521.64 | 1 | Saludable / Activo |
| `U009` | 16 | 18 | 3095.05 | 685.07 | 219.09 | +465.98 | 2 | Saludable / Activo |
| `U024` | 12 | 10 | 1844.17 | 54.35 | 162.71 | -108.36 | 13 | En Desaceleracion |
| `U026` | 18 | 10 | 1818.02 | 44.10 | 161.27 | -117.17 | 14 | En Desaceleracion |
| `U033` | 102 | 8 | 1148.59 | 0.00 | 104.42 | -104.42 | 20 | Alto Riesgo Churn |
| `U031` | 96 | 8 | 1124.05 | 0.00 | 102.19 | -102.19 | 21 | Alto Riesgo Churn |
| `U041` | 267 | 0 | 0.00 | 0.00 | 0.00 | 0.00 | 46 | Sin Compras |
| `U042` | 298 | 0 | 0.00 | 0.00 | 0.00 | 0.00 | 46 | Sin Compras |

### 3. Distribución de Cartera y Verificación Automatizada
- **Rendimiento:** `75.83 ms` en DuckDB 2.0.1 (`:memory:`) para generar **50 usuarios x 19 features** con **0 celdas `NULL`**.
- **Segmentación de Churn:** `Saludable / Activo` (**27**), `Alto Riesgo Churn` (**12**), `En Desaceleracion` (**6**) y `Sin Compras` (**5**).
- **Suite `pytest`:** `6 passed in 0.66s` (esquema, filtros de sesgo, cálculo exacto de RFM/Trend/nulos, roundtrip Parquet y rechazo de entradas inválidas).
