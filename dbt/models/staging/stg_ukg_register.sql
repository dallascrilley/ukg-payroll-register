with source as (
    select * from {{ source('raw_bridge', 'ukg_payroll_lines') }}
)
select
    line_key,
    ukg_employee_id,
    upper(pay_group) as pay_group,
    upper(earning_code) as earning_code,
    cast(hours as decimal(12, 2)) as paid_hours,
    cast(amount as decimal(12, 2)) as paid_amount,
    cast(effective_rate as decimal(12, 2)) as effective_rate,
    period_end,
    home_store_code,
    batch_id
from source
