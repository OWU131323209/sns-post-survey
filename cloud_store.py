"""Private server-side Supabase Data API access. No secret is sent to the frontend."""
import os
import hmac
import re
import tomllib
from pathlib import Path
import requests

ROOT=Path(__file__).resolve().parent
class StorageError(Exception): pass

def _values():
    # Streamlit Cloud makes top-level secrets available as environment variables.
    # Local CLI reads the same top-level keys from .streamlit/secrets.toml.
    cfg={}
    local=ROOT/".streamlit"/"secrets.toml"
    if local.is_file():
        with local.open("rb") as f:cfg=tomllib.load(f)
    for name in ("SUPABASE_URL","SUPABASE_SECRET_KEY","STUDY_ACCESS_CODE"):
        if os.environ.get(name):cfg[name]=os.environ[name]
    # Streamlit's secrets object may load later than module import.
    if not all(cfg.get(name) for name in ("SUPABASE_URL","SUPABASE_SECRET_KEY","STUDY_ACCESS_CODE")):
        try:
            import streamlit as st
            for name in ("SUPABASE_URL","SUPABASE_SECRET_KEY","STUDY_ACCESS_CODE"):
                if not cfg.get(name) and name in st.secrets:cfg[name]=st.secrets[name]
        except Exception:
            pass
    return cfg

def access_code_ok(value):
    expected=str(_values().get("STUDY_ACCESS_CODE",""))
    if not expected:raise StorageError("参加用コードが未設定です。研究者に連絡してください。")
    return hmac.compare_digest(str(value).encode("utf-8"),expected.encode("utf-8"))

def _request(method,route,params=None,body=None,prefer=None):
    conf=_values();url=str(conf.get("SUPABASE_URL","")).strip().rstrip("/")
    key=str(conf.get("SUPABASE_SECRET_KEY","")).strip()
    if not re.fullmatch(r"https://[a-z0-9-]+\.supabase\.co",url):
        raise StorageError("Supabase Project URLが未設定、または形式が不正です。")
    if not key.startswith("sb_secret_"):
        raise StorageError("SupabaseのSecret key (sb_secret_...) を設定してください。")
    headers={"apikey":key,"Content-Type":"application/json","Accept":"application/json"}
    if prefer:headers["Prefer"]=prefer
    # A new Supabase secret key is not a JWT; only the apikey header is used.
    try:
        r=requests.request(method,url+"/rest/v1/"+route,headers=headers,params=params,json=body,timeout=(5,15),allow_redirects=False)
    except requests.RequestException:
        raise StorageError("クラウド保存先との通信に失敗しました。入力を変更せず、少し待って再試行してください。") from None
    if not 200<=r.status_code<300:
        # Never print the response body, request headers, or credential.
        raise StorageError(f"クラウド保存先の応答エラー（HTTP {r.status_code}）。研究者に連絡してください。")
    if not r.content:return None
    try:return r.json()
    except ValueError:raise StorageError("クラウド保存先の応答形式が不正です。") from None

PART="sns_eval_participants"
TRIAL="sns_eval_trials"

def _strings(row,fields):
    return {k:None if row.get(k) is None else str(row[k]) for k in fields}

def start(mode,row,fields):
    row=_strings(row,fields)
    row["mode"]=mode
    _request("POST",PART,params={"on_conflict":"mode,participant_id"},body=row,prefer="resolution=ignore-duplicates,return=minimal")

def trial(mode,row,fields):
    row=_strings(row,fields)
    row["mode"]=mode
    _request("POST",TRIAL,params={"on_conflict":"mode,participant_id,post_id"},body=row,prefer="resolution=ignore-duplicates,return=minimal")

def complete(mode,pid,answers,completed_at):
    payload={"p_mode":mode,"p_pid":pid,"p_answers":answers,"p_completed_at":completed_at}
    _request("POST","rpc/sns_eval_complete",body=payload)

def withdraw(mode,pid):
    # Foreign key ON DELETE CASCADE makes deletion atomic.
    _request("DELETE",PART,params={"mode":"eq."+mode,"participant_id":"eq."+pid},prefer="return=minimal")

def probe():
    _request("GET",PART,params={"select":"participant_id","limit":"0"})
    _request("GET",TRIAL,params={"select":"participant_id","limit":"0"})

def fetch(table,mode):
    result=[];offset=0;size=100
    order="participant_id.asc" if table==PART else "participant_id.asc,post_id.asc"
    while True:
        rows=_request("GET",table,params={"select":"*","mode":"eq."+mode,"order":order,"limit":str(size),"offset":str(offset)})
        if not isinstance(rows,list):raise StorageError("データ取得形式が不正です。")
        result.extend(rows)
        if not rows or len(rows)<size:break
        offset+=len(rows)
    return result
