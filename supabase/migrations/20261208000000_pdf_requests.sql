-- 出走表のアップロードから朝の予想を出す（アプリの「📄 出走表から予想」→ pdf_predict.yml → pdf_upload_predict.py）。
--
-- 公式サイトから番組表を取れない間、利用者が会場サイトで見た出走表（PDF・写真）や、手で打った
-- 「レース番号・締切・6人の登録番号」をアプリに送り、展示前モデルで予想する。
--
--   pdf_requests : アップロード1回 = 1行。
--     status  queued / running / done / error（prediction_requests と同じ）
--     files   : アプリが送ったファイル [{name, b64}]。Actions が読み終わったら消す（null）
--     extra   : 手で打ったレース [{race_no, deadline, ids}]（読めなかったレースを足す・読み違いを直す）
--     races   : 読み取りを使わずにこのレースだけで予想する（画面で直して「予想し直す」とき）
--     result  : Actions が書く結果（読めたレース・全レースの予想・一覧に書く行）
--
-- pdf_request_register() で、結果を一覧（pre_exhibition_picks・manshu_chance_picks）に書く。
-- 締切前通知（notify_due_races）はこの一覧を見るので、今までどおり通知が届く。
-- その日に本番の朝の予想（model_version が pdf- で始まらない行）があるときは書かない。
--
-- 新しい表は RLS を有効にして直接は読み書きさせず、アプリは下の関数だけを使う。Actions は service_role で書く。
-- 起動に使うトークンは pg_cron と同じ vault の github_track_odds_token。起動の入力は依頼の id だけ。

create table if not exists public.pdf_requests (
  id uuid primary key default gen_random_uuid(),
  status text not null default 'queued' check (status in ('queued', 'running', 'done', 'error')),
  error text,
  created_at timestamptz not null default now(),
  started_at timestamptz,
  finished_at timestamptz,
  race_date text not null check (race_date ~ '^[0-9]{8}$'),
  jcd text not null check (jcd ~ '^[0-9]{2}$'),
  venue text not null,
  grade text not null default '一般',
  day_no smallint not null default 1,
  final_day boolean not null default false,
  files jsonb,
  extra jsonb,
  races jsonb,
  result jsonb,
  registered_at timestamptz,
  register_status text
);

create index if not exists pdf_requests_created_at_idx on public.pdf_requests (created_at);

alter table public.pdf_requests enable row level security;
revoke all on public.pdf_requests from anon, authenticated;

-- 依頼を記録して Actions を起動する。戻り値は依頼の id。
-- 10分間に20件を超える依頼は断る。ファイルは合わせて約25MB（base64）まで。7日より古い依頼は消す。
create or replace function public.pdf_request_create(
  p_race_date text, p_jcd text, p_venue text, p_grade text, p_day_no int, p_final_day boolean,
  p_files jsonb, p_extra jsonb, p_races jsonb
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
  if coalesce(p_day_no, 1) not between 1 and 7 then
    raise exception 'bad day_no';
  end if;
  if octet_length(coalesce(p_files::text, '')) > 25000000 then
    raise exception 'files too large';
  end if;
  if p_files is null and p_extra is null and p_races is null then
    raise exception 'nothing to read';
  end if;

  delete from public.pdf_requests where created_at < now() - interval '7 days';

  if (select count(*) from public.pdf_requests where created_at > now() - interval '10 minutes') >= 20 then
    raise exception 'too many pdf requests';
  end if;

  insert into public.pdf_requests (race_date, jcd, venue, grade, day_no, final_day, files, extra, races)
  values (p_race_date, p_jcd, left(coalesce(p_venue, ''), 20), left(coalesce(p_grade, '一般'), 10),
          coalesce(p_day_no, 1), coalesce(p_final_day, false), p_files, p_extra, p_races)
  returning id into v_id;

  perform net.http_post(
    url := 'https://api.github.com/repos/tatsutatsu1028/-boatrace-ai/actions/workflows/pdf_predict.yml/dispatches',
    headers := jsonb_build_object(
      'Accept', 'application/vnd.github+json',
      'Authorization', 'Bearer ' || (
        select decrypted_secret
        from vault.decrypted_secrets
        where name = 'github_track_odds_token'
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

-- 依頼の状態（アプリが5秒おきに確かめる）。result は done のときだけ返す。
create or replace function public.pdf_request_status(p_id uuid)
returns table (status text, error text, created_at timestamptz, started_at timestamptz, finished_at timestamptz,
               result jsonb, register_status text)
language sql
stable
security definer
set search_path = public
as $$
  select r.status, r.error, r.created_at, r.started_at, r.finished_at,
         case when r.status = 'done' then r.result end, r.register_status
  from public.pdf_requests r
  where r.id = p_id;
$$;

-- 結果を一覧に書く（締切前通知が届くように）。戻り値は書いた件数の説明。
--   - 同じ日・同じ会場の PDF 予想（pdf-）の行のうち、まだ締切前のものを入れ替える
--   - 今日のレースは、締切を過ぎたレースを書かない
--   - その日の PDF 予想の行を合わせて、厳選は当たる確率、万舟は万舟の確率の上位10レースだけ残す
--     （締切を過ぎた行は消さない。pick_rank は付け直す）
--   - その日に本番の朝の予想（pdf- 以外）があるときは何もしない
create or replace function public.pdf_request_register(p_id uuid)
returns text
language plpgsql
security definer
set search_path = public
as $$
declare
  r public.pdf_requests;
  v_date date;
  v_now text := to_char(now() at time zone 'Asia/Tokyo', 'HH24:MI');
  v_today date := (now() at time zone 'Asia/Tokyo')::date;
  v_pre int;
  v_man int;
begin
  select * into r from public.pdf_requests where id = p_id;
  if r.id is null or r.status <> 'done' or r.result is null then
    raise exception 'request is not done';
  end if;
  v_date := to_date(r.race_date, 'YYYYMMDD');
  if v_date < v_today then
    raise exception 'past date';
  end if;
  if exists (select 1 from public.pre_exhibition_picks where race_date = v_date and model_version not like 'pdf-%')
     or exists (select 1 from public.manshu_chance_picks where race_date = v_date and model_version not like 'pdf-%') then
    update public.pdf_requests set register_status = 'skipped: production picks exist' where id = p_id;
    return '本番の朝の予想がある日なので、書きませんでした';
  end if;

  delete from public.pre_exhibition_picks
  where race_date = v_date and jcd = r.jcd and model_version like 'pdf-%'
    and (v_date > v_today or deadline !~ '^\d{1,2}:\d{2}$' or lpad(deadline, 5, '0') > v_now);
  delete from public.manshu_chance_picks
  where race_date = v_date and jcd = r.jcd and model_version like 'pdf-%'
    and (v_date > v_today or deadline !~ '^\d{1,2}:\d{2}$' or lpad(deadline, 5, '0') > v_now);

  insert into public.pre_exhibition_picks
  select * from jsonb_populate_recordset(null::public.pre_exhibition_picks, coalesce(r.result->'pre_rows', '[]'::jsonb)) x
  where v_date > v_today or lpad(x.deadline, 5, '0') > v_now
  on conflict (race_key) do nothing;
  insert into public.manshu_chance_picks
  select * from jsonb_populate_recordset(null::public.manshu_chance_picks, coalesce(r.result->'man_rows', '[]'::jsonb)) x
  where v_date > v_today or lpad(x.deadline, 5, '0') > v_now
  on conflict (race_key) do nothing;

  -- 上位10レースだけ残す（締切を過ぎた行は残す）
  delete from public.pre_exhibition_picks p
  using (
    select race_key, row_number() over (order by hit_probability desc, deadline) as rn
    from public.pre_exhibition_picks where race_date = v_date and model_version like 'pdf-%'
  ) k
  where p.race_key = k.race_key and k.rn > 10
    and (v_date > v_today or p.deadline !~ '^\d{1,2}:\d{2}$' or lpad(p.deadline, 5, '0') > v_now);
  delete from public.manshu_chance_picks p
  using (
    select race_key, row_number() over (order by manshu_prob desc, deadline) as rn
    from public.manshu_chance_picks where race_date = v_date and model_version like 'pdf-%'
  ) k
  where p.race_key = k.race_key and k.rn > 10
    and (v_date > v_today or p.deadline !~ '^\d{1,2}:\d{2}$' or lpad(p.deadline, 5, '0') > v_now);

  update public.pre_exhibition_picks p set pick_rank = k.rn
  from (select race_key, row_number() over (order by hit_probability desc, deadline) as rn
        from public.pre_exhibition_picks where race_date = v_date and model_version like 'pdf-%') k
  where p.race_key = k.race_key;
  update public.manshu_chance_picks p set pick_rank = k.rn
  from (select race_key, row_number() over (order by manshu_prob desc, deadline) as rn
        from public.manshu_chance_picks where race_date = v_date and model_version like 'pdf-%') k
  where p.race_key = k.race_key;

  select count(*) into v_pre from public.pre_exhibition_picks where race_date = v_date and jcd = r.jcd and model_version like 'pdf-%';
  select count(*) into v_man from public.manshu_chance_picks where race_date = v_date and jcd = r.jcd and model_version like 'pdf-%';
  update public.pdf_requests set registered_at = now(), register_status = format('pre=%s man=%s', v_pre, v_man)
  where id = p_id;
  return format('%s の厳選に %s レース・万舟チャンスに %s レース入りました（その日の全会場で上位10レースまで）',
                r.venue, v_pre, v_man);
end;
$$;

revoke all on function public.pdf_request_create(text, text, text, text, int, boolean, jsonb, jsonb, jsonb) from public;
revoke all on function public.pdf_request_status(uuid) from public;
revoke all on function public.pdf_request_register(uuid) from public;
grant execute on function public.pdf_request_create(text, text, text, text, int, boolean, jsonb, jsonb, jsonb) to anon, authenticated, service_role;
grant execute on function public.pdf_request_status(uuid) to anon, authenticated, service_role;
grant execute on function public.pdf_request_register(uuid) to anon, authenticated, service_role;
