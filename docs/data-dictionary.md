
# Synthetic data dictionary

The demo covers January 1 through June 30, 2026, with 24 fictional communities,
three regions and distinct community and unit codes. Dates are calendar dates.
The data models familiar property operations concepts using an original schema.
All currency fields are integer USD cents.

| Relation | Grain and key | Rules |
| --- | --- | --- |
| dim_property | One community per property ID | Name is unique. Region groups communities. |
| dim_unit | One unit ID | Unit number is unique within a community. |
| dim_lease | One lease ID | Unit and start date are unique. End follows start. |
| property_snapshot | One observed community and date | Missing coverage is unknown. Zero counts use an observed date. |
| fact_unit_status_daily | One unit and date | References the correct community snapshot. Vacant units carry a vacancy start. Nonrentable units are excluded from occupancy. |
| receivable_charge | One periodic charge per lease and post date | Due date follows or equals posting. Amount is positive. |
| receivable_application | One payment or credit ID per charge | Multiple partial payments and credits are supported. |
| fact_receivable_snapshot | One due charge and observed date | Joins applications through the as-of date. Balance is floored at zero. Settlement and future-due treatment remain distinct. |
| fact_lease_expiry | One lease | Renewal or cancellation is effective from its decision date. Lease expiration comes from the lease dimension. |
| fact_make_ready | One work order | Multiple orders can refer to the same unit and vacancy cycle. Open and completion dates follow vacancy. |
| dataset | One identity marker | Demo and hand-calculated miniature datasets use separate databases. |

Initialize or repeat the demo with `python -m data.seed --reset-demo`. The
seed replaces only the synthetic analytics rows in one transaction and
refuses to overwrite a different fixture identity. For the separate miniature
database use a different Compose project and host port, then run
`python -m data.seed --reset-mini` with that port. For example, PowerShell:

```powershell
$env:PROPINTEL_DB_PORT = '55433'
docker compose -p propintel-eval up -d --wait db
python -m data.seed --reset-mini
```

See the [independent worksheet](../tests/fixtures/mini-expected.md) for the
fixed answers and why the edge records matter.

## Metric semantics

Each call requires an explicit calendar date and accepts a property ID and
region as intersecting filters. A scope is unknown when no property matches
or any matching property lacks a snapshot. Only an observed scope can
produce zero counts. Evidence IDs are stable for identical result context,
filters, units and values.

- Occupancy divides the total occupied rentable units by all rentable units.
- Delinquency reports due and unpaid counts and cents. Only applications
  posted through the reporting date reduce the due balance.
- Renewals count leases already started that expire after the reporting
  date through the inclusive window end. Decisions after the reporting date
  have no effect. An effective cancellation removes the lease.
- Make-ready counts open vacant units once per current vacancy. Mean open
  age starts at vacancy. Completed cycles are counted separately through
  the reporting date, ending at the last order closure in the cycle.
