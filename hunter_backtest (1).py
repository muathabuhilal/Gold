"""صياد الاختراق: فوليوم بروفايل + VWAP مثبت. قرار بعد الإغلاق وشراء في افتتاح اليوم التالي."""
import numpy as np
import pandas as pd
import scanner as sc

# القواعد محددة قبل الاختبار
PROFILE_DAYS, BINS, VALUE_AREA = 20, 50, 0.70
MIN_VALUE = 5_000_000
RVOL = 1.5
MIN_RISK, MAX_RISK = 0.015, 0.07
TARGET_R = 2.0      # الهدف ضعف المخاطرة
MAX_HOLD = 10       # أيام
MAX_NEW = 5         # أقصى ترشيحات باليوم
COST = 0.0035


def profile(hours):
    """يرجع (POC, أعلى منطقة القيمة) من شموع الساعة."""
    price = hours[["High", "Low", "Close"]].mean(axis=1).to_numpy()
    vol = hours["Volume"].to_numpy(dtype=float)
    if vol.sum() <= 0 or price.max() == price.min():
        return None
    hist, edges = np.histogram(price, bins=BINS, weights=vol)
    poc = lo = hi = int(hist.argmax())
    total = hist[poc]
    while total < VALUE_AREA * hist.sum():
        below = hist[lo - 1] if lo > 0 else -1
        above = hist[hi + 1] if hi < BINS - 1 else -1
        if above >= below:
            hi += 1
            total += above
        else:
            lo -= 1
            total += below
    return (edges[poc] + edges[poc + 1]) / 2, edges[hi + 1]


def anchored_vwap(d):
    """VWAP مثبت من أدنى قاع في آخر 60 يوم."""
    d = d.tail(60)
    d = d.iloc[int(d["Low"].to_numpy().argmin()):]
    typical = d[["High", "Low", "Close"]].mean(axis=1)
    return (typical * d["Volume"]).sum() / d["Volume"].sum()


def signal(d, hours):
    """d: أيام حتى يوم القرار (ضمنا). يرجع (القوة, الوقف) أو None."""
    if len(d) < 60:
        return None
    close, prev = d["Close"].iloc[-1], d["Close"].iloc[-2]
    avgvol = d["Volume"].iloc[-21:-1].mean()
    if (d["Close"] * d["Volume"]).iloc[-21:-1].mean() < MIN_VALUE or avgvol <= 0:
        return None
    rvol = d["Volume"].iloc[-1] / avgvol
    if rvol < RVOL or close <= d["Close"].tail(50).mean():
        return None
    days = d.index[-PROFILE_DAYS - 1:-1].date      # بدون يوم الاختراق
    window = hours[(hours.index.date >= days[0]) & (hours.index.date <= days[-1])]
    if len(window) < 60:
        return None
    levels = profile(window)
    if not levels:
        return None
    poc, vah = levels
    if not (close > vah >= prev and close > anchored_vwap(d)):
        return None
    stop = poc * 0.995
    if not MIN_RISK <= (close - stop) / close <= MAX_RISK:
        return None
    return rvol, stop


def exit_trade(d, i, stop):
    """شراء بافتتاح اليوم i. يرجع (يوم الخروج, سعر الدخول, سعر الخروج) أو None."""
    entry = d["Open"].iloc[i]
    if entry <= stop or (entry - stop) / entry > MAX_RISK:
        return None
    target = entry + TARGET_R * (entry - stop)
    for j in range(i, min(i + MAX_HOLD, len(d))):
        o, h, low = d["Open"].iloc[j], d["High"].iloc[j], d["Low"].iloc[j]
        if low <= stop:                 # نفترض الأسوأ: الوقف قبل الهدف
            return j, entry, min(o, stop)
        if h >= target:
            return j, entry, max(o, target)
    if i + MAX_HOLD > len(d):
        return None                     # صفقة لم تنته بعد
    j = i + MAX_HOLD - 1
    return j, entry, d["Close"].iloc[j]


def simulate(daily, hourly):
    closes = pd.DataFrame({s: d["Close"] for s, d in daily.items()}).sort_index()
    above = closes > closes.rolling(50).mean()
    breadth = above.sum(axis=1) / closes.rolling(50).mean().notna().sum(axis=1)
    liquid = pd.DataFrame({s: d["Close"] * d["Volume"] for s, d in daily.items()}
                          ).sort_index().rolling(20).mean().shift(1) >= MIN_VALUE
    start = min(h.index[0].date() for h in hourly.values())
    days = [t for t in closes.index if t.date() > start]
    busy, trades = {}, []
    for k, t in enumerate(days[:-1]):
        if not breadth.get(t, 0) > 0.5:      # فلتر السوق
            continue
        found = []
        for s, d in daily.items():
            if s not in hourly or t not in d.index or busy.get(s, t) > t:
                continue
            i = d.index.get_loc(t)
            sig = signal(d.iloc[max(0, i - 80):i + 1], hourly[s])
            if sig and i + 1 < len(d):
                found.append((sig[0], s, i + 1, sig[1]))
        for _, s, i, stop in sorted(found, reverse=True)[:MAX_NEW]:
            d = daily[s]
            result = exit_trade(d, i, stop)
            if not result:
                continue
            j, entry, out = result
            busy[s] = d.index[j]
            a, b = d.index[i], d.index[j]
            names = liquid.columns[liquid.loc[a]]
            market = (closes.loc[b, names] / closes.loc[:a, names].iloc[-2] - 1).mean()
            gross = out / entry - 1
            trades.append({"day": a, "symbol": s, "net": gross - COST,
                           "edge": gross - market, "hold": j - i + 1})
    return pd.DataFrame(trades), days


def stats(name, x):
    if x.empty:
        return f"{name}: لا توجد صفقات"
    net = x["net"]
    losses = -net[net < 0].sum()
    return (f"{name}: {len(x)} صفقة | رابحة {(net > 0).mean():.0%}\n"
            f"  متوسط الصفقة {net.mean():+.2%} | عن السوق {x['edge'].mean():+.2%}\n"
            f"  الربح ÷ الخسارة {net[net > 0].sum() / losses if losses else 0:.2f}"
            f" | متوسط المدة {x['hold'].mean():.1f} يوم")


def report(trades, days):
    if trades.empty:
        return "صياد الفوليوم بروفايل: ما طلعت ولا إشارة."
    cut = days[len(days) // 2]
    first, second = trades[trades["day"] < cut], trades[trades["day"] >= cut]
    good = len(trades) >= 100 and all(
        len(p) and p["net"].mean() > 0 and p["edge"].mean() > 0 for p in (first, second))
    return "\n".join([
        "🎯 صياد الفوليوم بروفايل + VWAP",
        f"من {days[0]:%Y-%m-%d} إلى {days[-1]:%Y-%m-%d}",
        stats("الكل", trades), stats("النصف الأول", first), stats("النصف الثاني", second),
        "النتيجة: ✅ يستاهل تجربة بدون فلوس" if good else "النتيجة: ❌ ما ثبت أنه مربح",
    ])


def main():
    symbols = sc.get_symbols()
    daily = sc.download(symbols, period="3y", interval="1d")
    hourly = sc.download(symbols, period="730d", interval="1h")
    hourly = {s: d.tz_convert(sc.TZ) for s, d in hourly.items()}
    trades, days = simulate(daily, hourly)
    text = report(trades, days) + f"\nأسهم لها بيانات: {len(hourly)} من {len(symbols)}"
    print(text)
    sc.send(text)


if __name__ == "__main__":
    main()
