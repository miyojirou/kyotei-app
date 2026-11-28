import streamlit as st
import requests
from bs4 import BeautifulSoup
import pandas as pd
import datetime
import time
import re

st.set_page_config(page_title="自分専用 競艇予想", layout="centered")
st.title("🚤 自分専用 競艇予想AI")

VENUES = {
    "01": "桐生", "02": "戸田", "03": "江戸川", "04": "平和島", "05": "多摩川", "06": "浜名湖",
    "07": "蒲郡", "08": "常滑", "09": "津", "10": "三国", "11": "びわこ", "12": "住之江",
    "13": "尼崎", "14": "鳴門", "15": "丸亀", "16": "児島", "17": "宮島", "18": "徳山",
    "19": "下関", "20": "若松", "21": "芦屋", "22": "福岡", "23": "唐津", "24": "大村"
}

col1, col2 = st.columns(2)
with col1:
    jcd = st.selectbox("競艇場", list(VENUES.keys()), format_func=lambda x: f"{x}: {VENUES[x]}", index=14)
with col2:
    rno = st.selectbox("レース番号", range(1, 13), format_func=lambda x: f"{x}R")

date = st.date_input("開催日", datetime.date.today())

def get_racelist(jcd, rno, date_str):
    domain = "www." + "boatrace" + ".jp"
    path = "/owpc/pc/race/racelist"
    url = f"https://{domain}{path}?rno={rno}&jcd={jcd}&hd={date_str}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"
    }
    
    res = None
    for _ in range(2):
        try:
            res = requests.get(url, headers=headers, timeout=25)
            break
        except Exception:
            time.sleep(2)
            
    if res is None:
        return "TIMEOUT"
        
    res.encoding = res.apparent_encoding
    soup = BeautifulSoup(res.text, "html.parser")
    
    tbodies = soup.select("tbody.is-fs12")
    if len(tbodies) < 6:
        tbodies = [tb for tb in soup.select("div.table1 table tbody") if len(tb.select("td")) >= 5]
    if len(tbodies) < 6:
        return None
        
    data = []
    course_bonus = [3.0, 1.2, 1.0, 0.8, 0.4, 0.2]
    
    for i, tbody in enumerate(tbodies[:6]):
        name_el = tbody.select_one("div.is-fs18 a") or tbody.select_one("a[href*='toban']")
        name = name_el.text.strip().replace("\u3000", " ") if name_el else f"選手{i+1}"
        
        tds = tbody.select("td.is-lineH2")
        win_rate = 5.0
        motor_rate = 30.0
        avg_st = 0.17
        
        if len(tds) >= 4:
            # 1番目の枠：平均ST（0.15などの形式）
            st_text = tds[0].get_text(" ", strip=True)
            nums_st = re.findall(r"0\.\d{2}", st_text)
            if nums_st:
                avg_st = float(nums_st[0])
                
            # 2番目の枠：全国勝率（最初の小数）
            win_text = tds[1].get_text(" ", strip=True)
            nums_win = re.findall(r"\d+\.\d+", win_text)
            if nums_win:
                win_rate = float(nums_win[0])
                
            # 4番目の枠：モーター2連率（モーター番号の次に来る最初の小数）
            motor_text = tds[3].get_text(" ", strip=True)
            nums_motor = re.findall(r"\d+\.\d+", motor_text)
            if nums_motor:
                motor_rate = float(nums_motor[0])
                
        st_bonus = (0.17 - avg_st) * 30.0
        score = round(win_rate * 1.5 + (motor_rate * 0.1) + course_bonus[i] + st_bonus, 2)
        
        data.append({
            "枠": i + 1,
            "選手名": name,
            "平均ST": f"{avg_st:.2f}",
            "全国勝率": win_rate,
            "モーター2連率": f"{motor_rate}%",
            "予想スコア": score
        })
    return pd.DataFrame(data)

if st.button("予想を実行する", type="primary", use_container_width=True):
    date_str = date.strftime("%Y%m%d")
    with st.spinner("公式データを取得中..."):
        df = get_racelist(jcd, rno, date_str)
        
    if isinstance(df, str) and df == "TIMEOUT":
        st.error("公式サイトの応答が混み合っています。少し待ってからもう一度ボタンを押してください。")
    elif df is not None:
        ranked = df.sort_values(by="予想スコア", ascending=False).reset_index(drop=True)
        top1 = int(ranked.loc[0, "枠"])
        top2 = int(ranked.loc[1, "枠"])
        top3 = int(ranked.loc[2, "枠"])
        st.subheader("🎯 AI推奨フォーカス")
        st.success(f"**3連単 本線:** {top1} - {top2} - {top3} / {top1} - {top3} - {top2}")
        st.info(f"**2連単 抑え:** {top1} - {top2} / {top1} - {top3}")
        st.subheader("📊 出走表＆予想スコア")
        st.dataframe(df, hide_index=True, use_container_width=True)
    else:
        st.warning("データが見つかりませんでした。開催日やレース番号を確認してください。")
