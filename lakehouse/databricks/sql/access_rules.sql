-- Unity Catalog rules used by pipeline.py. Who may see what is a table, because Free Edition has no account groups.
-- Roles: 'admin' sees every region, 'region:<region id>' sees one region, 'privacy' sees contact tokens.
-- Anyone who can write to access_roles can give themselves access, so only its owner should be able to.
USE CATALOG IDENTIFIER(:catalog);
CREATE SCHEMA IF NOT EXISTS IDENTIFIER(:schema);
USE SCHEMA IDENTIFIER(:schema);

CREATE TABLE IF NOT EXISTS access_roles (user_name STRING, role STRING);

-- Whoever runs the pipeline needs both roles. Without them it would read filtered rows and masked tokens.
MERGE INTO access_roles t
USING (SELECT session_user() AS user_name, explode(array('admin', 'privacy')) AS role) s
ON t.user_name = s.user_name AND t.role = s.role
WHEN NOT MATCHED THEN INSERT (user_name, role) VALUES (s.user_name, s.role);

-- Row filter: a regional manager sees only the rows of their own region.
CREATE OR REPLACE FUNCTION region_filter(region_id STRING)
RETURNS BOOLEAN
RETURN EXISTS (SELECT 1 FROM access_roles a WHERE a.user_name = session_user() AND a.role = 'admin')
    OR EXISTS (SELECT 1 FROM access_roles a WHERE a.user_name = session_user() AND a.role = concat('region:', region_filter.region_id));

-- Column mask: contact data, tokens and encrypted originals included, is hidden from everyone but the privacy role.
CREATE OR REPLACE FUNCTION contact_mask(value STRING)
RETURNS STRING
RETURN CASE WHEN EXISTS (SELECT 1 FROM access_roles a WHERE a.user_name = session_user() AND a.role = 'privacy')
            THEN contact_mask.value ELSE '***' END;
