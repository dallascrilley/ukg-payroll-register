with cw as (
    select * from {{ source('raw_bridge', 'employee_crosswalk') }}
),
ukg as (
    select * from {{ ref('stg_ukg_employees') }}
)
select
    cw.toast_employee_guid,
    cw.ukg_employee_id,
    ukg.full_name as ukg_full_name,
    ukg.home_store_code,
    ukg.home_concept_name,
    ukg.ukg_job_code,
    ukg.pay_rate as ukg_pay_rate,
    ukg.employment_status,
    ukg.termination_date,
    ukg.rehire_date,
    ukg.is_rehire,
    cw.observed_name,
    cw.observed_email,
    cw.observed_payroll_id,
    cw.observed_store_code,
    cw.match_method,
    cw.confidence_tier,
    cast(cw.confidence_score as decimal(6, 2)) as confidence_score,
    cw.status as crosswalk_status,
    cw.resolved_by,
    cw.notes
from cw
left join ukg
    on cw.ukg_employee_id = ukg.ukg_employee_id
