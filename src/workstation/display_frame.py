"""Opt-in, frame-local reference packing for display-only live snapshots."""


def pack_frame(frame: dict) -> dict:
    """Project a completed JSON-safe v1 frame without changing its DTO objects.

    Only immutable analytics provenance is interned, by object identity rather
    than equality. The table and index lookup belong to this call alone.
    """
    table: list[dict] = []
    indices: dict[int, int] = {}
    result = {**frame, "reference_table": table}
    analytics = frame.get("analytics")
    if analytics is None:
        return result

    def reference(value: dict) -> int:
        identity = id(value)
        index = indices.get(identity)
        if index is None:
            index = len(table)
            indices[identity] = index
            table.append(value)
        return index

    projected_analytics = None
    for collection, object_fields, array_fields in (
        (
            "metrics",
            ("asof", "quality", "trade_evidence"),
            ("references", "trade_references"),
        ),
        ("display_evidence", (), ("references",)),
    ):
        rows = analytics.get(collection)
        if not rows:
            continue
        projected_rows = None
        for position, row in enumerate(rows):
            projected_row = None
            for field in object_fields:
                value = row.get(field)
                if isinstance(value, dict):
                    if projected_row is None:
                        projected_row = row.copy()
                    projected_row[field] = reference(value)
            for field in array_fields:
                values = row.get(field)
                if values:
                    if projected_row is None:
                        projected_row = row.copy()
                    projected_row[field] = [reference(value) for value in values]
            if projected_row is not None:
                if projected_rows is None:
                    projected_rows = rows.copy()
                projected_rows[position] = projected_row
        if projected_rows is not None:
            if projected_analytics is None:
                projected_analytics = analytics.copy()
            projected_analytics[collection] = projected_rows
    if projected_analytics is not None:
        result["analytics"] = projected_analytics
    return result
