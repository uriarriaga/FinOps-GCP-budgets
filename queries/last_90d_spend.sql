-- Net spend per GCP project over the last 90 days from the detailed
-- Cloud Billing Export table in BigQuery.
--
-- Replace __TABLE_ID__ with your full export table name, for example:
--   my-billing-project.billing_export.gcp_billing_export_resource_v1_012345_6789AB_CDEF01
--
-- Credits are summed with cost to compute net spend (matching the Billing
-- Budgets API when credit_types_treatment = "INCLUDE_ALL_CREDITS").

SELECT
  project.id AS project_id,
  project.number AS project_number,
  project.name AS project_name,
  currency,
  ROUND(
    SUM(cost) + SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0)),
    2
  ) AS total_net_cost
FROM `__TABLE_ID__`
WHERE
  usage_start_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 90 DAY)
  AND project.id IS NOT NULL
  AND project.number IS NOT NULL
GROUP BY
  project_id,
  project_number,
  project_name,
  currency
ORDER BY
  total_net_cost DESC,
  project_id ASC;
