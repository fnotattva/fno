"""Fetch NSE sec_bhavdata_full (EQ rows incl. delivery) 2020->now into a compact panel.
Polite: 3 workers, backoff. Raw CSVs cached under $DATA/raw, panel at $DATA/panel.parquet."""
import sys, time, io, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
import pandas as pd

DATA = Path(sys.argv[1]); RAW = DATA / "raw"; RAW.mkdir(parents=True, exist_ok=True)
H = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0", "Referer": "https://www.nseindia.com/"}

def get(d):
    out, miss = RAW / f"{d:%Y%m%d}.csv", RAW / f"{d:%Y%m%d}.missing"
    if out.exists() or miss.exists():
        return "cached"
    u = f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv"
    for a in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=30) as r:
                b = r.read()
            if not b.startswith(b"SYMBOL"):
                raise ValueError("bad")
            out.write_bytes(b); return "ok"
        except urllib.error.HTTPError as e:
            if e.code == 404:
                miss.write_text("404"); return "404"
            time.sleep(1.5 * (a + 1))
        except Exception:
            time.sleep(1.5 * (a + 1))
    return "fail"

start, end = date.fromisoformat(sys.argv[2]), date.fromisoformat(sys.argv[3])
days = [start + timedelta(i) for i in range((end - start).days + 1)]
days = [d for d in days if d.weekday() < 5 or d in {date(2025, 2, 1), date(2026, 2, 1), date(2026, 11, 8), date(2024, 1, 20), date(2024, 3, 2), date(2024, 5, 18)}]
st = {}
with ThreadPoolExecutor(3) as p:
    for s in p.map(get, days):
        st[s] = st.get(s, 0) + 1
print(st, flush=True)

frames = []
for f in sorted(RAW.glob("*.csv")):
    df = pd.read_csv(f, skipinitialspace=True)
    df.columns = [c.strip() for c in df.columns]
    df = df[df["SERIES"].str.strip() == "EQ"]
    for c in ["PREV_CLOSE", "OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "TTL_TRD_QNTY", "TURNOVER_LACS", "DELIV_PER"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    frames.append(pd.DataFrame({"date": pd.Timestamp(f.stem), "sym": df["SYMBOL"].str.strip(),
        "pc": df["PREV_CLOSE"], "o": df["OPEN_PRICE"], "h": df["HIGH_PRICE"], "l": df["LOW_PRICE"],
        "c": df["CLOSE_PRICE"], "vol": df["TTL_TRD_QNTY"], "val_cr": df["TURNOVER_LACS"] / 100, "dlv": df["DELIV_PER"]}))
pan = pd.concat(frames, ignore_index=True)
pan.to_pickle(DATA / "panel.pkl")
print("panel", pan.shape, pan.date.min(), pan.date.max())
