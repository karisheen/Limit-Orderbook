"""Read-only bridge from authorized immutable packets to public lane DTOs."""

from __future__ import annotations

from .evidence import read_records
from .observed_view import observed_flow_lane
from .policy import PermissionDenied, PermissionExpired
from .position_view import project_positions
from .risk_view import forced_lane, scenario_lane
from .view_model import lane

__all__ = ["observed_flow_lane", "position_lanes"]


def position_lanes(catalog, bundle, request, check):
    """Project independent rights scopes without poisoning unrelated lanes."""
    result: dict[str, dict] = {}
    domains = (
        (
            ("roster", "membership", "account", "mark"),
            ("cohort", "thresholds"),
            project_positions,
        ),
        (("forced",), ("forced",), forced_lane),
        (("scenario",), ("zones",), scenario_lane),
    )
    for kinds, ids, projector in domains:
        check()
        try:
            records = list(read_records(catalog, bundle, request, check, kinds=kinds))
            projected = projector(records, request, check)
            if isinstance(projected, dict):
                projected = (projected,)
            result.update((item["id"], item) for item in projected)
        except (PermissionDenied, PermissionExpired) as error:
            # Typed authorization failures only. Cancellation, corruption and
            # deadline failures propagate to the owning request boundary.
            reason = (
                "Source authorization expired"
                if isinstance(error, PermissionExpired)
                else "Source authorization unavailable"
            )
            for id in ids:
                result[id] = lane(
                    id,
                    {
                        "cohort": "Protocol cohort inventory",
                        "thresholds": "Source-reported cohort thresholds",
                        "forced": "Source-native forced reports",
                        "zones": "Hypothetical threshold scenarios",
                    }[id],
                    status="unavailable",
                    source="Scoped source authorization",
                    unit="unavailable",
                    formula="unavailable",
                    coverage="No authorized projection",
                    note=reason,
                    columns=[],
                    rows=[],
                    offset=request.offset,
                    limit=request.limit,
                )
    return [result[id] for id in ("cohort", "forced", "thresholds", "zones")]
