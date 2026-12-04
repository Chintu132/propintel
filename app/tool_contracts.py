
from app.schemas import MetricFilters, RenewalFilters

TOOL_TYPES = {
    "get_occupancy": (MetricFilters, "Occupied rentable units and occupancy percentage at a snapshot."),
    "get_delinquency": (MetricFilters, "Due and unpaid charges and amounts in USD cents at a snapshot."),
    "get_renewals": (RenewalFilters, "Eligible and renewed leases expiring in the next window_days."),
    "get_make_ready": (MetricFilters, "Open vacant units and open or completed vacancy days at a snapshot."),
}

SCOPE = (
    "property_id identifies one property. region identifies a grouping of properties "
    "and goes only in region, never property_id. Use lowercase IDs from the question. "
    "Keep both filters for an explicit intersection. Leave scope empty only for an explicit portfolio request."
)

def tool_definitions():
    return [
        {"type": "function", "function": {
            "name": name, "description": f"{description} {SCOPE}", "parameters": filters.model_json_schema(),
        }}
        for name, (filters, description) in TOOL_TYPES.items()
    ]
