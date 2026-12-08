with allocs as (
    select * from {{ source('raw_bridge', 'borrowed_labor_allocations') }}
),
stores as (
    select store_code, store_name, concept_name, region
    from {{ source('raw_bridge', 'stores') }}
),
ukg as (
    select ukg_employee_id, full_name
    from {{ ref('stg_ukg_employees') }}
)
select
    a.allocation_id,
    a.journal_group_id,
    a.period_end,
    a.business_date,
    a.ukg_employee_id,
    ukg.full_name as employee_name,
    a.home_store_code,
    home_st.concept_name as home_concept_name,
    a.work_store_code,
    work_st.concept_name as work_concept_name,
    case
        when home_st.concept_name <> work_st.concept_name then true
        else false
    end as is_cross_concept_transfer,
    a.entry_side,
    a.store_code,
    leg_st.store_name,
    leg_st.concept_name,
    cast(a.signed_hours as decimal(12, 2)) as signed_hours,
    cast(a.signed_amount as decimal(12, 2)) as signed_amount,
    cast(a.rate_used as decimal(12, 2)) as rate_used
from allocs a
inner join stores leg_st
    on a.store_code = leg_st.store_code
inner join stores home_st
    on a.home_store_code = home_st.store_code
inner join stores work_st
    on a.work_store_code = work_st.store_code
left join ukg
    on a.ukg_employee_id = ukg.ukg_employee_id
