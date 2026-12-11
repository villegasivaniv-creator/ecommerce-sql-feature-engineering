from typing import Any


def format_table(columns: list[str], rows: list[tuple[Any, ...]], max_rows: int = 12) -> str:
    # Renderiza una tabla ASCII compacta sin dependencias externas.
    display_rows = rows[:max_rows]
    str_rows = [[str(v) if v is not None else "NULL" for v in row] for row in display_rows]
    widths = [
        max(len(col), *(len(r[idx]) for r in str_rows)) if str_rows else len(col)
        for idx, col in enumerate(columns)
    ]
    header = " | ".join(col.ljust(widths[i]) for i, col in enumerate(columns))
    sep = "-+-".join("-" * widths[i] for i in range(len(columns)))
    body = [
        " | ".join(row[i].ljust(widths[i]) for i in range(len(columns)))
        for row in str_rows
    ]
    lines = [header, sep, *body]
    if len(rows) > max_rows:
        lines.append(f"... ({len(rows) - max_rows} filas adicionales omitidas en vista previa)")
    return "\n".join(lines)
