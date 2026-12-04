-- Preview of the answers on the scale database (read-only). Run on computewise_scale only.
-- days left (plan definition) for every team, lowest first
with left_ as (select group_id, sum(amount) filter (where scope_type='group' and type<>'spend') - coalesce(sum(-amount) filter (where type='spend'),0) money_left from ledger_entries where period='2026-12' group by 1),
r7 as (select group_id, sum(-amount)/7 r from ledger_entries where type='spend' and (created_at at time zone 'UTC')::date between '2026-11-28' and '2026-12-04' group by 1),
r21 as (select group_id, sum(-amount)/21 r from ledger_entries where type='spend' and (created_at at time zone 'UTC')::date between '2026-11-07' and '2026-11-27' group by 1),
rd as (select group_id, sum(-amount)/4 r from ledger_entries where type='spend' and period='2026-12' group by 1)
select g.name, u.name prof, round(l.money_left,2) left_usd, round(r7.r,2) rate7, round(l.money_left/nullif(r7.r,0),2) days_key, round(l.money_left/nullif(rd.r,0),2) days_tool, round(r7.r/nullif(r21.r,0),2) jump_x, round(r7.r-coalesce(r21.r,0),2) jump_usd
from groups g join professors p on p.id=g.professor_id join users u on u.id=p.user_id join left_ l on l.group_id=g.id left join r7 on r7.group_id=g.id left join r21 on r21.group_id=g.id left join rd on rd.group_id=g.id
order by l.money_left/nullif(r7.r,0) nulls last limit 12;
-- spend jumps: top by rule
with r7 as (select group_id, sum(-amount)/7 r from ledger_entries where type='spend' and (created_at at time zone 'UTC')::date between '2026-11-28' and '2026-12-04' group by 1),
r21 as (select group_id, sum(-amount)/21 r from ledger_entries where type='spend' and (created_at at time zone 'UTC')::date between '2026-11-07' and '2026-11-27' group by 1)
select g.name, round(r7.r,2) last7, round(coalesce(r21.r,0),2) prior21, round(r7.r/nullif(r21.r,0),2) x, round(r7.r-coalesce(r21.r,0),2) usd from groups g join r7 on r7.group_id=g.id left join r21 on r21.group_id=g.id order by (r7.r >= 3*coalesce(r21.r,0) and r7.r-coalesce(r21.r,0)>=5) desc, r7.r-coalesce(r21.r,0) desc limit 6;
-- professors: spend / ceiling
select u.name, b.monthly_amount ceiling, round(coalesce(s.spent,0),2) spent, round(coalesce(s.spent,0)/b.monthly_amount,3) ratio from professors p join users u on u.id=p.user_id join budget_policies b on b.scope_type='professor' and b.scope_id=p.id and b.monthly_amount is not null left join (select g.professor_id, sum(-e.amount) spent from ledger_entries e join groups g on g.id=e.group_id where e.type='spend' and e.period='2026-12' group by 1) s on s.professor_id=p.id order by 4 desc limit 4;
-- idle pods
select g.name, r.details->>'gpu_type' gpu, r.details->>'gpu_util_percent' util, r.details->>'gpu_idle_since' idle_since from issued_resources r join groups g on g.id=r.group_id where r.status='running' and (r.details->>'gpu_util_percent')::int < 5;
-- top spender this month
select g.name, round(sum(-e.amount),2) from ledger_entries e join groups g on g.id=e.group_id where e.type='spend' and e.period='2026-12' group by 1 order by 2 desc limit 3;
-- professors allocating more than they have (any month)
select count(*) over_allocated from (select p.id, e.period, sum(e.amount) filter (where e.scope_type='professor') funded, sum(e.amount) filter (where e.scope_type='group' and e.type in ('allocation','adjustment')) alloc from professors p join groups g on g.professor_id=p.id join ledger_entries e on (e.group_id=g.id or e.scope_id=p.id) group by 1,2) x where funded is not null and alloc>funded+0.01;
