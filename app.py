import streamlit as st
import streamlit.components.v1 as components
import json
import time
import uuid
from core import *

st.set_page_config(page_title="SNS投稿文に関する調査",layout="centered")
s=st.session_state
st.markdown("""<style>
.block-container{padding-top:2.2rem;padding-bottom:2rem;max-width:640px}
.stButton button,.stFormSubmitButton button{min-height:48px;width:100%}
[data-testid="stRadio"] label{min-height:36px}
@media(max-width:600px){.block-container{padding-left:0.85rem;padding-right:0.85rem}h1{font-size:1.45rem!important}}
</style>""",unsafe_allow_html=True)
try:
    cfg=read_settings();posts=load_posts(cfg["mode"])
except Exception as e:
    st.error(f"実験資料または設定を確認してください：{e}");st.stop()
mode=cfg["mode"]
fingerprint=material_hash(posts,cfg)
remote=cfg['storage']=='supabase'
by_id={p["id"]:p for p in posts}
timed=components.declare_component("timed_post_v2",path=str(ROOT/"timed_post"))

def save_safely(fn,*args):
    try:
        fn(*args)
        return True
    except Exception as e:
        message=str(e) if isinstance(e,cloud_store.StorageError) else '保存処理を完了できませんでした。研究者に連絡してください。'
        st.error(message)
        return False

def advance(stage):
    s.stage=stage;st.rerun()

if "stage" not in s:
    s.stage="intro"
if s.stage!="intro" and (s.get("fingerprint")!=fingerprint or s.get('storage')!=cfg['storage']):
    st.error("実験途中で資料・設定が変わりました。研究者に連絡してください。");st.stop()

if mode=="demo":
    st.caption("動作確認用（ChatGPTによる仮の改善文。本実験の結果とは分離）")
elif mode=="pilot":
    st.caption("予備実験用（実際のGemini出力・本実験の結果とは分離）")
if s.stage not in ("stimulus","impression","questions"):
    st.title("SNS投稿文に関する調査")

if s.stage=="intro":
    st.write("SNS投稿を短時間閲覧した際の印象や、読み取った内容について回答してください。6件の架空の投稿が表示されます。各投稿はボタンを押してから約5秒間表示されます。表示中はスクロールできます。")
    st.write("正解の数を競うテストではありません。普段SNSを見るときの感覚でお答えください。回答は研究目的で使用し、参加は任意です。途中で中止できます。")
    st.caption("参加に先立ち、研究者からデータ管理・撤回方法について説明を受けてください。")
    group=st.radio("研究者から指定されたグループ",["A","B"],index=None,horizontal=True)
    consent=st.checkbox("研究者から説明を受け、参加に同意します。")
    invite=st.text_input("研究者から指定された参加用コード",type="password") if remote else ""
    if st.button("調査を開始",disabled=not (group and consent and (invite or not remote)),type="primary"):
        if remote:
            try:
                if not cloud_store.access_code_ok(invite):
                    st.warning("参加用コードが一致しません。")
                    st.stop()
            except cloud_store.StorageError as e:
                st.error(str(e));st.stop()
        if s.get("pending_start") is None:
            s.pid=uuid.uuid4().hex[:12];s.group=group;s.idx=0;s.order=assign(posts,group);s.fingerprint=fingerprint;s.storage=cfg["storage"]
            s.pending_start={"participant_id":s.pid,"group_id":group,"mode":mode,"protocol_version":cfg["protocol_version"],"material_hash":fingerprint,"started_at":iso_now(),"status":"in_progress"}
        if save_safely(start_participant,mode,s.pending_start):
            s.pending_start=None
            advance("stimulus")
    st.stop()

if s.stage=="done":
    st.success("回答が終了しました。ご協力ありがとうございました。")
    st.caption(f"回答ID：{s.pid}（回答の撤回を希望する場合は研究者へお伝えください）")
    st.stop()
if s.stage=="withdrawn":
    st.info("調査を中止し、このセッションの記録を削除しました。");st.stop()

# Deliberate withdrawal action; avoid accidental re-exposure.
if s.stage in ("impression","questions","habits"):
    with st.expander("調査を中止する"):
        st.caption("中止するとこの回答IDの保存済み回答も削除します。")
        if st.button("回答を削除して中止"):
            if save_safely(withdraw,mode,s.pid):advance("withdrawn")

if s.stage=="habits":
    st.progress(1.0)
    st.subheader("普段のSNS利用について")
    with st.form("habits"):
        age=st.radio("年齢層",["18歳未満","18～19歳","20～24歳","25～29歳","30歳以上","回答しない"],index=None)
        freq=st.radio("SNSをどの程度の頻度で閲覧しますか？",["1日に何度も","1日に1回程度","週に数回程度","ほとんど閲覧しない"],index=None)
        platforms=st.multiselect("普段主に利用しているSNS（複数選択可）",["X（旧Twitter）","Instagram","TikTok","Threads","Facebook","YouTube","LINE","その他","利用していない"])
        longer=st.radio("SNS上の長文投稿を見かけた場合、普段どのように閲覧しますか？",["最後まで読むことが多い","興味のある部分を中心に読むことが多い","冒頭の数行を読むことが多い","読み飛ばすことが多い","該当しない"],index=None)
        freq_opts=["よく確認する","ときどき確認する","あまり確認しない","ほとんど確認しない","該当しない"]
        link=st.radio("記事へのリンクが付いた投稿で、リンク先を確認する頻度は？",freq_opts,index=None)
        other=st.radio("SNS上で気になる情報を見かけた際、他の情報源も確認する頻度は？",freq_opts,index=None)
        if st.form_submit_button("調査を終了する",type="primary"):
            if not all([age,freq,platforms,longer,link,other]) or ("利用していない" in platforms and len(platforms)>1):
                st.warning("全項目に回答してください。「利用していない」は単独で選択してください。")
            else:
                if save_safely(complete_participant,mode,s.pid,{"age_range":age,"sns_frequency":freq,"platforms":json.dumps(platforms,ensure_ascii=False),"long_reading":longer,"link_check":link,"other_sources":other}):
                    advance("done")
    st.stop()

item=s.order[s.idx];p=by_id[item["id"]];condition=item["condition"]
text=p["before"] if condition=="before" else p["after_used"]
st.caption(f"投稿 {s.idx+1} / 6")
st.caption(f"回答ID：{s.pid}")
st.progress(s.idx/6)
if s.stage=="stimulus":
    st.write("表示された投稿を、普段SNSを閲覧するときのように読んでください。")
    event=timed(text=text,duration=cfg["display_ms"],height=cfg["display_height_px"],key=f"stim_{s.pid}_{s.idx}",default=None)
    if isinstance(event,dict):
        s.event=event;s.question_started=time.monotonic();advance("impression")
    st.stop()

if s.stage=="impression":
    # Must capture first impression before seeing any content-specific choices.
    with st.form(f"impression_{s.idx}"):
        imp=st.radio("Q1. この投稿を見たとき、どのような印象を受けましたか？",["非常に否定的","やや否定的","どちらでもない","やや肯定的","非常に肯定的"],index=None)
        if st.form_submit_button("次へ",type="primary"):
            if imp is None:st.warning("選択してください。")
            else:s.impression=imp;advance("questions")
    st.stop()

if s.stage=="questions":
    # Radio outside form so the N/A confidence state reacts to the selected answer.
    a=st.radio("Q2. "+p["question"],item["options"],index=None,key=f"content_{s.idx}")
    if a==UNKNOWN:
        conf="該当なし（判断不能）";st.caption("Q3. 判断できなかったため、回答への自信は記録対象外です。")
    else:
        conf=st.radio("Q3. Q2の回答について、どの程度自信がありますか？",["自信がある","ある程度自信がある","自信がない"],index=None,key=f"confidence_{s.idx}")
    recheck=st.radio("Q4. この投稿について判断する前に、もう一度文章を確認したいと思いますか？",["確認したいと思う","どちらともいえない","確認する必要はないと思う"],index=None,key=f"recheck_{s.idx}")
    reading=st.radio("Q5. 自分では、投稿文をどの程度まで読むことができたと思いますか？",["ほとんど読めなかった","冒頭の一部分","半分程度","ほぼ全文"],index=None,key=f"reading_{s.idx}")
    if st.button("回答を確定する",type="primary",disabled=not all([a,conf,recheck,reading])):
        event=s.event;valid=timing_valid(event,cfg)
        row={"participant_id":s.pid,"group_id":s.group,"mode":mode,"protocol_version":cfg["protocol_version"],"material_hash":fingerprint,"post_id":p["id"],"length_group":p["length"],"topic":p["topic"],"condition":condition,"presentation_order":s.idx+1,"original_chars":char_count(p["before"]),"shown_chars":char_count(text),
             "generation_origin":"researcher_draft" if condition=="before" else p["after_origin"],"gemini_model":p.get("gemini",{}).get("model","") if condition=="after" and mode in ("pilot","experiment") else "","factual_review":p.get("gemini",{}).get("factual_review","") if condition=="after" else "","option_order":json.dumps(item["options"],ensure_ascii=False),
             "impression":s.impression,"comprehension_answer":a,"comprehension_result":score(p,a),"is_correct":int(score(p,a)=="correct"),"confidence":conf,"recheck":recheck,"reading_range":reading,
             "target_ms":cfg["display_ms"],"elapsed_ms":event.get("elapsed_ms"),"interrupted":int(bool(event.get("interrupted"))),"timing_valid":int(valid),"view_height_px":event.get("view_height_px"),"view_width_px":event.get("view_width_px"),"content_height_px":event.get("content_height_px"),"viewport_width_px":event.get("viewport_width_px"),"max_scroll_px":event.get("max_scroll_px"),"scroll_fraction":event.get("scroll_fraction"),"question_response_seconds":round(time.monotonic()-s.question_started,2),"saved_at":iso_now()}
        if s.get("pending_trial") is None:s.pending_trial=row
        if save_safely(save_trial,mode,s.pending_trial):
            s.pending_trial=None;s.idx+=1
            advance("habits" if s.idx==6 else "stimulus")
