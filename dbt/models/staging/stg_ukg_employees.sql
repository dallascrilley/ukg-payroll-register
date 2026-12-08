with source as (
    select * from {{ source('raw_bridge', 'ukg_employees') }}
),
stores as (
    select store_code, store_name, concept_name, region
    from {{ source('raw_bridge', 'stores') }}
)
select
    s.ukg_employee_id,
    s.payroll_id,
    s.first_name,
    s.last_name,
    s.first_name || ' ' || s.last_name as full_name,
    lower(trim(s.email)) as email,
    s.home_store_code,
    st.store_name as home_store_name,
    st.concept_name as home_concept_name,
    st.region as home_region,
    s.job_code as ukg_job_code,
    cast(s.pay_rate as decimal(12, 2)) as pay_rate,
    upper(s.status) as employment_status,
    s.hire_date,
    s.termination_date,
    s.rehire_date,
    s.is_rehire,
    s.snapshot_period
from source s
left join stores st
    on s.home_store_code = st.store_code
