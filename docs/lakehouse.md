# Multi-system lakehouse

Large operators often run several property management systems at once, each with its own names, codes and habits. `lakehouse/` shows how feeds from three such systems and one CRM can land in a single trusted Gold layer. It uses PySpark and Delta Lake, has its own Docker image, and the web app does not depend on it.

Everything is synthetic. The three systems and their formats are invented for this project and do not copy any real vendor.

## Run it

```
docker compose -f compose.yml -f lakehouse/compose.yml run --rm lakehouse
```

This starts PostgreSQL, loads the demo data, writes the feeds, runs the pipeline in Spark and runs every check described below. To look around instead:

```
docker compose -f compose.yml -f lakehouse/compose.yml run --rm lakehouse sh -c "python -m data.seed --reset-demo && python -m lakehouse.feeds --out /tmp/landing && python -m lakehouse.pipeline --landing /tmp/landing --out /tmp/warehouse && python -m lakehouse.reconcile --out /tmp/warehouse"
```

## The feeds

`lakehouse/feeds.py` rewrites the app's own synthetic portfolio in four shapes. Each of the 24 communities belongs to one property system.

| Feed | Shape | What makes it awkward |
| --- | --- | --- |
| `pms_alpha` | Full CSV snapshot at each month end | US dates, "1,234.00" amounts, no delete flag: a removed record is simply missing next time |
| `pms_beta` | JSON change events | Insert, update and delete with a sequence number; events arrive late and out of order |
| `pms_gamma` | Paged JSON | Numeric status codes, "31 Jan 2025" dates, money in cents, a revision number per record |
| `crm` | CSV of prospects and visits | The community is a name someone typed |

The snapshots are month-end nights only (18 of them), not every night, to keep the demo small.

Faults are planted with a fixed seed: duplicate files, a replayed batch, late events, new columns mid-year, bad values, unknown codes, orphan keys, records entered by mistake and removed later, unknown community names, and contact details typed into a free field. `manifest.json` lists each one with the expected result, and the tests check them all.

## Layers

**Bronze** (`bronze/records`) holds every raw record, with contact details already replaced, plus its source, file, file hash, batch id and load time. It is append-only. A file is recognised by its content, so loading it twice adds nothing, even under another name. Text that can't be parsed is kept only as a hash and a length, since it could contain a contact.

**Silver** has one common table per subject (property, unit, lease, unit month, ledger month, make-ready, work order, lead, visit).

- Every version of a record goes to a version log. The current table is updated with a Delta `MERGE` that works from the whole log and keeps the version with the highest sequence number, so a late event can't overwrite a newer one, and a deleted record can't come back.
- If two versions share a key and sequence number but say different things, one is used and the other goes to quarantine as `conflicting_version`. A delete wins over an update.
- When a mapping changes, the rows it covers are read again from Bronze, so a corrected code releases rows that were held back. If the change makes an accepted row invalid, its values leave Silver and Gold too.
- For snapshot feeds, a key that is missing from the next snapshot is treated as deleted. A row whose values can't be used still counts as present, as long as its key can be read. An export with a header and no rows can't be told from a missing one, so it removes nothing.
- `silver/lease_history` is a type 2 dimension: one row per real change, with valid-from and valid-to. It is rebuilt from the version log, so a late event lands in the right place.
- `silver/quarantine` holds rows that can't be used, with reason codes such as `bad_value:monthly_rent`, `unknown_code:status` or `orphan_key:unit`. Status `corrected` means a good version arrived later. Orphans are checked after each load, so a row that arrives before its parent is released once the parent turns up.
- `silver/record_outcomes` gives every Bronze record exactly one outcome: applied, superseded, duplicate, quarantined or orphan. Nothing is dropped silently.
- `silver/schema_drift` lists fields that no mapping mentions, and the file they first appeared in.

**Gold** has fact and dimension tables, `property_month` with the same grain and columns as `analytics.property_month` in PostgreSQL, and `leasing_month` with leads, visits and signed leases.

## Adding a source

Each source is described by one file in `lakehouse/mappings/`. It names the file shape, the sequence field, the date and money formats, the contact fields, the community codes, and which raw field fills each common column:

```yaml
status: {from: state, codes: {LIVED: occupied, LEAVING: occupied_notice}}
monthly_rent: rent_amount
```

A new system that sends CSV, JSON events or paged JSON needs a mapping and no pipeline code. `lakehouse/tests/fourth_pms.yml` proves it with a small fourth system. A system with a different file shape would also need a reader in `lakehouse/parse.py`.

## Contact details

The feeds carry obviously fake names, emails and phone numbers so that the handling can be tested.

- Contact fields are replaced by keyed HMAC tokens while a file is being read, before Bronze is written. The same email gives the same token in every feed, so a prospect can be linked to a lease without either value.
- The originals go to one table, `restricted/contacts`, encrypted with a second key. Both keys come from the environment.
- A field that no mapping mentions is encrypted in the same way, because nobody has said what it holds. If a mapping for it is added later, the rows loaded before stay in quarantine as `sealed_value`, and a token is never used as data. To bring them in, load the raw files again into a new output folder.
- Emails and phone numbers with separators are also masked inside mapped fields. A name, or a phone number typed as plain digits, in a mapped field that isn't listed as a contact is not detected.
- A mapping that fills a token column from a field not listed as a contact is refused.
- Gold holds no contact values and no tokens. Tests scan every Gold, Silver and Bronze table, the pipeline's output and the PostgreSQL tables.

The raw feed files themselves still contain the contact values. In a real setup the landing area needs the same access rules as the encrypted table, and a short retention period.

## Results

Every number here comes from the test run in the `lakehouse` CI job.

- Gold `property_month` equals the PostgreSQL view exactly: 24 communities, 18 months and 35 additive columns, which is 15,120 values with no difference. Money is compared to the cent.
- Loading everything twice, or loading a three-community slice in three different shuffled orders, gives identical Gold tables.
- All 63 planted faults end as the manifest says, and the quarantine counts match it.
- No contact value is found in Gold, Silver, Bronze or the log of a full run.

The feeds are made from the same synthetic data as the app, so the match shows that the pipeline undoes the differences between the systems. It says nothing about how messy a real feed would be.

## Local and Databricks

| | Local (Docker) | Databricks bundle |
| --- | --- | --- |
| Status | Runs in CI on every pull request | Run by hand on Free Edition on Dec 23, 2026 (UTC); CI runs its table functions in local Spark |
| Reading files | Batch, skips a file whose content was seen before | Auto Loader; a copied file is loaded and its records are marked as duplicates |
| Parsing, tokens, mapping, Silver rules, Gold SQL | `lakehouse/*.py` | The same modules |
| Current tables | Delta `MERGE` | Materialized views over the version log |
| Access rules | None | Roles in a table, row filter by region, column mask on contact tokens and originals |

`lakehouse/databricks/` holds the bundle: a serverless Lakeflow pipeline, a job, and the row filter and mask functions. One command signs in, copies the generated feeds to a volume, stores two random keys, deploys the bundle, runs it and tests the access rules. It needs the [Databricks CLI](https://docs.databricks.com/aws/en/dev-tools/cli/install):

```
python scripts/databricks_run.py --host https://<workspace>.cloud.databricks.com --out databricks-out
PROPINTEL_READER_DSN=<dsn> python scripts/databricks_run.py --compare --out databricks-out
```

What the run on Free Edition showed:

- 315 files gave 438,689 Bronze records. The pipeline update took about two minutes, and the whole command took six.
- Gold `property_month` equals the PostgreSQL view on all 15,120 values.
- The record outcomes and the leasing totals are the same as from the same code in local Spark: 240,730 applied, 186,986 superseded, 10,934 duplicate, 30 quarantined and 9 orphans.
- With the region role for Lakeshore, a query on Gold returned only Lakeshore's 144 of 432 rows. With no role it returned none. Without the privacy role, all 6,263 lead email tokens read as `***`.

Three things had to change before it ran. The upload settings also hid the bundle's own `sql` folder. A pipeline's `spark.sql` takes no DataFrame arguments, so the Gold queries read named views there. Free Edition has no account console, so roles are rows in `access_roles` instead of account groups.

What this does not show: a second load with new files, several users (one user's roles were changed for the test), a schedule, larger data or cost.
