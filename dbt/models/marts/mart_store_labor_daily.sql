with daily_sales as (
    select
        store_code,
        store_name,
        concept_name,
        region,
        target_labor_pct,
        business_date,
        period_end,
        cast(sum(net_sales) as decimal(12, 2)) as net_sales,
        cast(sum(gross_sales) as decimal(12, 2)) as gross_sales,
        sum(check_count) as check_count,
        sum(guest_count) as guest_count
    from {{ ref('stg_toast_sales') }}
    group by 1, 2, 3, 4, 5, 6, 7
),
daily_punches as (
    select
        work_store_code as store_code,
        business_date,
        count(*) as punch_count,
        cast(sum(regular_hours) as decimal(12, 2)) as regular_hours,
        cast(sum(overtime_hours) as decimal(12, 2)) as overtime_hours,
        cast(sum(total_worked_hours) as decimal(12, 2)) as total_worked_hours,
        cast(sum(toast_labor_cost) as decimal(12, 2)) as toast_labor_cost,
        cast(sum(declared_tips) as decimal(12, 2)) as declared_tips
    from {{ ref('stg_toast_punches') }}
    group by 1, 2
),
daily_borrowed as (
    select
        store_code,
        business_date,
        cast(sum(signed_hours) as decimal(12, 2)) as borrowed_labor_hours_net,
        cast(sum(signed_amount) as decimal(12, 2)) as borrowed_labor_amount_net
    from {{ ref('int_borrowed_labor_allocations') }}
    group by 1, 2
),
ukg_period_paid as (
    select
        home_store_code as store_code,
        period_end as business_date,
        count(*) as ukg_paid_line_count,
        cast(sum(paid_hours) as decimal(12, 2)) as ukg_paid_hours,
        cast(sum(paid_amount) as decimal(12, 2)) as ukg_paid_amount
    from {{ ref('stg_ukg_register') }}
    group by 1, 2
)
select
    s.store_code || '|' || cast(s.business_date as varchar) as store_day_key,
    s.store_code,
    s.store_name,
    s.concept_name,
    s.region,
    s.business_date,
    s.period_end,
    s.net_sales,
    s.gross_sales,
    s.check_count,
    s.guest_count,
    coalesce(p.punch_count, 0) as punch_count,
    cast(coalesce(p.regular_hours, 0.00) as decimal(12, 2)) as regular_hours,
    cast(coalesce(p.overtime_hours, 0.00) as decimal(12, 2)) as overtime_hours,
    cast(coalesce(p.total_worked_hours, 0.00) as decimal(12, 2)) as total_worked_hours,
    cast(coalesce(p.toast_labor_cost, 0.00) as decimal(12, 2)) as toast_labor_cost,
    cast(coalesce(p.declared_tips, 0.00) as decimal(12, 2)) as declared_tips,
    cast(coalesce(b.borrowed_labor_hours_net, 0.00) as decimal(12, 2)) as borrowed_labor_hours_net,
    cast(coalesce(b.borrowed_labor_amount_net, 0.00) as decimal(12, 2)) as borrowed_labor_amount_net,
    coalesce(u.ukg_paid_line_count, 0) as ukg_paid_line_count,
    cast(coalesce(u.ukg_paid_hours, 0.00) as decimal(12, 2)) as ukg_paid_hours,
    cast(coalesce(u.ukg_paid_amount, 0.00) as decimal(12, 2)) as ukg_paid_amount,
    s.target_labor_pct,
    cast(
        case
            when s.net_sales > 0 then round((coalesce(p.toast_labor_cost, 0.00) / s.net_sales) * 100.0, 2)
            else 0.00
        end as decimal(10, 2)
    ) as daily_labor_pct,
    cast(
        case
            when s.net_sales > 0 then round(((coalesce(p.toast_labor_cost, 0.00) / s.net_sales) * 100.0) - s.target_labor_pct, 2)
            else 0.00
        end as decimal(10, 2)
    ) as labor_pct_variance_to_target
from daily_sales s
left join daily_punches p
    on s.store_code = p.store_code
    and s.business_date = p.business_date
left join daily_borrowed b
    on s.store_code = b.store_code
    and s.business_date = b.business_date
left join ukg_period_paid u
    on s.store_code = u.store_code
    and s.business_date = u.business_date
