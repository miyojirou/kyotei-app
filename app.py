import datetime
from urllib.parse import urljoin

import requests
import streamlit as st
from bs4 import BeautifulSoup

st.set_page_config(page_title="URLテスト", layout="centered")
st.title("一括ダウンロード URLテスト")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

date = st.date_input("日付", datetime.date.today() - datetime.timedelta(days=1))

if st.button("テスト実行", type="primary", use_container_width=True):
    ymd = date.strftime("%y%m%d")
    ym = date.strftime("%Y%m")

    st.subheader("1. 一覧ページ内のリンク")
    for kind in ("K", "B"):
        idx = f"https://www1.mbrace.or.jp/od2/{kind}/dindex.html"
        try:
            r = requests.get(idx, headers=HEADERS, timeout=20)
            st.write(f"{kind}: {idx} → HTTP {r.status_code}")
            soup = BeautifulSoup(r.content, "html.parser")
            links = [urljoin(idx, a["href"]) for a in soup.select("a[href]")]
            show = links[:15]
            st.code("\n".join(show) if show else "(リンクなし)")
            st.caption(f"リンク総数: {len(links)} (先頭15件を表示)")
        except Exception as e:
            st.write(f"{kind}: 失敗 → {e}")

    st.subheader("2. 推測したファイルURL")
    cands = [
        f"https://www1.mbrace.or.jp/od2/K/{ym}/k{ymd}.lzh",
        f"https://www1.mbrace.or.jp/od2/B/{ym}/b{ymd}.lzh",
    ]
    for url in cands:
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            head = r.content[:8]
            is_lzh = len(head) >= 7 and head[2:5] == b"-lh"
            st.write(f"{url}")
            st.write(f"→ HTTP {r.status_code} / {len(r.content)} バイト / LZH形式: {'はい' if is_lzh else 'いいえ'}")
        except Exception as e:
            st.write(f"{url}\n→ 失敗: {e}")

st.divider()
st.subheader("3. ファイルを解凍して中身を見る")
st.caption("requirements.txt に lhafile が必要です")
if st.button("解凍テスト", use_container_width=True):
    try:
        import lhafile
    except Exception as e:
        st.error(f"lhafile を読み込めませんでした: {e}")
        st.stop()
    import io
    ymd = date.strftime("%y%m%d")
    ym = date.strftime("%Y%m")
    for kind, pre in (("K", "k"), ("B", "b")):
        url = f"https://www1.mbrace.or.jp/od2/{kind}/{ym}/{pre}{ymd}.lzh"
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            lz = lhafile.Lhafile(io.BytesIO(r.content))
            names = lz.namelist()
            st.write(f"{kind}: ファイル {names}")
            text = lz.read(names[0]).decode("cp932", errors="replace")
            lines = text.splitlines()
            st.write(f"行数: {len(lines)}")
            st.code("\n".join(lines[:60]))
        except Exception as e:
            st.error(f"{kind}: 失敗 → {e}")
