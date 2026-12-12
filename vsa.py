"""صياد VSA: قوة بفوليوم عالي، ثم تراجع هادئ (ضعف عرض)، ثم دخول فوق قمة شمعة الاختبار.
يختبر القواعد على 10 سنوات أولاً، ولا يرسل تنبيهات إلا إذا نجحت بالاختبار.
القواعد ثابتة: لا تعدلها بعد رؤية النتيجة، وإلا يصير الاختبار بلا قيمة."""
import os, re
from datetime import datetime
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
import requests

TZ = ZoneInfo("Asia/Riyadh")
COST = 0.0035            # عمولة وضريبة شراء وبيع
MIN_VALUE = 5_000_000    # أقل متوسط قيمة تداول يومية بالريال
MAX_NEW = 5              # أقصى صفقات جديدة باليوم
MAX_DAYS = 30            # أقصى مدة احتفاظ (جلسات)


def send(text):
    print(text)
    r = requests.post(
        f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage",
        data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text}, timeout=30)
    if not r.ok:
        print("فشل الإرسال:", r.status_code)


def get_symbols():
    import yfinance as yf
    found, offset = set(), 0
    while True:
        res = yf.screen(yf.EquityQuery("eq", ["region", "sa"]), offset=offset, size=250)
        quotes = res.get("quotes", [])
        found |= {q["symbol"] for q in quotes if re.fullmatch(r"[1-8]\d{3}\.SR", q["symbol"])}
        offset += 250
        if len(quotes) < 250:
            return sorted(found)


def download(symbols):
    import yfinance as yf
    data = yf.download(symbols, period="10y", interval="1d", group_by="ticker",
                       auto_adjust=True, progress=False, threads=True)
    out = {}
    for s in symbols:
        if s in data.columns.get_level_values(0):
            df = data[s].dropna(subset=["Open", "High", "Low", "Close", "Volume"])
            df = df[df["Volume"] > 0]
            if len(df) > 260:
                out[s] = df
    return out


def features(df):
    f = df[["Open", "High", "Low", "Close", "Volume"]].copy()
    o, h, l, c, v = (f[k] for k in ("Open", "High", "Low", "Close", "Volume"))
    rng = h - l
    f["rng"] = rng
    f["pos"] = ((c - l) / rng.replace(0, np.nan)).fillna(0.5)   # مكان الإغلاق داخل الشمعة
    f["avgv"] = v.shift(1).rolling(20).mean()
    f["avgr"] = rng.shift(1).rolling(20).mean()
    f["sma200"] = c.rolling(200).mean()
    f["liquid"] = (c * v).rolling(20).mean() >= MIN_VALUE
    low20 = l.shift(1).rolling(20).min()
    high20 = h.shift(1).rolling(20).max()
    big = v >= 2 * f["avgv"]
    # مظاهر القوة: حجم توقف / خلخلة / ذروة بيع عند قاع
    stopping = big & (l <= low20) & (f["pos"] >= 0.5)
    # مجهود صعود: شمعة واسعة تخترق وتغلق قرب القمة، بدون فوليوم مبالغ فيه
    effort = ((v >= 1.5 * f["avgv"]) & (v <= 4 * f["avgv"]) & (rng >= 1.2 * f["avgr"])
              & (c > high20) & (f["pos"] >= 0.7))
    f["strength"] = stopping | effort
    # ضعف العرض: شمعة هابطة ضيقة بفوليوم أقل من الشمعتين قبلها
    f["test"] = ((c <= c.shift(1)) & (rng <= 0.8 * f["avgr"]) & (v < v.shift(1))
                 & (v < v.shift(2)) & (v < f["avgv"]) & (f["pos"] >= 0.4))
    # مظاهر الضعف للخروج: أب ثرست / ذروة شراء عند قمة
    f["weak"] = (v >= 1.8 * f["avgv"]) & (h >= high20) & (f["pos"] <= 0.5) & (rng >= f["avgr"])
    f["low10"] = l.shift(1).rolling(10).min()
    return f


def setup_at(f, i):
    """هل شمعة اليوم i اختبار صالح؟ يرجع (سعر الدخول، الوقف، قوة الخلفية) أو None."""
    r = f.iloc[i]
    if not (r["test"] and r["liquid"] and r["Close"] > r["sma200"]):
        return None
    back = f.iloc[max(0, i - 15):i]
    strong = back[back["strength"]]
    if strong.empty:
        return None
    s = strong.iloc[-1]
    if r["Low"] < s["Low"]:          # كسر قاع شمعة القوة يلغي الفكرة
        return None
    trigger = r["High"] * 1.001
    stop = min(r["Low"], f["Low"].iloc[i - 1], f["Low"].iloc[i - 2]) * 0.995
    risk = 1 - stop / trigger
    if not 0.01 <= risk <= 0.08:
        return None
    return trigger, stop, float(s["Volume"] / s["avgv"])


def simulate(f):
    """كل صفقات السهم تاريخياً. القرار بعد الإغلاق، والتنفيذ لاحقاً."""
    trades, open_pos, pending = [], None, None
    n = len(f)
    O, H, L, C = (f[k].to_numpy() for k in ("Open", "High", "Low", "Close"))
    weak, low10, test = f["weak"].to_numpy(), f["low10"].to_numpy(), f["test"].to_numpy()
    d = f.index
    i = 220
    while i < n:
        if pending and not open_pos:
            trigger, stop, rank, made = pending
            if i - made > 2 or L[i] <= stop and H[i] < trigger:
                pending = None
            elif H[i] >= trigger:
                price = max(O[i], trigger)
                pending = None
                if price <= trigger * 1.03:      # لا نطارد القفزة
                    open_pos = {"i": i, "in": price, "stop": stop, "rank": rank}
        if open_pos:
            p, out = open_pos, None
            if L[i] <= p["stop"]:
                out, j, why = min(O[i], p["stop"]) if i > p["i"] else p["stop"], i, "وقف"
            else:
                reason = ("مظهر ضعف" if weak[i] else
                          "كسر أدنى 10 أيام" if C[i] < low10[i] else
                          "انتهت المدة" if i - p["i"] >= MAX_DAYS else None)
                if reason:
                    p["reason"] = reason
                    if i + 1 < n:
                        out, j, why = O[i + 1], i + 1, reason
            if out is not None:
                trades.append({"in_date": d[p["i"]], "out_date": d[j], "ret": out / p["in"] - 1 - COST,
                               "rank": p["rank"], "why": why})
                open_pos, i = None, j + 1
                continue
        elif test[i]:
            s = setup_at(f, i)
            if s:
                pending = (*s, i)
        i += 1
    if open_pos:
        open_pos.update(in_date=d[open_pos["i"]], last=float(C[-1]), bar=d[-1])
    return trades, open_pos, pending if pending and pending[3] == n - 1 else None


def market_index(feats):
    """متوسط حركة الأسهم السائلة (للمقارنة مع اختيار الصياد)."""
    rets = pd.DataFrame({s: f["Close"].pct_change().where(f["liquid"].shift(1, fill_value=False))
                         for s, f in feats.items()})
    return (1 + rets.clip(-0.11, 0.11).mean(axis=1).fillna(0)).cumprod()


def evaluate(trades, index):
    t = pd.DataFrame(trades)
    if t.empty:
        return "ما طلعت أي صفقة.", False
    t = t.sort_values(["in_date", "rank"], ascending=[True, False])
    t = t.groupby("in_date").head(MAX_NEW).reset_index(drop=True)
    t["mkt"] = index.reindex(t["out_date"]).to_numpy() / index.reindex(t["in_date"]).to_numpy() - 1 - COST
    t = t.sort_values("in_date").reset_index(drop=True)
    avg, edge = t["ret"].mean(), (t["ret"] - t["mkt"]).mean()
    wins, losses = t.ret[t.ret > 0].sum(), -t.ret[t.ret < 0].sum()
    pf = wins / losses if losses else float("inf")
    half = len(t) // 2
    a, b = t.ret[:half].mean(), t.ret[half:].mean()
    years = t.groupby(t.in_date.dt.year)["ret"].agg(["count", "mean"])
    good = (years["mean"] > 0).mean()
    ok = bool(len(t) >= 200 and avg > 0 and edge > 0 and a > 0 and b > 0 and pf > 1.2 and good >= 0.6)
    lines = [
        "🧪 اختبار صياد VSA",
        f"من {t.in_date.min():%Y-%m-%d} إلى {t.in_date.max():%Y-%m-%d}",
        f"الصفقات: {len(t)} | رابحة {(t.ret > 0).mean():.0%}",
        f"متوسط الصفقة الصافي: {avg:+.2%}",
        f"الفرق عن السوق: {edge:+.2%}",
        f"معامل الربح: {pf:.2f}",
        f"النصف الأول {a:+.2%} | النصف الثاني {b:+.2%}",
        "بالسنوات:",
        *[f"  {y}: {int(r['count'])} صفقة، {r['mean']:+.2%}" for y, r in years.iterrows()],
        "النتيجة: " + ("✅ نجح بكل الشروط" if ok else "❌ ما ثبت أنه مربح، والتنبيهات متوقفة"),
    ]
    return "\n".join(lines), ok


def main():
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    data = download(get_symbols())
    if len(data) < 50:
        raise SystemExit(f"بيانات ناقصة: {len(data)} سهم فقط")
    feats = {s: features(df) for s, df in data.items()}
    trades, opens, setups = [], {}, {}
    for s, f in feats.items():
        t, o, p = simulate(f)
        trades += t
        if o:
            opens[s] = o
        if p:
            setups[s] = p
    report, ok = evaluate(trades, market_index(feats))
    print(report)
    if manual:
        send(report + f"\nأسهم لها بيانات: {len(data)}")
    if not ok:
        return

    last = max(f.index[-1] for f in feats.values())
    if not manual and last.date() != datetime.now(TZ).date():
        return                       # عطلة: لا توجد جلسة اليوم
    msgs = []
    for s, p in sorted(setups.items(), key=lambda kv: -kv[1][2])[:MAX_NEW]:
        trigger, stop = p[0], p[1]
        if feats[s].index[-1] == last:
            msgs.append(f"🎯 {s[:4]}: اشترِ فقط إذا تعدى {trigger:.2f} (خلال جلستين)\n"
                        f"   لا تشتري فوق {trigger * 1.03:.2f} | الوقف {stop:.2f}")
    for s, o in opens.items():
        if o.get("reason") and o["bar"] == last:
            msgs.append(f"🚪 {s[:4]}: إشارة خروج ({o['reason']}). بع بافتتاح الجلسة القادمة إذا كنت داخل.")
    if msgs:
        send("صياد VSA\n" + "\n".join(msgs))


if __name__ == "__main__":
    main()
