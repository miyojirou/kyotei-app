import streamlit as st
import requests
from bs4 import BeautifulSoup
import pandas as pd
import datetime
import time
import re

st.set_page_config(page_title="自分専用 競艇予想", layout="wide")
st.title("🚤 自分専用 競艇予想AI")

VENUES = {
    "01": "桐生", "02": "戸田", "03": "江戸川", "04": "平和島", "05": "多摩川", "06": "浜名湖",
    "07": "蒲郡", "08": "常滑", "09": "津", "10": "三国", "11": "びわこ", "12": "住之江",
    "13": "尼崎", "14": "鳴門", "15": "丸亀", "16": "児島", "17": "宮島", "18": "徳山",
    "19": "下関", "20": "若松", "21": "芦屋", "22": "福岡", "23": "唐津", "24": "大村"
}

col1, col2, col3, col4 = st.columns([2, 1.5, 2, 2])
with col1:
    jcd = st.selectbox("競艇場", list(VENUES.keys()), format_func=lambda x: f"{x}:{VENUES[x]}", index=14)
with col2:
    rno = st.selectbox("R", range(1, 13), format_func=lambda x: f"{x}R")
with col3:
    date = st.date_input("開催日", datetime.date.today() - datetime.timedelta(days=1))
with col4:
    st.write("")
    st.write("")
    run_btn = st.button("予想を実行する", type="primary", use_container_width=True)

def fetch_soup(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
        "Referer": "https://boatrace.jp"
    }
    for _ in range(2):
        try:
            time.sleep(0.6)
            res = requests.get(url, headers=headers, timeout=25)
            res.encoding = res.apparent_encoding
            return BeautifulSoup(res.text, "html.parser")
        except Exception:
            time.sleep(1.5)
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
            last_td = tds.pop()
            time_m = re.search(r"\b\.\d{2}\b", last_td.get_text(strip=True))
            if toban_m and time_m:
                zenken_map[toban_m.group(0)] = float(time_m.group(0))
    return zenken_map

def get_beforeinfo(jcd, rno, date_str):
    domain = "www." + "boatrace" + ".jp"
    url = f"https://{domain}/owpc/pc/race/beforeinfo?rno={rno}&jcd={jcd}&hd={date_str}"
    soup = fetch_soup(url)
    tenji_map = {}
    course_map = {}
    formation_str = ""
    if soup is None:
        return tenji_map, course_map, formation_str

    tbodies = soup.select("tbody.is-fs12")
    if len(tbodies) < 6:
        tbodies = [tb for tb in soup.select("div.table1 table tbody") if len(tb.select("td")) >= 5]
    for i, tbody in enumerate(tbodies[:6]):
        row_txt = tbody.get_text(" ", strip=True)
        tenji_m = re.search(r"\b\.\d{2}\b", row_txt)
        if tenji_m:
            tenji_map[i + 1] = float(tenji_m.group(0))

    st_table = None
    for tbl in soup.select("div.table1 table"):
        if "スタート展示" in tbl.get_text() or "is-w495" in " ".join(tbl.get("class", [])):
            if len(tbl.select("tbody tr")) >= 6:
                st_table = tbl
                break

    if st_table is not None:
        slow_list = []
        dash_list = []
        for idx, tr in enumerate(st_table.select("tbody tr")[:6]):
            waku_el = tr.select_one("span[class*='table1_boatImage1Number']") or tr.select_one("td span")
            if waku_el and waku_el.text.strip().isdigit():
                waku_num = int(waku_el.text.strip())
                course_map[waku_num] = idx + 1
                td_el = tr.select_one("td")
                td_class = " ".join(td_el.get("class", [])) if td_el else ""
                if len(dash_list) == 0:
                    slow_list.append(str(waku_num))
                    if "is-borderBottom" in td_class or "border" in td_class.lower():
                        dash_list.append("")
                else:
                    dash_list.append(str(waku_num))
        dash_clean = [x for x in dash_list if x != ""]
        if slow_list and dash_clean:
            formation_str = f"{''.join(slow_list)}/{''.join(dash_clean)}"
        elif slow_list:
            formation_str = "".join(slow_list)

    return tenji_map, course_map, formation_str

def get_raceresult(jcd, rno, date_str):
    domain = "www." + "boatrace" + ".jp"
    url = f"https://{domain}/owpc/pc/race/raceresult?rno={rno}&jcd={jcd}&hd={date_str}"
    soup = fetch_soup(url)
    if soup is None:
        return None

    rank_rows = soup.select("div.table1 table.is-w495 tbody tr")
    if len(rank_rows) < 3:
        return None

    top3_waku = []
    for tr in rank_rows[:3]:
        tds = tr.select("td")
        if len(tds) >= 2:
            _, td_waku, *_ = tds
            w_txt = td_waku.get_text(strip=True)
            if w_txt.isdigit():
                top3_waku.append(int(w_txt))

    if len(top3_waku) < 3:
        return None

    pay_3t = "-"
    pay_2t = "-"
    kimarite = "-"

    for tr in soup.select("div.table1 table tbody tr"):
        row_txt = tr.get_text(" ", strip=True)
        if "3連単" in row_txt and pay_3t == "-":
            yen_m = re.search(r"¥[\d,]+", row_txt)
            if yen_m:
                pay_3t = yen_m.group(0)
        elif "2連単" in row_txt and pay_2t == "-":
            yen_m = re.search(r"¥[\d,]+", row_txt)
            if yen_m:
                pay_2t = yen_m.group(0)

    for tbl in soup.select("div.table1 table"):
        if "決まり手" in tbl.get_text():
            td_k = tbl.select_one("tbody td")
            if td_k and td_k.get_text(strip=True):
                kimarite = td_k.get_text(strip=True)
                break

    w1, w2, w3 = top3_waku
    return {
        "order_3t": f"{w1}-{w2}-{w3}",
        "order_2t": f"{w1}-{w2}",
        "pay_3t": pay_3t,
        "pay_2t": pay_2t,
        "kimarite": kimarite
    }

def get_racelist(jcd, rno, date_str):
    domain = "www." + "boatrace" + ".jp"
    url = f"https://{domain}/owpc/pc/race/racelist?rno={rno}&jcd={jcd}&hd={date_str}"
    soup = fetch_soup(url)
    if soup is None:
        return "TIMEOUT", ""

    tbodies = soup.select("tbody.is-fs12")
    if len(tbodies) < 6:
        tbodies = [tb for tb in soup.select("div.table1 table tbody") if len(tb.select("td")) >= 5]
    if len(tbodies) < 6:
        return None, ""

    zenken_map = get_zenken_map(jcd, date_str)
    tenji_map, course_map, formation_str = get_beforeinfo(jcd, rno, date_str)
    data = []
    course_bonus = [4.2, 1.3, 1.0, 0.8, 0.4, 0.2]
    rank_bonus_map = {"A1": 1.2, "A2": 0.6, "B1": 0.0, "B2": -0.8}

    for i, tbody in enumerate(tbodies[:6]):
        waku = i + 1
        row_all_txt = tbody.get_text(" ", strip=True)

        name_el = tbody.select_one("div.is-fs18 a") or tbody.select_one("a[href*='toban']")
        name = name_el.text.strip().replace("\u3000", " ") if name_el else f"選手{waku}"

        rank_m = re.search(r"\b(A1|A2|B1|B2)\b", row_all_txt)
        r_class = rank_m.group(1) if rank_m else "B1"

        toban_m = re.search(r"\b\d{4}\b", row_all_txt)
        toban = toban_m.group(0) if toban_m else ""
        zenken = zenken_map.get(toban)
        tenji = tenji_map.get(waku)
        actual_course = course_map.get(waku, waku)

        tds = tbody.select("td.is-lineH2")
        win_rate = 5.0
        motor_rate = 30.0
        avg_st = 0.17

        if len(tds) >= 4:
            td0, td1, _, td3, *_ = tds
            nums_st = re.findall(r"0\.\d{2}", td0.get_text(" ", strip=True))
            if nums_st:
                avg_st = float(nums_st.pop(0))

            nums_win = re.findall(r"\d+\.\d+", td1.get_text(" ", strip=True))
            if nums_win:
                win_rate = float(nums_win.pop(0))

            nums_motor = re.findall(r"\d+\.\d+", td3.get_text(" ", strip=True))
            if nums_motor:
                motor_rate = float(nums_motor.pop(0))

        st_bonus = (0.17 - avg_st) * 30.0
        zenken_bonus = (6.75 - zenken) * 15.0 if zenken is not None else 0.0
        tenji_bonus = (6.75 - tenji) * 25.0 if tenji is not None else 0.0
        r_bonus = rank_bonus_map.get(r_class, 0.0)
        c_bonus = course_bonus[actual_course - 1] if 1 <= actual_course <= 6 else course_bonus[i]

        power_raw = win_rate * 1.5 + (motor_rate * 0.1) + r_bonus + st_bonus + zenken_bonus + tenji_bonus
        ability_index = round(power_raw * 4.5, 1)
        score = round(power_raw + c_bonus, 2)

        data.append({
            "枠": waku,
            "展進": f"{actual_course}コ" if waku in course_map else "-",
            "級": r_class,
            "選手名": name,
            "能力指数": ability_index,
            "展示": f"{tenji:.2f}" if tenji is not None else "-",
            "モーター": f"{motor_rate}%",
            "前検": f"{zenken:.2f}" if zenken is not None else "-",
            "平均ST": f"{avg_st:.2f}",
            "勝率": win_rate,
            "スコア": score
        })
    return pd.DataFrame(data), formation_str

def render_result_box(result_data):
    if result_data is None:
        st.info("⏳ レース確定前（または未開催）のため、結果はまだありません。")
        return
    o3 = result_data["order_3t"]
    km = result_data["kimarite"]
    p3 = result_data["pay_3t"]
    p2 = result_data["pay_2t"]
    st.warning(f"**確定着順:** {o3}（決まり手: {km}） ｜ **3連単:** {p3} ｜ **2連単:** {p2}")

if run_btn:
    date_str = date.strftime("%Y%m%d")
    with st.spinner("全データを取得中..."):
        df, formation_str = get_racelist(jcd, rno, date_str)
        result_data = get_raceresult(jcd, rno, date_str)

    if isinstance(df, str) and df == "TIMEOUT":
        st.error("公式サイトの応答が混み合っています。少し待ってからもう一度ボタンを押してください。")
    elif df is not None:
        ranked = df.sort_values(by="スコア", ascending=False).reset_index(drop=True)
        top1 = int(ranked.loc[0, "枠"])
        top2 = int(ranked.loc[1, "枠"])
        top3 = int(ranked.loc[2, "枠"])

        st.subheader("🎯 AI推奨フォーカス")
