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

def fetch_soup(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"
    }
    for _ in range(2):
        try:
            res = requests.get(url, headers=headers, timeout=25)
            res.encoding = res.apparent_encoding
            return BeautifulSoup(res.text, "html.parser")
        except Exception:
            time.sleep(2)
    return None

def get_zenken_map(jcd, date_str):
    domain = "www." + "boatrace" + ".jp"
    url = f"https://{domain}/owpc/pc/race/rankingmotor?jcd={jcd}&hd={date_str}"
    soup = fetch_soup(url)
    zenken_map = {}
    if soup is None:
        return zenken_map
    for tr in soup.select("div.table1 table tbody tr"):
        tds = tr.select("td")
        if len(tds) >= 5:
            row_text = tr.get_text(" ", strip=True)
            toban_m = re.search(r"\b\d{4}\b", row_text)
            time_m = re.search(r"\b[67]\.\d{2}\b", tds[-1].get_text(strip=True))
            if toban_m and time_m:
                zenken_map[toban_m.group(0)] = float(time_m.group(0))
    return zenken_map

def get_racelist(jcd, rno, date_str):
    domain = "www." + "boatrace" + ".jp"
    url = f"https://{domain}/owpc/pc/race/racelist?rno={rno}&jcd={jcd}&hd={date_str}"
    soup = fetch_soup(url)
    if soup is None:
        return "TIMEOUT"

    tbodies = soup.select("tbody.is-fs12")
    if len(tbodies) < 6:
        tbodies = [tb for tb in soup.select("div.table1 table tbody") if len(tb.select("td")) >= 5]
    if len(tbodies) < 6:
        return None

    zenken_map = get_zenken_map(jcd, date_str)
    data = []
    course_bonus = [3.0, 1.2, 1.0, 0.8, 0.4, 0.2]

    for i, tbody in enumerate(tbodies[:6]):
        name_el = tbody.select_one("div.is-fs18 a") or tbody.select_one("a[href*='toban']")
        name = name_el.text.strip().replace("\u3000", " ") if name_el else f"選手{i+1}"

        toban_m = re.search(r"\b\d{4}\b", tbody.get_text(" ", strip=True))
        toban = toban_m.group(0) if toban_m else ""
        zenken = zenken_map.get(toban)

        tds = tbody.select("td.is-lineH2")
        win_rate = 5.0
        motor_rate = 30.0
        avg_st = 0.17

        if len(tds) >= 4:
            nums_st = re.findall(r"0\.\d{2}", tds[0].get_text(" ", strip=True))
            if nums_st:
                avg_st = float(nums_st[0])

            nums_win = re.findall(r"\d+\.\d+", tds[1].get_text(" ", strip=True))
            if nums_win:
                win_rate = float(nums_win[0])

            nums_motor = re.findall(r"\d+\.\d+", tds[3].get_text(" ", strip=True))
            if nums_motor:
                motor_rate = float(nums_motor[0])

        st_bonus = (0.17 - avg_st) * 30.0
        zenken_bonus = (6.75 - zenken) * 15.0 if zenken is not None else 0.0
        score = round(win_rate * 1.5 + (motor_rate * 0.1) + course_bonus[i] + st_bonus + zenken_bonus, 2)

        data.append({
            "枠": i + 1,
            "選手名": name,
            "前検": f"{zenken:.2f}" if zenken is not None else "-",
            "平均ST": f"{avg_st:.2f}",
            "勝率": win_rate,
            "モーター": f"{motor_rate}%",
            "スコア": score
        })
    return pd.DataFrame(data)

if st.button("予想を実行する", type="primary", use_container_width=True):
    date_str = date.strftime("%Y%m%d")
    with st.spinner("出走表と前検タイムを取得中..."):
        df = get_racelist(jcd, rno, date_str)

    if isinstance(df, str) and df == "TIMEOUT":
        st.error("公式サイトの応答が混み合っています。少し待ってからもう一度ボタンを押してください。")
    elif df is not None:
        ranked = df.sort_values(by="スコア", ascending=False).reset_index(drop=True)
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
