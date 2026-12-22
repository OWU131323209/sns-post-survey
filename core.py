"""Pure functions used by the evaluation app and export tool."""
import csv
import hashlib
import json
import random
import sqlite3
import os
import cloud_store
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UNKNOWN = "判断できなかった"

def iso_now():
    return datetime.now(timezone.utc).isoformat()

def char_count(text):
    return len(text.replace("\n", "").replace("\r", ""))

def read_settings():
    cfg=json.loads((ROOT/"settings.json").read_text(encoding="utf-8"))
    assert cfg["mode"] in ("demo", "pilot", "experiment"), "mode は demo / pilot / experiment のいずれかです。"
    assert 1000 <= cfg["display_ms"] <= 60000 and 200 <= cfg["display_height_px"] <= 900
    cfg["storage"]=cfg.get("storage","sqlite")
    assert cfg["storage"] in ("sqlite","supabase"),"storage は sqlite / supabase のいずれかです。"
    return cfg

def load_posts(mode):
    source=json.loads((ROOT/"posts.json").read_text(encoding="utf-8"))
    assert len(source)==6 and len({p["id"] for p in source})==6
    assert [sum(p["length"]==x for p in source) for x in ("long","medium","short")]==[2,2,2]
    for p in source:
        for key in ("before","after_demo","question","correct","incorrect"):
            assert isinstance(p[key],str) and p[key].strip(), f"{p['id']} の {key} が未設定です。"
        assert len({p["correct"],p["incorrect"],UNKNOWN})==3
        if mode in ("pilot","experiment"):
            assert p.get("after","").strip(), f"{p['id']} のGemini出力が未登録です。"
            meta=p.get("gemini",{})
            assert meta.get("model") and meta.get("date") and meta.get("checked") is True, f"{p['id']} の生成条件・確認が未登録です。"
        p["after_used"]=p["after"] if mode in ("pilot","experiment") else p["after_demo"]
        p["after_origin"]="gemini_supplied" if mode in ("pilot","experiment") else "chatgpt_demo"
    return source

def material_hash(posts, cfg):
    # Identify the exact displayed materials, question alternatives, and protocol.
    data={"posts":[{k:p[k] for k in ("id","length","before","after_used","question","correct","incorrect","after_origin","gemini")} for p in posts],
          "mode":cfg["mode"],"display_ms":cfg["display_ms"], "display_height_px":cfg["display_height_px"],"protocol_version":cfg["protocol_version"]}
    raw=json.dumps(data,ensure_ascii=False,sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def assign(posts, group, rng=None):
    rng=rng or random.SystemRandom()
    order=[]
    for length in ("long","medium","short"):
        subset=[p for p in posts if p["length"]==length]
        for index,p in enumerate(subset):
            condition="before" if (index+(group=="B"))%2==0 else "after"
            opts=[p["correct"],p["incorrect"]]; rng.shuffle(opts);opts.append(UNKNOWN)
            order.append({"id":p["id"],"condition":condition,"options":opts})
    rng.shuffle(order)
    return order

def score(p,a):
    if a==p["correct"]:return "correct"
    if a==p["incorrect"]:return "incorrect"
    if a==UNKNOWN:return "unknown"
    raise ValueError("不正な回答")

def timing_valid(event,cfg):
    try:
        elapsed=int(event["elapsed_ms"])
        # Preregister this tolerance as a technical check, not a reading-performance exclusion.
        return (not event["interrupted"] and event["requested_ms"]==cfg["display_ms"]
                and event["view_height_px"]>0 and cfg["display_ms"]-150<=elapsed<=cfg["display_ms"]+1000)
    except (ValueError,KeyError,TypeError):
        return False

PART_FIELDS=["participant_id","group_id","mode","protocol_version","material_hash","started_at","status","completed_at","age_range","sns_frequency","platforms","long_reading","link_check","other_sources"]
TRIAL_FIELDS=["participant_id","group_id","mode","protocol_version","material_hash","post_id","length_group","topic","condition","presentation_order","original_chars","shown_chars","generation_origin","gemini_model","factual_review","option_order","impression","comprehension_answer","comprehension_result","is_correct","confidence","recheck","reading_range","target_ms","elapsed_ms","interrupted","timing_valid","view_height_px","view_width_px","content_height_px","viewport_width_px","max_scroll_px","scroll_fraction","question_response_seconds","saved_at"]

def db_path(mode):
    folder=ROOT/"data";folder.mkdir(exist_ok=True)
    return folder/f"results_{mode}.sqlite3"

def connect(mode):
    con=sqlite3.connect(db_path(mode),timeout=15)
    con.execute("PRAGMA busy_timeout=15000")
    con.execute("CREATE TABLE IF NOT EXISTS participants ("+",".join(f'"{x}" TEXT' for x in PART_FIELDS)+", PRIMARY KEY(participant_id))")
    con.execute("CREATE TABLE IF NOT EXISTS trials ("+",".join(f'"{x}" TEXT' for x in TRIAL_FIELDS)+", PRIMARY KEY(participant_id,post_id))")
    return con

def insert(con,table,fields,row):
    con.execute(f"INSERT OR IGNORE INTO {table} ("+",".join(fields)+") VALUES ("+",".join("?" for _ in fields)+")",[row.get(f) for f in fields])

def _local_start_participant(mode,row):
    with connect(mode) as con:insert(con,"participants",PART_FIELDS,row)

def _local_save_trial(mode,row):
    with connect(mode) as con:insert(con,"trials",TRIAL_FIELDS,row)

def _local_complete_participant(mode,pid,answers):
    with connect(mode) as con:
        count=con.execute("SELECT COUNT(*) FROM trials WHERE participant_id=?",(pid,)).fetchone()[0]
        if count!=6:raise ValueError("6件の投稿回答がそろっていません。")
        keys=["age_range","sns_frequency","platforms","long_reading","link_check","other_sources"]
        con.execute("UPDATE participants SET status='complete',completed_at=?, "+",".join(f"{k}=?" for k in keys)+" WHERE participant_id=?",[iso_now(),*[answers.get(k) for k in keys],pid])

def _local_withdraw(mode,pid):
    with connect(mode) as con:
        con.execute("DELETE FROM trials WHERE participant_id=?",(pid,))
        con.execute("DELETE FROM participants WHERE participant_id=?",(pid,))

def _local_export(mode,dest):
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    with connect(mode) as con:
        con.row_factory=sqlite3.Row
        for table,fields in (("participants",PART_FIELDS),("trials",TRIAL_FIELDS)):
            rows=con.execute(f"SELECT * FROM {table} ORDER BY participant_id"+(",presentation_order+0" if table=="trials" else "")).fetchall()
            with (dest/f"{mode}_{table}.csv").open("w",encoding="utf-8-sig",newline="") as file:
                w=csv.DictWriter(file,fields);w.writeheader();w.writerows(dict(row) for row in rows)
        # A joined, pre-filtered dataset for descriptive analysis.
        rows=con.execute("SELECT t.*,p.age_range,p.sns_frequency,p.platforms,p.long_reading,p.link_check,p.other_sources FROM trials t JOIN participants p ON t.participant_id=p.participant_id WHERE p.status='complete' AND t.timing_valid='1' ORDER BY t.participant_id,t.presentation_order+0").fetchall()
        with (dest/f"{mode}_analysis.csv").open("w",encoding="utf-8-sig",newline="") as file:
            fields=TRIAL_FIELDS+["age_range","sns_frequency","platforms","long_reading","link_check","other_sources"]
            w=csv.DictWriter(file,fields);w.writeheader();w.writerows(dict(row) for row in rows)


def storage_mode():
    return read_settings()["storage"]

def start_participant(mode,row):
    if storage_mode()=="supabase":
        return cloud_store.start(mode,row,PART_FIELDS)
    return _local_start_participant(mode,row)

def save_trial(mode,row):
    if storage_mode()=="supabase":
        return cloud_store.trial(mode,row,TRIAL_FIELDS)
    return _local_save_trial(mode,row)

def complete_participant(mode,pid,answers):
    if storage_mode()=="supabase":
        return cloud_store.complete(mode,pid,answers,iso_now())
    return _local_complete_participant(mode,pid,answers)

def withdraw(mode,pid):
    if storage_mode()=="supabase":
        return cloud_store.withdraw(mode,pid)
    return _local_withdraw(mode,pid)

def export(mode,dest,source=None):
    if (source or storage_mode())=="sqlite":
        return _local_export(mode,dest)
    # Fetch each mode separately. Export after submissions have stopped.
    participants=cloud_store.fetch(cloud_store.PART,mode)
    trials=cloud_store.fetch(cloud_store.TRIAL,mode)
    trials.sort(key=lambda r:(r["participant_id"],int(r["presentation_order"] or 0)))
    habits=["age_range","sns_frequency","platforms","long_reading","link_check","other_sources"]
    complete={p["participant_id"]:p for p in participants if p["status"]=="complete"}
    analysis=[{**r,**{k:complete[r["participant_id"]].get(k) for k in habits}}
              for r in trials if r["participant_id"] in complete and r["timing_valid"]=="1"]
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    for name,fields,rows in (("participants",PART_FIELDS,participants),("trials",TRIAL_FIELDS,trials),("analysis",TRIAL_FIELDS+habits,analysis)):
        path=dest/f"{mode}_{name}.csv"
        tmp=path.with_suffix(".csv.tmp")
        with tmp.open("w",encoding="utf-8-sig",newline="") as file:
            w=csv.DictWriter(file,fields,extrasaction="ignore");w.writeheader();w.writerows(rows)
        tmp.replace(path)
    return {"participants":len(participants),"complete":len(complete),"trials":len(trials),"analysis":len(analysis)}
