with source as (
    select * from {{ source('raw_bridge', 'toast_punches') }}
),
job_cw as (
    select toast_job_code, ukg_job_code, department, is_mapped
    from {{ source('raw_bridge', 'job_code_crosswalk') }}
)
select
    p.toast_punch_id,
    p.toast_employee_guid,
    p.payroll_id,
    p.employee_name,
    lower(trim(p.employee_email)) as employee_email,
    p.work_store_code,
    p.toast_job_code,
    j.ukg_job_code,
    coalesce(j.department, 'UNMAPPED') as department,
    coalesce(j.is_mapped, false) as is_job_mapped,
    p.business_date,
    p.period_end,
    p.in_time,
    p.out_time,
    cast(p.regular_hours as decimal(12, 2)) as regular_hours,
    cast(p.overtime_hours as decimal(12, 2)) as overtime_hours,
    cast(p.regular_hours + p.overtime_hours as decimal(12, 2)) as total_worked_hours,
    cast(p.hourly_rate as decimal(12, 2)) as hourly_rate,
    cast(
        round((p.regular_hours * p.hourly_rate) + (p.overtime_hours * p.hourly_rate * 1.5), 2)
        as decimal(12, 2)
    ) as toast_labor_cost,
    cast(p.declared_tips as decimal(12, 2)) as declared_tips,
    p.batch_id
from source p
left join job_cw j
    on p.toast_job_code = j.toast_job_code
