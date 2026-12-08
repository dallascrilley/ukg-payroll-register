-- Singular reconciliation test: no UKG paid payroll lines, hours, or dollars may be
-- lost between stg_ukg_register and mart_store_labor_daily.

with stg_totals as (
    select
        count(*) as line_count,
        round(coalesce(sum(paid_hours), 0.00), 2) as total_hours,
        round(coalesce(sum(paid_amount), 0.00), 2) as total_amount
    from {{ ref('stg_ukg_register') }}
),
mart_totals as (
    select
        coalesce(sum(ukg_paid_line_count), 0) as line_count,
        round(coalesce(sum(ukg_paid_hours), 0.00), 2) as total_hours,
        round(coalesce(sum(ukg_paid_amount), 0.00), 2) as total_amount
    from {{ ref('mart_store_labor_daily') }}
)
select
    s.line_count as stg_line_count,
    m.line_count as mart_line_count,
    s.total_hours as stg_hours,
    m.total_hours as mart_hours,
    s.total_amount as stg_amount,
    m.total_amount as mart_amount
from stg_totals s
cross join mart_totals m
where s.line_count <> m.line_count
   or abs(s.total_hours - m.total_hours) > 0.005
   or abs(s.total_amount - m.total_amount) > 0.005
