"""
BOAT AI Mobile（公式サイトを使わない版）。

予想は手元の予想モデルと、利用者が送る出走表（PDF・写真）・直前情報（手入力・スクショ）だけで出す。
公式サイト（boatrace.jp・mbrace）には一切アクセスしない（official_switch でも止めている）。

  🌅 朝の予想     : 出走表をアップロード → 全レースの予想 → 一覧に登録（締切7分前の Discord 通知）
  🔁 展示後の予想 : 朝に読んだレースに直前情報を入れて予想し直す
  📋 今日の一覧   : 登録した厳選・万舟チャンス

計算は GitHub Actions（pdf_predict.yml）で行い、アプリは依頼と表示だけをする。
?view=note・?view=buy（note 購入者向けのページ。Supabase を読むだけ）はそのまま残す。
"""
import os as _os

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    _os.environ.setdefault(_name, "1")

import streamlit as st

_VIEW = str(st.query_params.get("view") or "")
if _VIEW == "note":
    import note_page as _note_page

    _note_page.render()
    st.stop()
if _VIEW == "buy":
    import note_page as _note_page

    _note_page.render_buy()
    st.stop()

st.set_page_config(page_title="BOAT AI Mobile", page_icon="🚤", layout="centered", initial_sidebar_state="collapsed")
st.markdown("""
<style>
/* ===== テーマ「ナイトレース」（管理者・スタッフ共通）=====
   配色の基本は .streamlit/config.toml。ここでは形・装飾・スマホでの読みやすさを整える。
   画面の並びや機能には触れない。 */
:root{
  --nr-bg:#0B1220; --nr-card:#142036; --nr-card2:#1A2944; --nr-line:#2A3A57;
  --nr-text:#F1F5F9; --nr-sub:#A7B4C8; --nr-orange:#FF7A1A; --nr-orange-hi:#FF9445;
  --nr-cyan:#38BDF8; --nr-red:#FF6B6B;
}
html,body,.stApp{
  font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans","Hiragino Kaku Gothic ProN","Noto Sans JP","Yu Gothic UI",Meiryo,sans-serif;
  -webkit-text-size-adjust:100%;
}
/* 背景：深い紺に、上からうっすらオレンジと水色の光（オリジナルの図形のみ） */
.stApp{
  background:
    radial-gradient(900px 320px at 15% -60px, rgba(255,122,26,.13), transparent 70%),
    radial-gradient(800px 300px at 95% -40px, rgba(56,189,248,.10), transparent 70%),
    var(--nr-bg);
  background-attachment:fixed;
}
/* 上部バーは透明にして、タイトルがバーの下に隠れないよう少し下げる */
[data-testid="stHeader"]{background:transparent}
.block-container{max-width:760px;padding-top:3.2rem;padding-bottom:5rem}
p,li,label,.stMarkdown{line-height:1.6}

/* 見出し：タイトルの下に、オレンジ→水色の「航跡」ライン */
h1{font-weight:800!important;letter-spacing:.02em}
[data-testid="stHeadingWithActionElements"] h1::after,
.stApp h1::after{
  content:"";display:block;height:4px;width:96px;margin-top:.45rem;border-radius:4px;
  background:linear-gradient(90deg,var(--nr-orange),var(--nr-cyan));
}
h2,h3{font-weight:800!important}
h3{padding-left:.6rem;border-left:4px solid var(--nr-orange);line-height:1.35!important}
h4,h5,h6{font-weight:700!important;color:var(--nr-text)}
a{color:var(--nr-cyan)}

/* ボタン：押しやすい高さ（48px以上）と、はっきりした押下表現 */
.stButton>button,.stDownloadButton>button,.stFormSubmitButton>button,.stLinkButton>a{
  width:100%;min-height:3rem;border-radius:14px;font-weight:700;font-size:1rem;
  background:var(--nr-card);border:1px solid var(--nr-line);color:var(--nr-text);
  transition:border-color .15s,background .15s,transform .05s;
}
.stButton>button:hover,.stDownloadButton>button:hover,.stFormSubmitButton>button:hover{
  border-color:var(--nr-orange);color:var(--nr-text);background:var(--nr-card2);
}
.stButton>button:active,.stDownloadButton>button:active,.stFormSubmitButton>button:active{transform:scale(.98)}
.stButton>button:focus-visible,.stFormSubmitButton>button:focus-visible{outline:3px solid var(--nr-cyan);outline-offset:2px}
/* メイン操作（primary）はオレンジ地に紺の文字。白文字だとコントラストが足りないため。 */
button[kind="primary"],button[kind="primaryFormSubmit"],
[data-testid="stBaseButton-primary"],[data-testid="stBaseButton-primaryFormSubmit"]{
  background:linear-gradient(180deg,var(--nr-orange-hi),var(--nr-orange))!important;
  border-color:var(--nr-orange)!important;color:#0B1220!important;
  box-shadow:0 4px 14px rgba(255,122,26,.25);
}
button[kind="primary"] p,button[kind="primaryFormSubmit"] p,
[data-testid="stBaseButton-primary"] p,[data-testid="stBaseButton-primaryFormSubmit"] p{color:#0B1220!important;font-weight:800}

/* 入力欄：指で押しやすい高さ */
[data-baseweb="input"],[data-baseweb="select"]>div,[data-baseweb="textarea"]{min-height:48px;border-radius:12px!important}
input,textarea,[data-baseweb="select"]{font-size:16px!important}
[data-testid="stCheckbox"] label,[data-testid="stRadio"] label{min-height:40px;align-items:center}

/* タブ：横スクロールで切り替えやすく、選択中はオレンジの下線 */
[data-baseweb="tab-list"]{gap:.25rem;border-bottom:1px solid var(--nr-line)}
button[data-baseweb="tab"]{min-height:46px;padding:0 .8rem}
button[data-baseweb="tab"] p{font-size:.98rem;font-weight:700}
button[data-baseweb="tab"][aria-selected="true"] p{color:var(--nr-orange)}

/* カード類：数字（metric）・折りたたみ・表・枠付きコンテナ */
[data-testid="stMetric"]{
  background:var(--nr-card);border:1px solid var(--nr-line);border-radius:14px;padding:.7rem .9rem;
}
[data-testid="stMetricLabel"] p{color:var(--nr-sub);font-weight:600}
[data-testid="stMetricValue"]{font-weight:800;font-variant-numeric:tabular-nums}
[data-testid="stExpander"] details{background:var(--nr-card);border:1px solid var(--nr-line)!important;border-radius:14px}
[data-testid="stExpander"] summary{min-height:48px}
[data-testid="stExpander"] summary p{font-weight:700}
[data-testid="stVerticalBlockBorderWrapper"]{border-color:var(--nr-line)!important}
[data-testid="stDataFrame"]{border:1px solid var(--nr-line);border-radius:12px;overflow:hidden}
[data-testid="stAlert"]{border-radius:12px}
[data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] p,.stCaption{color:var(--nr-sub)!important;opacity:1!important}
hr{border-color:var(--nr-line)!important}

/* 本体が直接指定している色を、暗い背景でも読みやすい明るさに合わせる */
span[style*="#e53935"]{color:var(--nr-red)!important}
div[style*="border:2px solid #2563eb"]{
  border-color:var(--nr-orange)!important;
  background:linear-gradient(135deg,rgba(255,122,26,.14),rgba(56,189,248,.08))!important;
}

.ticket{padding:.8rem 1rem;border:1px solid var(--nr-line);background:var(--nr-card);border-radius:14px;margin:.45rem 0}
.small{color:var(--nr-sub);font-size:.88rem}
.money{margin-top:.45rem;font-size:1.05rem;font-weight:800;color:var(--nr-orange-hi)}

/* R選択ボタンはマス目いっぱいに広げて押しやすくする */
div[class*="st-key-race_row_"] [data-testid="stColumn"]{width:auto!important;min-width:0!important;flex:none!important}
div[class*="st-key-race_row_"] [data-testid="stColumn"] *:has(>.stButton),
div[class*="st-key-race_row_"] [data-testid="stElementContainer"],
div[class*="st-key-race_row_"] .stButton{width:100%!important}

@media (max-width:480px){
  html{font-size:16px}
  h1{font-size:1.65rem!important}
  h3{font-size:1.2rem!important}
  .block-container{padding-left:.9rem;padding-right:.9rem}
}
/* 会場グリッドはスマホ幅でもStreamlit標準の縦積みにせず、
   横4列のまま表示する（狭い画面でも横スクロールなしで一覧できるように）。 */
div[class*="st-key-venue_grid"] [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:.35rem!important}
div[class*="st-key-venue_grid"] [data-testid="column"],
div[class*="st-key-venue_grid"] [data-testid="stColumn"]{min-width:0!important;flex:1 1 0!important;width:auto!important;padding:0 .15rem!important}
div[class*="st-key-venue_grid"] .stButton>button{min-height:2.7rem;font-size:.76rem;padding:.3rem .15rem;white-space:normal;line-height:1.15}
div[class*="st-key-venue_grid"] .stCaption{text-align:center;font-size:.68rem}
</style>
""", unsafe_allow_html=True)

st.title("🚤 BOAT AI Mobile")
st.caption("出走表（PDF・写真）と直前情報から、AIモデルで3連単を予想")

import auth_gate  # noqa: E402

_role, _name = auth_gate.login_gate()
_IS_ADMIN = _role == "admin"

import pdf_post_view  # noqa: E402
import pdf_upload_view  # noqa: E402
import picks_list_view  # noqa: E402

_morning, _post, _list = st.tabs(["🌅 朝の予想", "🔁 展示後の予想", "📋 今日の一覧"])
with _morning:
    pdf_upload_view.render(is_admin=_IS_ADMIN)
with _post:
    pdf_post_view.render(is_admin=_IS_ADMIN)
with _list:
    picks_list_view.render()
