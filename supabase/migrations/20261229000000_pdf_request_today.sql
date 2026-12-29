-- 朝の予想を、その日のうちはいつでも見られるようにする（会場ごとのいちばん新しい予想）。
-- 同じ出走表を別の会場として予想していたとき（会場の選び間違い）は、あとから予想した方だけを残す。

create or replace function public.pdf_request_today(p_race_date text)
returns table (id uuid, jcd text, venue text, grade text, day_no smallint, final_day boolean, result jsonb,
               finished_at timestamptz, registered_at timestamptz, register_status text)
language sql
stable
security definer
set search_path = public
as $$
  select distinct on (r.jcd) r.id, r.jcd, r.venue, r.grade, r.day_no, r.final_day, r.result, r.finished_at,
         r.registered_at, r.register_status
  from public.pdf_requests r
  where r.race_date = p_race_date and r.status = 'done' and r.exhibition is null
    and jsonb_array_length(coalesce(r.result->'cands', '[]'::jsonb)) > 0
    and not exists (
      select 1 from public.pdf_requests r2
      where r2.race_date = r.race_date and r2.status = 'done' and r2.exhibition is null and r2.jcd <> r.jcd
        and r2.finished_at > r.finished_at
        and r2.result->'races'->0->'ids' = r.result->'races'->0->'ids')
  order by r.jcd, r.finished_at desc;
$$;

-- 展示後の予想の会場・レースも同じ選び方にする（選び間違えた会場の、ずれたレースを出さない）
create or replace function public.pdf_request_races(p_race_date text)
returns table (jcd text, venue text, grade text, day_no smallint, final_day boolean, races jsonb, cands jsonb,
               finished_at timestamptz)
language sql
stable
security definer
set search_path = public
as $$
  select t.jcd, t.venue, t.grade, t.day_no, t.final_day, t.result->'races', t.result->'cands', t.finished_at
  from public.pdf_request_today(p_race_date) t;
$$;

revoke all on function public.pdf_request_today(text) from public;
grant execute on function public.pdf_request_today(text) to anon, authenticated, service_role;
