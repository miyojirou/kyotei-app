import datetime
import re
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests
import streamlit as st
from bs4 import BeautifulSoup

st.set_page_config(page_title="自分専用 競艇予想", layout="wide")
st.title("🚤 自分専用 競艇予想AI")

BASE = "https://www.boatrace.jp/owpc/pc/race"

VENUES = {
    "01": "桐生", "02": "戸田", "03": "江戸川", "04": "平和島", "05": "多摩川", "06": "浜名湖",
    "07": "蒲郡", "08": "常滑", "09": "津", "10": "三国", "11": "びわこ", "12": "住之江",
    "13": "尼崎", "14": "鳴門", "15": "丸亀", "16": "児島", "17": "宮島", "18": "徳山",
    "19": "下関", "20": "若松", "21": "芦屋", "22": "福岡", "23": "唐津", "24": "大村",
}

# 展示タイム・前検タイムは 6.xx〜7.xx 程度。小数点以下だけ拾う不具合を避けるため整数部ごと拾う
TIME_RE = re.compile(r"(?<![\d.])([5-8]\.\d{2})(?!\d)")


def clean_str(s):
    if not s:
        return "-"
    return re.sub(r"\s+", " ", str(s)).strip()


@st.cache_resource
def get_cache():
    return {}


@st.cache_resource
def get_session():
    sess = requests.Session()
    sess.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
        "Referer": "https://www.boatrace.jp/",
    })
    return sess


def fetch_html(url):
    """5分キャッシュ。スレッドから呼んでも安全。失敗時は例外(失敗は保存しない)"""
    cache = get_cache()
    hit = cache.get(url)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    last_err = None
    for _ in range(3):
        try:
            res = get_session().get(url, timeout=20)
            if res.status_code != 200:
                raise RuntimeError(f"HTTP {res.status_code}")
            res.encoding = "utf-8"
            cache[url] = (time.time(), res.text)
            return res.text
        except Exception as e:  # noqa
            last_err = e
            time.sleep(0.8)
    raise last_err


def fetch_soup(url):
    try:
        return BeautifulSoup(fetch_html(url), "html.parser")
    except Exception:
        return None


def get_tbodies(soup):
    tbodies = soup.select("tbody.is-fs12")
    if len(tbodies) < 6:
        tbodies = [tb for tb in soup.select("div.table1 table tbody") if len(tb.select("td")) >= 5]
    return tbodies


def get_zenken_map(jcd, date_str):
    """モーターランキングページから登番→前検タイムを取る(取れなければ空)"""
    soup = fetch_soup(f"{BASE}/rankingmotor?jcd={jcd}&hd={date_str}")
    zenken_map = {}
    if soup is None:
        return zenken_map
    for tr in soup.select("div.table1 table tbody tr"):
        tds = tr.select("td")
        if len(tds) < 5:
            continue
        a = tr.select_one("a[href*='toban']")
        toban = None
        if a:
            m = re.search(r"toban=(\d{4})", a.get("href", ""))
            toban = m.group(1) if m else None
        if toban is None:
            m = re.search(r"(?<!\d)\d{4}(?!\d)", clean_str(tr.get_text(" ", strip=True)))
            toban = m.group(0) if m else None
        t = TIME_RE.search(clean_str(tds[-1].get_text(" ", strip=True)))
        if toban and t:
            zenken_map[toban] = float(t.group(1))
    return zenken_map


def get_beforeinfo(jcd, rno, date_str):
    soup = fetch_soup(f"{BASE}/beforeinfo?rno={rno}&jcd={jcd}&hd={date_str}")
    tenji_map, course_map, formation_str = {}, {}, "取得なし"
    if soup is None:
        return tenji_map, course_map, formation_str

    for i, tbody in enumerate(get_tbodies(soup)[:6]):
        t = TIME_RE.search(clean_str(tbody.get_text(" ", strip=True)))
        if t:
            tenji_map[i + 1] = float(t.group(1))

    st_table = None
    for tbl in soup.select("div.table1 table"):
        if "スタート展示" in tbl.get_text() or "is-w495" in " ".join(tbl.get("class", [])):
            if len(tbl.select("tbody tr")) >= 6:
                st_table = tbl
                break

    if st_table is not None:
        slow_list, dash_list = [], []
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


def get_raceresult_text(jcd, rno, date_str):
    not_yet = "レース確定前(または未開催)のため、結果はまだありません。"
    soup = fetch_soup(f"{BASE}/raceresult?rno={rno}&jcd={jcd}&hd={date_str}")
    if soup is None:
        return not_yet

    rank_rows = soup.select("div.table1 table.is-w495 tbody tr")
    if len(rank_rows) < 3:
        return not_yet

    top3 = []
    for tr in rank_rows[:3]:
        tds = tr.select("td")
        if len(tds) >= 2:
            w = clean_str(tds[1].get_text(strip=True))
            if w.isdigit():
                top3.append(int(w))
    if len(top3) < 3:
        return not_yet

    pay = {"3連単": "-", "2連単": "-"}
    for tr in soup.select("div.table1 table tbody tr"):
        row = clean_str(tr.get_text(" ", strip=True))
        for key in pay:
            if key in row and pay[key] == "-":
                m = re.search(r"[¥￥]\s*([\d,]+)", row)
                if m:
                    pay[key] = f"{m.group(1)}円"

    kimarite = "-"
    for tbl in soup.select("div.table1 table"):
        if "決まり手" in tbl.get_text():
            td_k = tbl.select_one("tbody td")
            if td_k:
                kimarite = clean_str(td_k.get_text(strip=True))
            break

    return (f"確定着順: {top3[0]}-{top3[1]}-{top3[2]} (決まり手: {kimarite})  |  "
            f"3連単: {pay['3連単']}  |  2連単: {pay['2連単']}")


def get_racelist(jcd, rno, date_str, zenken_map=None):
    soup = fetch_soup(f"{BASE}/racelist?rno={rno}&jcd={jcd}&hd={date_str}")
    if soup is None:
        return None, ""
    tbodies = get_tbodies(soup)
    if len(tbodies) < 6:
        return None, ""

    if zenken_map is None:
        zenken_map = get_zenken_map(jcd, date_str)
    tenji_map, course_map, formation_str = get_beforeinfo(jcd, rno, date_str)

    course_bonus = [4.2, 1.3, 1.0, 0.8, 0.4, 0.2]
    rank_bonus_map = {"A1": 1.2, "A2": 0.6, "B1": 0.0, "B2": -0.8}
    data = []

    for i, tbody in enumerate(tbodies[:6]):
        waku = i + 1
        row_all_txt = clean_str(tbody.get_text(" ", strip=True))

        name_el = tbody.select_one("div.is-fs18 a") or tbody.select_one("a[href*='toban']")
        name = clean_str(name_el.text.replace("\u3000", " ")) if name_el else f"選手{waku}"

        rank_m = re.search(r"\b(A1|A2|B1|B2)\b", row_all_txt)
        r_class = rank_m.group(1) if rank_m else "B1"

        toban = ""
        a = tbody.select_one("a[href*='toban']")
        if a:
            m = re.search(r"toban=(\d{4})", a.get("href", ""))
            toban = m.group(1) if m else ""
        if not toban:
            m = re.search(r"(?<!\d)\d{4}(?!\d)", row_all_txt)
            toban = m.group(0) if m else ""

        zenken = zenken_map.get(toban)
        tenji = tenji_map.get(waku)
        actual_course = course_map.get(waku, waku)

        tds = tbody.select("td.is-lineH2")
        win_rate, motor_rate, avg_st = 5.0, 30.0, 0.17
        if len(tds) >= 4:
            nums_st = re.findall(r"0\.\d{2}", clean_str(tds[0].get_text(" ", strip=True)))
            if nums_st:
                avg_st = float(nums_st[0])
            nums_win = re.findall(r"\d+\.\d+", clean_str(tds[1].get_text(" ", strip=True)))
            if nums_win:
                win_rate = float(nums_win[0])
            nums_motor = re.findall(r"\d+\.\d+", clean_str(tds[3].get_text(" ", strip=True)))
            if nums_motor:
                motor_rate = float(nums_motor[0])

        st_bonus = (0.17 - avg_st) * 30.0
        zenken_bonus = (6.75 - zenken) * 15.0 if zenken is not None else 0.0
        tenji_bonus = (6.75 - tenji) * 25.0 if tenji is not None else 0.0
        r_bonus = rank_bonus_map.get(r_class, 0.0)
        c_bonus = course_bonus[actual_course - 1] if 1 <= actual_course <= 6 else course_bonus[i]

        power_raw = win_rate * 1.5 + motor_rate * 0.1 + r_bonus + st_bonus + zenken_bonus + tenji_bonus
        data.append({
            "枠": waku,
            "展進": f"{actual_course}コ" if waku in course_map else "-",
            "級": r_class,
            "選手名": name,
            "能力指数": round(power_raw * 4.5, 1),
            "展示": f"{tenji:.2f}" if tenji is not None else "-",
            "モーター": f"{motor_rate}%",
            "前検": f"{zenken:.2f}" if zenken is not None else "-",
            "平均ST": f"{avg_st:.2f}",
            "勝率": win_rate,
            "スコア": round(power_raw + c_bonus, 2),
        })
    return pd.DataFrame(data), formation_str


# ---------------- UI ----------------
col1, col2 = st.columns(2)
with col1:
    jcd = st.selectbox("競艇場", list(VENUES.keys()),
                       format_func=lambda x: f"{x}:{VENUES[x]}", index=14)
with col2:
    date = st.date_input("開催日", datetime.date.today())
date_str = date.strftime("%Y%m%d")

tab1, tab2 = st.tabs(["単レース予想", "全R一括(1号艇が飛びそうなレース)"])

with tab1:
    rno = st.selectbox("レース番号", range(1, 13), format_func=lambda x: f"{x}R")
    if st.button("予想を実行する", type="primary", use_container_width=True, key="single"):
        with st.spinner("データ取得中..."):
            with ThreadPoolExecutor(max_workers=3) as ex:
                f_list = ex.submit(get_racelist, jcd, rno, date_str)
                f_res = ex.submit(get_raceresult_text, jcd, rno, date_str)
                df, formation_str = f_list.result()
                result_text = f_res.result()
        if df is None:
            st.warning("データが見つかりませんでした。開催場・開催日・レース番号を確認してください。")
        else:
            ranked = df.sort_values(by="スコア", ascending=False).reset_index(drop=True)
            t1, t2, t3 = (int(ranked.loc[k, "枠"]) for k in range(3))
            st.subheader("🎯 AI推奨フォーカス")
            st.text(f"スタート展示 進入隊形: {formation_str}")
            st.text(f"3連単 本線: {t1}-{t2}-{t3} / {t1}-{t3}-{t2}  |  "
                    f"2連単 抑え: {t1}-{t2} / {t1}-{t3}")
            st.subheader("📊 出走表スコア")
            st.dataframe(ranked, use_container_width=True, hide_index=True)
            st.subheader("🏁 レース結果")
            st.info(result_text)

with tab2:
    st.caption("1号艇のスコア順位が低い・他艇との差が大きいレースを「飛び候補」として表示します。"
               "展示情報は直前にならないと出ないので、レース直前に再実行すると精度が上がります。")
    if st.button("12Rまとめて判定", type="primary", use_container_width=True, key="scan"):
        zenken_map = get_zenken_map(jcd, date_str)
        rows = []
        bar = st.progress(0.0, text="取得中...")
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(get_racelist, jcd, r, date_str, zenken_map) for r in range(1, 13)]
            results = []
            for k, f in enumerate(futs):
                results.append(f.result())
                bar.progress((k + 1) / 12)
        for r, (df, _) in zip(range(1, 13), results):
            if df is None:
                rows.append({"R": f"{r}R", "判定": "データなし"})
                continue
            ranked = df.sort_values(by="スコア", ascending=False).reset_index(drop=True)
            b1 = df[df["枠"] == 1].iloc[0]
            b1_rank = int(ranked.index[ranked["枠"] == 1][0]) + 1
            gap = round(float(ranked.loc[0, "スコア"]) - float(b1["スコア"]), 2)
            if b1_rank >= 3 or gap >= 3.0:
                verdict = "🔥 飛び候補"
            elif b1_rank == 2:
                verdict = "△ 要注意"
            else:
                verdict = "○ 堅い"
            top = " - ".join(str(int(ranked.loc[k, "枠"])) for k in range(3))
            rows.append({
                "R": f"{r}R", "判定": verdict, "1号艇": b1["選手名"], "級": b1["級"],
                "1号艇順位": b1_rank, "トップとの差": gap, "AI上位3": top,
            })
        bar.empty()
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
