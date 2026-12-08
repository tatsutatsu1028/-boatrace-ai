-- 展示後の予想（公式サイトを使わない版）: アプリの「🔁 展示後の予想」から、朝に読んだレースに
-- 直前情報（手入力・スクショ）を足して予想する。依頼は朝の予想と同じ pdf_requests に入れ、exhibition に直前情報を持つ。
--
--   pdf_post_request_create(): 1レース（races に1つ）＋直前情報（exhibition）＋スクショ（files）で依頼して Actions を起動
--   pdf_request_races()      : その日に朝の予想を出した会場ごとの、いちばん新しい読み取り（展示後の画面でレースを選ぶため）

alter table public.pdf_requests add column if not exists exhibition jsonb;

create or replace function public.pdf_post_request_create(
  p_race_date text, p_jcd text, p_venue text, p_grade text, p_day_no int, p_final_day boolean,
  p_race jsonb, p_exhibition jsonb, p_files jsonb
)
returns uuid
language plpgsql
security definer
set search_path = public
as $$
declare
  v_id uuid;
begin
  if p_race_date !~ '^[0-9]{8}$' or p_jcd !~ '^[0-9]{2}$' then
    raise exception 'bad race_date or jcd';
  end if;
  if p_race is null or jsonb_typeof(p_race) <> 'object' or p_exhibition is null then
    raise exception 'race and exhibition are required';
  end if;
  if octet_length(coalesce(p_files::text, '')) > 15000000 then
    raise exception 'files too large';
  end if;

  delete from public.pdf_requests where created_at < now() - interval '7 days';
  if (select count(*) from public.pdf_requests where created_at > now() - interval '10 minutes') >= 30 then
    raise exception 'too many pdf requests';
  end if;

  insert into public.pdf_requests (race_date, jcd, venue, grade, day_no, final_day, files, races, exhibition)
  values (p_race_date, p_jcd, left(coalesce(p_venue, ''), 20), left(coalesce(p_grade, '一般'), 10),
          coalesce(p_day_no, 1), coalesce(p_final_day, false), p_files, jsonb_build_array(p_race), p_exhibition)
  returning id into v_id;

  perform net.http_post(
    url := 'https://api.github.com/repos/tatsutatsu1028/-boatrace-ai/actions/workflows/pdf_predict.yml/dispatches',
    headers := jsonb_build_object(
      'Accept', 'application/vnd.github+json',
      'Authorization', 'Bearer ' || (
        select decrypted_secret from vault.decrypted_secrets where name = 'github_track_odds_token'
      ),
      'X-GitHub-Api-Version', '2026-03-10',
      'Content-Type', 'application/json'
    ),
    body := jsonb_build_object('ref', 'main', 'inputs', jsonb_build_object('request_id', v_id::text)),
    timeout_milliseconds := 10000
  );
  return v_id;
end;
$$;

-- その日の会場ごとの、いちばん新しい朝の予想（展示後ではない・終わったもの）の読み取りと予想
create or replace function public.pdf_request_races(p_race_date text)
returns table (jcd text, venue text, grade text, day_no smallint, final_day boolean, races jsonb, cands jsonb,
               finished_at timestamptz)
language sql
stable
security definer
set search_path = public
as $$
  select distinct on (r.jcd) r.jcd, r.venue, r.grade, r.day_no, r.final_day,
         r.result->'races', r.result->'cands', r.finished_at
  from public.pdf_requests r
  where r.race_date = p_race_date and r.status = 'done' and r.exhibition is null
    and jsonb_array_length(coalesce(r.result->'cands', '[]'::jsonb)) > 0
  order by r.jcd, r.finished_at desc;
$$;

revoke all on function public.pdf_post_request_create(text, text, text, text, int, boolean, jsonb, jsonb, jsonb) from public;
revoke all on function public.pdf_request_races(text) from public;
grant execute on function public.pdf_post_request_create(text, text, text, text, int, boolean, jsonb, jsonb, jsonb) to anon, authenticated, service_role;
grant execute on function public.pdf_request_races(text) to anon, authenticated, service_role;
