with exc as (
    select * from {{ source('raw_bridge', 'reconciliation_exceptions') }}
),
stores as (
    select store_code, store_name, region
    from {{ source('raw_bridge', 'stores') }}
),
emp as (
    select ukg_employee_id, full_name, employment_status
    from {{ ref('stg_ukg_employees') }}
),
cw as (
    select toast_employee_guid, confidence_tier, match_method
    from {{ ref('int_employee_crosswalk') }}
)
select
    e.exception_id,
    e.period_end,
    e.store_code,
    st.store_name,
    e.concept_name,
    st.region,
    e.category,
    e.severity,
    case e.severity
        when 'CRITICAL' then 1
        when 'HIGH' then 2
        when 'MEDIUM' then 3
        else 4
    end as severity_rank,
    e.status,
    e.ukg_employee_id,
    emp.full_name as ukg_employee_name,
    emp.employment_status,
    e.toast_employee_guid,
    cw.confidence_tier as crosswalk_confidence_tier,
    cw.match_method as crosswalk_match_method,
    e.toast_punch_id,
    cast(e.metric_variance as decimal(12, 2)) as metric_variance,
    cast(e.dollar_impact as decimal(12, 2)) as dollar_impact,
    e.summary
from exc e
left join stores st
    on e.store_code = st.store_code
left join emp
    on e.ukg_employee_id = emp.ukg_employee_id
left join cw
    on e.toast_employee_guid = cw.toast_employee_guid
