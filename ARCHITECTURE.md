# PropIntel architecture

PropIntel turns property operations questions into reproducible PostgreSQL metrics over synthetic data.

```mermaid
flowchart LR
    Gen[Synthetic data generator] --> Facts[(Facts and dimensions)]
    Facts --> Views[Read-only views at property x month grain]
    Views --> Analytics[Analytics functions]
    Analytics --> API[FastAPI]
    API --> UI[Browser]
    API --> Traces[(Session-scoped traces)]
```

All data access goes through `app/analytics.py`. Each function validates its arguments, checks ids against the catalog, binds every value as a parameter and builds SQL only from the column names in the metric registry. Queries run through a read-only database role. A separate role appends session-scoped traces.

Every result holds its rows, the definitions of the metrics used, the dataset identity and an evidence id. The evidence id is a hash of the function name, the validated arguments, the dataset and the rows, so the same question on the same data always gives the same id.

## Metrics

The metric registry defines each metric's id, label, unit (percent, dollars, count or days), direction, definition, numerator and denominator. The view `analytics.property_month` holds additive components for each community and month, so any roll-up is `sum(numerator) / sum(denominator)`. Examples:

| Metric | Rule |
| --- | --- |
| Occupancy | Occupied units, including units on notice, divided by rentable units |
| Delinquency | Unpaid resident balance at month end divided by rent charged that month |
| Renewal conversion | Renewals divided by expiring leases whose outcome is known |
| Average turn time | Days from move-out to ready, summed, divided by make-readies completed |

Rates are empty when the denominator is zero. The [data dictionary](docs/data-dictionary.md) lists the tables and views.

## Repository map

| Path | Contents |
| --- | --- |
| `app/` | API, analytics functions, trace storage |
| `data/`, `sql/` | Synthetic data generator, loader, schema, roles and read-only views |
| `tests/` | Generator, data realism, analytics, API and permission tests |
| `.github/workflows/` | Test workflow |
