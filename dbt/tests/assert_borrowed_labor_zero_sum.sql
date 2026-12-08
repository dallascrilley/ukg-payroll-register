-- Singular reconciliation test: total borrowed-labor reallocations must net to $0.00
-- both per pay period and across the entire enterprise.

with per_period as (
    select
        cast(period_end as varchar) as scope,
        round(sum(signed_amount), 2) as net_amount,
        round(sum(signed_hours), 2) as net_hours
    from {{ ref('int_borrowed_labor_allocations') }}
    group by 1
),
overall as (
    select
        'OVERALL' as scope,
        round(coalesce(sum(signed_amount), 0.00), 2) as net_amount,
        round(coalesce(sum(signed_hours), 0.00), 2) as net_hours
    from {{ ref('int_borrowed_labor_allocations') }}
),
combined as (
    select * from per_period
    union all
    select * from overall
)
select *
from combined
where abs(net_amount) > 0.005
   or abs(net_hours) > 0.005
