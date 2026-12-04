# PropIntel architecture

PropIntel connects property operations questions to reproducible PostgreSQL metrics over synthetic data.

```mermaid
flowchart LR
    Seed[Synthetic data generator] --> Data[(PostgreSQL facts and dimensions)]
    Data --> Views[Read-only metric views]
    UI[Dashboard and question workspace] --> API[FastAPI]
    API --> Tools[Four typed metric tools]
    Tools --> Views
    Tools --> Evidence[Validated evidence]
    Evidence --> UI
    API --> Traces[(Session-scoped traces)]
    Recorded[Recorded evaluations] --> API
```

The dashboard sends a reporting date and optional region and property filters to the same metric tools used by the question endpoint. Parameterized queries run through a read-only database role. A separate role appends session-scoped traces. Responses carry metric values, units, filters, and stable evidence IDs. Missing snapshots remain visible as unknown.

When a model is configured for local use, the question endpoint validates tool requests and checks each numerical claim against returned evidence. The public demonstration pairs an SQL dashboard with recorded questions. The recordings identify their run and the separate miniature evaluation fixture.

## Metrics

| Metric | Rule |
| --- | --- |
| Occupancy | Occupied rentable units divided by rentable units |
| Delinquency | Unpaid amounts due on the reporting date after posted payments and credits |
| Renewals | Renewed leases among eligible, noncancelled expirations in the requested forward window |
| Make-ready | Vacant units with open work and their average time since vacancy. Completed cycles are reported separately. |

Rates use a null result when the denominator is zero. The [data dictionary](docs/data-dictionary.md) defines table grain and fixture setup.

## Repository map

| Path | Contents |
| --- | --- |
| `app/` | API, metric tools, evidence validation, and browser interface |
| `data/`, `sql/` | Synthetic data, schema, roles, and read-only views |
| `eval/` | Question set, expected answers, scoring and evidence checks |
| `tests/` | Database, application, safety and dashboard tests |
| `.github/workflows/` | Deterministic tests and protected evaluation checks |
