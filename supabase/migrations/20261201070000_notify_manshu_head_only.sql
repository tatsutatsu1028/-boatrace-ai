-- 万舟チャンスの締切前通知: 見出しと「頭本命：N号艇」だけにし、買い目の行は出さない（2026-12-01 ユーザーの依頼）。
-- 厳選の通知は変えない。関数の本文はそのまま使い、買い目の行を足す1か所だけ厳選に限る。
-- （本番には apply_migration で適用済み）
do $mig$
declare
  d text;
  old_s text := E'    v_msg := v_msg || E\'\\n\' || coalesce(v_tickets, \'（買い目なし）\');';
  new_s text := E'    if r.src <> \'manshu\' then  -- 万舟チャンスは頭本命だけ（買い目は出さない）\n      v_msg := v_msg || E\'\\n\' || coalesce(v_tickets, \'（買い目なし）\');\n    end if;';
begin
  select pg_get_functiondef(p.oid) into d
  from pg_proc p join pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'public' and p.proname = 'notify_due_races';
  if position(old_s in d) = 0 then
    raise exception 'notify_due_races: 置き換える行が見つからない';
  end if;
  execute replace(d, old_s, new_s);
end
$mig$;
