-- Singular data quality test: store daily sales and worked hours must never be negative.

select
    store_day_key,
    net_sales,
    total_worked_hours,
    toast_labor_cost
from {{ ref('mart_store_labor_daily') }}
where net_sales < 0
   or total_worked_hours < 0
   or toast_labor_cost < 0
