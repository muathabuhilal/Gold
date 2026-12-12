import os, re, time
from datetime import datetime, time as clock
from zoneinfo import ZoneInfo
import pandas as pd
import requests

TZ = ZoneInfo("Asia/Riyadh")
MAX_PICKS = 5            # أقصى عدد ترشيحات باليوم
STOP = 0.02              # وقف الخسارة 2%
TRAIL_START = 0.03       # يبدأ حجز الربح بعد +3%
TRAIL = 0.015            # الخروج إذا تراجع 1.5% عن أعلى سعر
MIN_VALUE = 3_000_000    # أقل متوسط قيمة تداول يومية بالريال


def send(text):
    r = requests.post(
        f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage",
        data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text}, timeout=30)
    if not r.ok:
        print("فشل الإرسال:", r.status_code)


def get_symbols():
    """كل أسهم السوق الرئيسي (بدون نمو الذي يبدأ بـ 9)."""
    import yfinance as yf
    found, offset = set(), 0
    while True:
        res = yf.screen(yf.EquityQuery("eq", ["region", "sa"]), offset=offset, size=250)
        quotes = res.get("quotes", [])
        found |= {q["symbol"] for q in quotes if re.fullmatch(r"[1-8]\d{3}\.SR", q["symbol"])}
        offset += 250
        if len(quotes) < 250:
            return sorted(found)


def download(symbols, **kw):
    import yfinance as yf
    data = yf.download(symbols, group_by="ticker", auto_adjust=False,
                       progress=False, threads=True, **kw)
    out = {}
    for s in symbols:
        if s in data.columns.get_level_values(0):
            df = data[s].dropna(subset=["High", "Low", "Close", "Volume"])
            if len(df):
                out[s] = df
    return out


def baseline(daily, today):
    d = daily[daily.index.date < today]
    if len(d) < 50:
        return None
    if (d["Close"] * d["Volume"]).tail(20).mean() < MIN_VALUE:
        return None
    return {"prev": d["Close"].iloc[-1], "avgvol": d["Volume"].tail(20).mean(),
            "high20": d["High"].tail(20).max(), "ma50": d["Close"].tail(50).mean()}


def score(bars, base):
    """درجة الترشيح، أو None إذا السهم غير مؤهل."""
    price, opened = bars["Close"].iloc[-1], bars["Open"].iloc[0]
    volume = bars["Volume"].sum()
    if volume <= 0:
        return None
    vwap = (bars[["High", "Low", "Close"]].mean(axis=1) * bars["Volume"]).sum() / volume
    last = bars.index[-1]
    elapsed = min(max((last.hour - 10) * 60 + last.minute + 5, 5), 300)
    rvol = volume / (base["avgvol"] * elapsed / 300)
    change = price / base["prev"] - 1
    if not (0.01 <= change <= 0.06 and price > opened and price > vwap
            and price > base["ma50"] and rvol >= 1.5):
        return None
    return min(rvol, 6) + change * 50 + (2 if price > base["high20"] else 0)


def manage(pos, price):
    """يرجع (نوع التنبيه، النص) للسهم المفتوح."""
    pos["peak"] = max(pos["peak"], price)
    if pos["peak"] >= pos["entry"] * (1 + TRAIL_START):
        pos["stop"] = max(pos["stop"], pos["entry"], pos["peak"] * (1 - TRAIL))
    gain = (price / pos["entry"] - 1) * 100
    if price <= pos["stop"]:
        return "exit", f"🔴 خروج {pos['code']} عند {price:.2f} ({gain:+.1f}%)"
    if gain >= pos["next"]:
        pos["next"] = int(gain) + 2
        return "hold", f"🔵 استمر {pos['code']} {price:.2f} ({gain:+.1f}%) | الوقف {pos['stop']:.2f}"
    return None, None


def main():
    now = datetime.now(TZ)
    if not (now.weekday() in (6, 0, 1, 2, 3) and clock(9, 0) <= now.time() < clock(14, 0)):
        if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
            send("✅ الماسح شغال. ما راح يرسل إلا عند وجود فرصة.")
        return
    today = now.date()
    symbols = get_symbols()
    bases = {s: b for s, d in download(symbols, period="6mo", interval="1d").items()
             if (b := baseline(d, today))}
    if not bases:
        send("⚠️ الماسح: ما قدر يجيب بيانات السوق اليوم.")
        return
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        send(f"بدأ الفحص: {len(bases)} سهم من {len(symbols)}")
    positions, picked = {}, set()

    while datetime.now(TZ).time() < clock(14, 40):
        try:
            intraday = download(list(bases), period="1d", interval="5m")
            candidates = []
            for s, bars in intraday.items():
                bars = bars.tz_convert(TZ)
                if bars.index[-1].date() != today:
                    continue
                price = float(bars["Close"].iloc[-1])
                if s in positions:
                    kind, text = manage(positions[s], price)
                    if text:
                        send(text)
                    if kind == "exit":
                        del positions[s]
                elif s not in picked and clock(10, 25) <= bars.index[-1].time() <= clock(13, 30):
                    points = score(bars, bases[s])
                    if points:
                        candidates.append((points, s, price))
            for _, s, price in sorted(candidates, reverse=True)[:MAX_PICKS - len(picked)]:
                code = s.split(".")[0]
                picked.add(s)
                positions[s] = {"code": code, "entry": price, "peak": price,
                                "stop": price * (1 - STOP), "next": 2}
                send(f"🟢 مرشح {code} عند {price:.2f} | الوقف {price * (1 - STOP):.2f}\n"
                     "السعر متأخر حوالي 15 دقيقة، تأكد من السعر الحالي قبل الدخول.")
        except Exception as e:
            print("خطأ:", e)
        time.sleep(300)

    for s, pos in positions.items():
        send(f"⏰ قرب الإغلاق: اخرج من {pos['code']}")


if __name__ == "__main__":
    main()
