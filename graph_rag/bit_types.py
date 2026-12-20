"""Bit type display helpers — resolve codes to BitName / Description / BitType."""

# Prefer human-readable fields; fall back to code only when lookup is missing.
BIT_TYPE_DISPLAY = (
    "coalesce("
    "b.bitName, b.BitName, b.bitType, b.BitType, "
    "t.bitName, t.BitName, t.description, t.Description, "
    "t.bitType, t.BitType, "
    "b.BitTypeCode"
    ")"
)

BIT_TYPE_OPTIONAL_MATCH = "OPTIONAL MATCH (t:BitType {code: b.BitTypeCode})"


def pick_csv_field(row, *names: str) -> str:
    for name in names:
        value = row.get(name)
        if value is not None and str(value).strip() and str(value).strip().lower() != "nan":
            return str(value).strip()
    return ""


def bit_type_from_row(row: dict) -> str | None:
    """Best display label from a query row dict."""
    for key in (
        "bitType",
        "bitName",
        "BitName",
        "description",
        "Description",
        "BitType",
        "BitTypeCode",
    ):
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None
