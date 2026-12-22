-- Unity Catalog rules used by pipeline.py. Not run on Databricks yet.
-- The identity that runs the pipeline must be in propintel_admins and propintel_privacy.
-- Groups: propintel_admins see everything; propintel_region_<region id> see one region.
USE CATALOG IDENTIFIER(:catalog);
CREATE SCHEMA IF NOT EXISTS IDENTIFIER(:schema);
USE SCHEMA IDENTIFIER(:schema);

-- Row filter: a regional manager sees only the rows of their own region.
CREATE OR REPLACE FUNCTION region_filter(region_id STRING)
RETURNS BOOLEAN
RETURN is_account_group_member('propintel_admins')
    OR is_account_group_member(concat('propintel_region_', region_id));

-- Column mask: contact data, tokens and encrypted originals included, is hidden from everyone but the privacy group.
CREATE OR REPLACE FUNCTION contact_mask(value STRING)
RETURNS STRING
RETURN CASE WHEN is_account_group_member('propintel_privacy') THEN value ELSE '***' END;
