import datetime
import io
import re
import time
import unicodedata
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

# 展示タイム・前検タイムは 6.xx〜7.xx 程度
TIME_RE = re.compile(r"(?<![\d.])([5-8]\.\d{2})(?!\d)")

# ==== 設定 ====
COURSE_BONUS = [4.2, 1.3, 1.0, 0.8, 0.4, 0.2]
RANK_BONUS = {"A1": 1.2, "A2": 0.6, "B1": 0.0, "B2": -0.8}
COURSE_RATE_W = 10.0   # コース別連対率が平均より10%高いと +1.0点
COURSE_WIN_W = 10.0    # コース別1着率が平均より10%高いと +1.0点
STATS_DAYS = 30        # 連対率の集計に使う過去日数


# ==== PURE-START (Streamlit非依存の処理) ====
def calc_power(win_rate, motor_rate, r_class, avg_st=0.17, zenken=None, tenji=None, course=1):
    st_bonus = (0.17 - avg_st) * 30.0
    zenken_bonus = (6.75 - zenken) * 15.0 if zenken is not None else 0.0
    tenji_bonus = (6.75 - tenji) * 25.0 if tenji is not None else 0.0
    r_bonus = RANK_BONUS.get(r_class, 0.0)
    c_bonus = COURSE_BONUS[course - 1] if 1 <= course <= 6 else COURSE_BONUS[0]
    power_raw = win_rate * 1.5 + motor_rate * 0.1 + r_bonus + st_bonus + zenken_bonus + tenji_bonus
    return power_raw, c_bonus


def build_course_stats(result_list):
    """parse_results()の結果リスト → 選手別・場別・全体の「コース別(出走数, 2着以内, 1着)」集計"""
    pl, ve, gl = {}, {}, {}

    def add(d, k, f):
        n, h2, h1 = d.get(k, (0, 0, 0))
        d[k] = (n + 1, h2 + (1 if f <= 2 else 0), h1 + (1 if f == 1 else 0))

    for res in result_list:
        for (jcd, _r), rr in res.items():
            for v in rr["rows"].values():
                c, f = v.get("course"), v.get("finish")
                if c is None or f is None:
                    continue
                add(pl, (v["toban"], c), f)
                add(ve, (jcd, c), f)
                add(gl, c, f)
    return {"player": pl, "venue": ve, "global": gl}


def _smoothed(stats, jcd, toban, course, idx, default, m=10):
    """idx=1:連対率 / idx=2:1着率。全体平均 → 場 → 選手 の順に、出走数が少ないほど上位に寄せる。
    戻り値: (補正後の率, 全体平均, その選手の出走数)"""
    gv = stats["global"].get(course, (0, 0, 0))
    g = gv[idx] / gv[0] if gv[0] else default
    vv = stats["venue"].get((jcd, course), (0, 0, 0))
    v = (vv[idx] + g * 20) / (vv[0] + 20)
    pv = stats["player"].get((toban, course), (0, 0, 0))
    p = (pv[idx] + v * m) / (pv[0] + m)
    return p, g, pv[0]


def course_rate(stats, jcd, toban, course, m=10):
    """コース別連対率: (補正後, 全体平均, 出走数)"""
    return _smoothed(stats, jcd, toban, course, 1, 0.4, m)


def course_win(stats, jcd, toban, course, m=10):
    """コース別1着率: (補正後, 全体平均, 出走数)"""
    return _smoothed(stats, jcd, toban, course, 2, 0.17, m)


def judge_race(scored):
    """scored: [{"waku": 1, "score": 12.3}, ...] → (判定, 1号艇順位, トップとの差, 上位3枠)"""
    ranked = sorted(scored, key=lambda x: -x["score"])
    order = [x["waku"] for x in ranked]
    b1_score = next(x["score"] for x in scored if x["waku"] == 1)
    b1_rank = order.index(1) + 1
    gap = round(ranked[0]["score"] - b1_score, 2)
    if b1_rank >= 3 or gap >= 3.0:
        verdict = "🔥 飛び候補"
    elif b1_rank == 2:
        verdict = "△ 要注意"
    else:
        verdict = "○ 堅い"
    return verdict, b1_rank, gap, order[:3]


def score_boats(boats, extra=None, jcd=None, stats=None):
    out = []
    for b in boats:
        ex = (extra or {}).get(b["waku"], {})
        course = ex.get("course") or b["waku"]
        power, cb = calc_power(b["win"], b["motor"], b["cls"], 0.17, None,
                               ex.get("tenji"), course)
        if stats:
            p, g, _ = course_rate(stats, jcd, b["toban"], course)
            w, wg, _ = course_win(stats, jcd, b["toban"], course)
            cb += (p - g) * COURSE_RATE_W + (w - wg) * COURSE_WIN_W
        out.append({"waku": b["waku"], "score": round(power + cb, 2)})
    return out


def norm(text):
    return unicodedata.normalize("NFKC", text)


BOAT_RE = re.compile(r"^([1-6])\s+(\d{4})(.{4})(\d{2})(.{2})(\d{2})(A1|A2|B1|B2)\s*(.*)$")


def _f(nums, i, default):
    try:
        return float(nums[i])
    except Exception:
        return default


def parse_program(text):
    """番組表(B)テキスト → {(場コード, R): {"deadline":..., "boats":[...]}}"""
    races = {}
    jcd, cur = None, None
    for line in norm(text).splitlines():
        m = re.match(r"^(\d{2})BBGN", line)
        if m:
            jcd, cur = m.group(1), None
            continue
        if re.match(r"^\d{2}BEND", line):
            jcd, cur = None, None
            continue
        if jcd is None:
            continue
        m = re.match(r"^\s*(\d{1,2})R\s+.*?H\s*\d{3,4}m", line)
        if m:
            d = re.search(r"締切予定\s*(\d{1,2}:\d{2})", line)
            cur = {"deadline": d.group(1) if d else "-", "boats": []}
            races[(jcd, int(m.group(1)))] = cur
            continue
        if cur is None:
            continue
        m = BOAT_RE.match(line)
        if m:
            nums = m.group(8).split()
            cur["boats"].append({
                "waku": int(m.group(1)),
                "toban": m.group(2),
                "name": m.group(3).replace(" ", ""),
                "cls": m.group(7),
                "win": _f(nums, 0, 5.0),
                "motor": _f(nums, 5, 30.0),
            })
    return races


def parse_results(text):
    """競走成績(K)テキスト → {(場コード, R): {"rows":{枠:{...}}, "kimarite":..., "pay3t":..., "pay2t":..., "order":[...]}}"""
    res = {}
    jcd, rno = None, None
    for line in norm(text).splitlines():
        m = re.match(r"^(\d{2})KBGN", line)
        if m:
            jcd, rno = m.group(1), None
            continue
        if re.match(r"^\d{2}KEND", line):
            jcd, rno = None, None
            continue
        if jcd is None:
            continue

        tokens = line.split()
        # 払戻金行: 1R 1-2-3 1010 1-2-3 400 1-2 380 1-2 340
        if (len(tokens) >= 7 and re.fullmatch(r"\d{1,2}R", tokens[0])
                and re.fullmatch(r"\d[-−ー]\d[-−ー]\d", tokens[1]) and tokens[2].isdigit()):
            r = res.setdefault((jcd, int(tokens[0][:-1])), {"rows": {}, "kimarite": "-"})
            r["pay3t"] = int(tokens[2])
            if len(tokens) >= 7 and tokens[6].isdigit():
                r["pay2t"] = int(tokens[6])
            continue

        m = re.match(r"^\s*(\d{1,2})R\s+.*H\s*\d{3,4}m", line)
        if m:
            rno = int(m.group(1))
            res.setdefault((jcd, rno), {"rows": {}, "kimarite": "-"})
            continue
        if rno is None:
            continue

        m = re.match(r"^\s*(\S+)\s+([1-6])\s+(\d{4})\s+(.+)$", line)
        if not m:
            continue
        fin = int(m.group(1)) if m.group(1).isdigit() else None
        waku = int(m.group(2))
        rest = m.group(4)
        row = {"toban": m.group(3), "finish": fin, "tenji": None, "course": None, "st": None}
        m2 = re.search(r"(\d{1,3})\s+(\d{1,3})\s+(\d\.\d{2})\s+([1-6])\s+(\S+)", rest)
        if m2:
            row["tenji"] = float(m2.group(3))
            row["course"] = int(m2.group(4))
            row["st"] = m2.group(5)
        r = res[(jcd, rno)]
        r["rows"][waku] = row
        if fin == 1:
            last = tokens[-1]
            if not re.fullmatch(r"[\d.\-:']+", last):
                r["kimarite"] = last

    for r in res.values():
        top = sorted((v["finish"], w) for w, v in r["rows"].items() if v["finish"] in (1, 2, 3))
        r["order"] = [w for _, w in top]
    return res
# ==== PURE-END ====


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
    """5分キャッシュ。失敗時は例外(失敗は保存しない)"""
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


def fetch_lzh_text(kind, d):
    """kind: 'B'(番組表) / 'K'(競走成績)。無ければ None。1ファイルに全24場が入っている"""
    url = f"https://www1.mbrace.or.jp/od2/{kind}/{d:%Y%m}/{kind.lower()}{d:%y%m%d}.lzh"
    cache = get_cache()
    hit = cache.get(url)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    try:
        import lhafile
    except Exception as e:
        raise RuntimeError(f"lhafile が使えません(requirements.txt を確認): {e}")
    r = get_session().get(url, timeout=30)
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    lz = lhafile.Lhafile(io.BytesIO(r.content))
    text = lz.read(lz.namelist()[0]).decode("cp932", errors="replace")
    cache[url] = (time.time(), text)
    return text


@st.cache_data(ttl=1800, show_spinner=False)
def load_course_stats(end_date, days=STATS_DAYS, ver=2):
    """end_date から過去 days 日分の競走成績を集計(コース別連対率の元データ)。
    集計の形式を変えたら ver を上げる(古いキャッシュを使わせないため)"""
    dates = [end_date - datetime.timedelta(days=i) for i in range(days)]

    def one(d):
        try:
            t = fetch_lzh_text("K", d)
            return parse_results(t) if t else None
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=4) as ex:
        res = [r for r in ex.map(one, dates) if r]
    return build_course_stats(res), len(res)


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


def get_racelist(jcd, rno, date_str, zenken_map=None, stats=None):
    soup = fetch_soup(f"{BASE}/racelist?rno={rno}&jcd={jcd}&hd={date_str}")
    if soup is None:
        return None, ""
    tbodies = get_tbodies(soup)
    if len(tbodies) < 6:
        return None, ""

    if zenken_map is None:
        zenken_map = get_zenken_map(jcd, date_str)
    tenji_map, course_map, formation_str = get_beforeinfo(jcd, rno, date_str)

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

        power_raw, c_bonus = calc_power(win_rate, motor_rate, r_class, avg_st, zenken, tenji, actual_course)

        rate_txt, win_txt = "-", "-"
        if stats:
            p, g, _ = course_rate(stats, jcd, toban, actual_course)
            w, wg, _ = course_win(stats, jcd, toban, actual_course)
            c_bonus += (p - g) * COURSE_RATE_W + (w - wg) * COURSE_WIN_W
            rate_txt = f"{p * 100:.0f}%"
            win_txt = f"{w * 100:.0f}%"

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
            "コース連対率": rate_txt,
            "コース1着率": win_txt,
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

tabA, tabB, tab1, tab2 = st.tabs(["全場一括(速い)", "過去検証", "単レース予想", "全R一括(展示込み)"])

# ---- 全場一括 ----
with tabA:
    st.caption("番組表ファイル1つで全場・全レースを一度に判定します。展示タイム・平均STは入らない簡易版です。"
               "コース別連対率は過去の成績から補正します。気になるレースは「単レース予想」で再判定してください。")
    if st.button("全場まとめて判定", type="primary", use_container_width=True, key="bulk"):
        try:
            with st.spinner("番組表を取得中..."):
                text = fetch_lzh_text("B", date)
        except Exception as e:
            st.error(f"取得に失敗しました: {e}")
            text = None
        if text is None:
            st.warning("この日の番組表ファイルがまだありません(日付を確認してください)。")
        elif text:
            with st.spinner(f"過去{STATS_DAYS}日分の成績を集計中(初回は少し時間がかかります)..."):
                stats, n_days = load_course_stats(date - datetime.timedelta(days=1))
            st.caption(f"コース別連対率: 過去{n_days}日分の成績で補正")
            program = parse_program(text)
            rows = []
            for (j, r), info in sorted(program.items()):
                boats = info["boats"]
                if len(boats) < 2 or not any(b["waku"] == 1 for b in boats):
                    continue
                verdict, b1_rank, gap, top3 = judge_race(score_boats(boats, jcd=j, stats=stats))
                b1 = next(b for b in boats if b["waku"] == 1)
                rate1 = course_rate(stats, j, b1["toban"], 1)[0]
                win1 = course_win(stats, j, b1["toban"], 1)[0]
                rows.append({
                    "場": VENUES.get(j, j), "R": r, "締切": info["deadline"], "判定": verdict,
                    "1号艇": b1["name"], "級": b1["cls"], "1C連対率": f"{rate1 * 100:.0f}%",
                    "1C1着率": f"{win1 * 100:.0f}%",
                    "1号艇順位": b1_rank, "差": gap,
                    "AI上位3": "-".join(map(str, top3)),
                })
            if not rows:
                st.warning("レースを読み取れませんでした。")
            else:
                df_all = pd.DataFrame(rows)
                # 締切時刻の早い順(時刻が無いものは最後)
                df_all["_t"] = df_all["締切"].apply(
                    lambda x: x.zfill(5) if re.fullmatch(r"\d{1,2}:\d{2}", x) else "99:99")
                df_all = df_all.sort_values(["_t", "場", "R"]).drop(columns="_t").reset_index(drop=True)
                hot = df_all[df_all["判定"].str.startswith("🔥")]
                st.subheader(f"🔥 1号艇が飛びそうなレース({len(hot)}件)")
                st.dataframe(hot, use_container_width=True, hide_index=True)
                with st.expander(f"全レース({len(df_all)}件)"):
                    st.dataframe(df_all, use_container_width=True, hide_index=True)

# ---- 過去検証 ----
with tabB:
    st.caption("選んだ開催日から過去にさかのぼって、判定が当たっていたかを競走成績で確認します。"
               "今日はまだ成績ファイルがないので、開催日は昨日以前にしてください。"
               "連対率は検証期間より前の成績だけで集計するので、答え合わせは公平です。")
    days = st.slider("何日分を検証する?", 1, 10, 3)
    if st.button("検証する", type="primary", use_container_width=True, key="bt"):
        dates = [date - datetime.timedelta(days=i) for i in range(days)]

        def load(d):
            try:
                return d, fetch_lzh_text("B", d), fetch_lzh_text("K", d), None
            except Exception as e:
                return d, None, None, str(e)

        with st.spinner("ファイルを取得中..."):
            with ThreadPoolExecutor(max_workers=4) as ex:
                loaded = list(ex.map(load, dates))

        with st.spinner(f"過去{STATS_DAYS}日分の成績を集計中..."):
            stats, n_days = load_course_stats(min(dates) - datetime.timedelta(days=1))
        st.caption(f"コース別連対率: 検証期間より前の{n_days}日分で補正")

        recs = []
        for d, tb, tk, err in loaded:
            if err:
                st.warning(f"{d:%m/%d}: 取得失敗 {err}")
                continue
            if not tb or not tk:
                st.info(f"{d:%m/%d}: ファイルがありません")
                continue
            prog, resu = parse_program(tb), parse_results(tk)
            for key, info in prog.items():
                rr = resu.get(key)
                boats = info["boats"]
                if not rr or len(rr["order"]) < 3 or not any(b["waku"] == 1 for b in boats):
                    continue
                extra = {w: {"tenji": v["tenji"], "course": v["course"]} for w, v in rr["rows"].items()}
                verdict, b1_rank, gap, top3 = judge_race(
                    score_boats(boats, extra, jcd=key[0], stats=stats))
                t1, t2, t3 = top3
                actual = tuple(rr["order"][:3])
                hit = actual in ((t1, t2, t3), (t1, t3, t2))
                pay = rr.get("pay3t") if hit else 0
                recs.append({
                    "日付": f"{d:%m/%d}", "場": VENUES.get(key[0], key[0]), "R": key[1],
                    "判定": verdict, "1号艇着順": rr["rows"].get(1, {}).get("finish"),
                    "AI本線": f"{t1}-{t2}-{t3}", "結果": "-".join(map(str, actual)),
                    "的中": hit, "配当": pay or 0, "決まり手": rr.get("kimarite", "-"),
                })
        if not recs:
            st.warning("検証できるレースがありませんでした。")
        else:
            df = pd.DataFrame(recs)
            summary = []
            for name, g in list(df.groupby("判定")) + [("全体", df)]:
                n = len(g)
                summary.append({
                    "判定": name, "レース数": n,
                    "1号艇1着率": f"{(g['1号艇着順'] == 1).mean() * 100:.1f}%",
                    "本線的中率": f"{g['的中'].mean() * 100:.1f}%",
                    "3連単2点回収率": f"{g['配当'].sum() / (n * 200) * 100:.0f}%",
                })
            st.subheader("📈 判定別の成績")
            st.dataframe(pd.DataFrame(summary), use_container_width=True, hide_index=True)
            st.caption("「🔥 飛び候補」の1号艇1着率が「○ 堅い」より十分低ければ、判定に意味があります。"
                       "検証は展示タイム・進入を使い、平均STは使っていません。")
            with st.expander("レース別の結果"):
                st.dataframe(df, use_container_width=True, hide_index=True)

# ---- 単レース予想 ----
with tab1:
    rno = st.selectbox("レース番号", range(1, 13), format_func=lambda x: f"{x}R")
    if st.button("予想を実行する", type="primary", use_container_width=True, key="single"):
        with st.spinner("データ取得中..."):
            stats, _ = load_course_stats(date - datetime.timedelta(days=1))
            with ThreadPoolExecutor(max_workers=3) as ex:
                f_list = ex.submit(get_racelist, jcd, rno, date_str, None, stats)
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

# ---- 全R一括(展示込み) ----
with tab2:
    st.caption("1号艇のスコア順位が低い・他艇との差が大きいレースを「飛び候補」として表示します。"
               "展示情報は直前にならないと出ないので、レース直前に再実行すると精度が上がります。")
    if st.button("12Rまとめて判定", type="primary", use_container_width=True, key="scan"):
        zenken_map = get_zenken_map(jcd, date_str)
        stats, _ = load_course_stats(date - datetime.timedelta(days=1))
        rows = []
        bar = st.progress(0.0, text="取得中...")
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(get_racelist, jcd, r, date_str, zenken_map, stats) for r in range(1, 13)]
            results = []
            for k, f in enumerate(futs):
                results.append(f.result())
                bar.progress((k + 1) / 12)
        for r, (df, _) in zip(range(1, 13), results):
            if df is None:
                rows.append({"R": f"{r}R", "判定": "データなし"})
                continue
            b1 = df[df["枠"] == 1].iloc[0]
            scored = [{"waku": int(x["枠"]), "score": float(x["スコア"])} for _, x in df.iterrows()]
            verdict, b1_rank, gap, top3 = judge_race(scored)
            rows.append({
                "R": f"{r}R", "判定": verdict, "1号艇": b1["選手名"], "級": b1["級"],
                "1C連対率": b1["コース連対率"], "1C1着率": b1["コース1着率"],
                "1号艇順位": b1_rank, "トップとの差": gap,
                "AI上位3": " - ".join(str(w) for w in top3),
            })
        bar.empty()
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
