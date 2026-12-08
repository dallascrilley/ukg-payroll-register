with source as (
    select * from {{ source('raw_bridge', 'toast_daily_sales') }}
),
stores as (
    select store_code, store_name, concept_name, region, target_labor_pct
    from {{ source('raw_bridge', 'stores') }}
)
select
    s.sales_key,
    s.store_code,
    st.store_name,
    st.concept_name,
    st.region,
    cast(st.target_labor_pct as decimal(10, 2)) as target_labor_pct,
    s.business_date,
    s.period_end,
    upper(s.daypart) as daypart,
    cast(s.net_sales as decimal(12, 2)) as net_sales,
    cast(s.gross_sales as decimal(12, 2)) as gross_sales,
    s.check_count,
    s.guest_count,
    s.batch_id
from source s
inner join stores st
    on s.store_code = st.store_code
