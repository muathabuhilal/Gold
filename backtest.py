"""اختبار قواعد scanner.py على بيانات تاريخية، بدون النظر للمستقبل."""
from datetime import time as clock, timedelta
import pandas as pd
import scanner as sc

COST = 0.0035   # عمولة وضريبة شراء + بيع تقريبا، عدلها حسب وسيطك


def simulate(daily, intraday, step, lag):
    """step: طول الشمعة بالدقائق. lag: عدد الشموع بين الإشارة وتنفيذك."""
    days = sorted({d for df in intraday.values() for d in df.index.date})
    trades = []
    for day in days:
        bases, bars = {}, {}
        for s, df in intraday.items():
            today = df[df.index.date == day]
            if s in daily and len(today):
                base = sc.baseline(daily[s], day)
                if base:
                    bases[s], bars[s] = base, today
        times = sorted({t for df in bars.values() for t in df.index})
        positions, picked = {}, set()

        def fill(s, t):
            """السعر الذي تقدر تنفذ عليه بعد وصول التنبيه."""
            later = bars[s][bars[s].index > t]
            if lag == 0 or later.empty:
                return float(bars[s]["Close"][:t].iloc[-1])
            if step >= 60:
                return float(later["Open"].iloc[0])
            return float(later["Close"].iloc[min(lag, len(later)) - 1])

        def close_trade(s, t, price):
            p = positions.pop(s)
            # مقارنة: متوسط كل الأسهم المؤهلة للسيولة خلال نفس المدة
            market = []
            for o in bars:
                a, b = bars[o]["Close"][:p["at"]], bars[o]["Close"][:t]
                if len(a) and len(b):
                    market.append(b.iloc[-1] / a.iloc[-1] - 1)
            gross = price / p["fill"] - 1
            trades.append({"day": day, "symbol": s, "net": gross - COST,
                           "edge": gross - sum(market) / len(market),
                           "peak": p["peak"] / p["entry"] - 1})

        for t in times:
            # نهاية وقت الشمعة هي وقت معرفة سعرها
            end = t + timedelta(minutes=step)
            candidates = []
            for s, df in bars.items():
                if t not in df.index:
                    continue
                price = float(df["Close"][t])
                if s in positions:
                    kind, _ = sc.manage(positions[s], price)
                    if kind == "exit" or end.time() >= clock(14, 40):
                        close_trade(s, t, fill(s, t))
                elif s not in picked and clock(10, 30) <= end.time() <= clock(13, 35):
                    sofar = df[:t].copy()
                    # score تفترض شموع 5 دقائق، فنزيح الوقت لتحسب المدة صح
                    sofar.index = sofar.index + timedelta(minutes=step - 5)
                    points = sc.score(sofar, bases[s])
                    if points:
                        candidates.append((points, s, price))
            for _, s, price in sorted(candidates, reverse=True)[:sc.MAX_PICKS - len(picked)]:
                picked.add(s)
                positions[s] = {"code": s, "entry": price, "peak": price, "at": t,
                                "fill": fill(s, t), "stop": price * (1 - sc.STOP), "next": 2}
        for s in list(positions):
            close_trade(s, bars[s].index[-1], float(bars[s]["Close"].iloc[-1]))
    return pd.DataFrame(trades), len(days)


def report(title, trades, days):
    if trades.empty:
        return f"{title}\nأيام التداول: {days}\nما طلعت ولا إشارة."
    net, edge = trades["net"], trades["edge"]
    wins, losses = net[net > 0].sum(), -net[net < 0].sum()
    half = len(trades) // 2
    streak = worst = 0
    for x in net:
        streak = streak + 1 if x <= 0 else 0
        worst = max(worst, streak)
    good = net.mean() > 0 and edge.mean() > 0 and net[:half].mean() > 0 and net[half:].mean() > 0
    return "\n".join([
        title,
        f"أيام التداول: {days} | الصفقات: {len(trades)}",
        f"نسبة الرابحة بعد العمولة: {(net > 0).mean():.0%}",
        f"متوسط الصفقة بعد العمولة: {net.mean():+.2%}",
        f"مجموع النسب: {net.sum():+.1%}",
        f"الأفضل {net.max():+.1%} | الأسوأ {net.min():+.1%}",
        f"الربح ÷ الخسارة: {wins / losses:.2f}" if losses else "بدون خسائر",
        f"أطول خسائر متتالية: {worst}",
        f"وصلت +3% أثناء الصفقة: {(trades['peak'] >= 0.03).mean():.0%}",
        f"الفرق عن متوسط السوق لنفس المدة: {edge.mean():+.2%}",
        f"النصف الأول {net[:half].mean():+.2%} | الثاني {net[half:].mean():+.2%}" if half else "",
        "النتيجة: ✅ مؤشر إيجابي، جربه بدون فلوس" if good and len(trades) >= 100
        else "النتيجة: ❌ ما ثبت أنه مربح، لا تعتمد عليه",
    ])


def main():
    symbols = sc.get_symbols()
    daily = sc.download(symbols, period="1y", interval="1d")
    for title, period, interval, step, lag in (
            ("📊 آخر 6 شهور (شموع ساعة، تقريبي)", "6mo", "1h", 60, 1),
            ("📊 آخر 60 يوم (شموع 5 دقائق، أدق)", "60d", "5m", 5, 3)):
        data = sc.download(symbols, period=period, interval=interval)
        data = {s: df.tz_convert(sc.TZ) for s, df in data.items()}
        trades, days = simulate(daily, data, step, lag)
        text = report(title, trades, days) + f"\nأسهم لها بيانات: {len(data)} من {len(symbols)}"
        print(text)
        sc.send(text)


if __name__ == "__main__":
    main()
