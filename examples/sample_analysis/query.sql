-- Builds data/daily_returns.csv. Fictional schema for the demo; the table does not exist.
SELECT
  DATE(due_at) AS day,
  branch_code AS branch,
  COUNT(*) AS items_due,
  COUNTIF(returned_at <= due_at) AS returned_on_time,
  SUM(IF(returned_at <= due_at, 1, 0)) / SUM(1) AS on_time_rate
FROM `demo-library.circulation.loan_items`
WHERE DATE(due_at) BETWEEN '2025-10-06' AND '2025-10-26'
GROUP BY day, branch
