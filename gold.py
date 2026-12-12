import os, time
import requests

STOP = 0.003         # وقف الخسارة 0.3%
TRAIL_START = 0.004  # يبدأ حجز الربح بعد +0.4%
TRAIL = 0.002        # الخروج إذا تراجع 0.2% عن القمة
LOOKBACK = 24        # اختراق أعلى سعر في آخر ساعتين
MAX_TRADES = 3       # لكل فترة تشغيل
RUN_MINUTES = 340


def send(text):
    r = requests.post(
        f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage",
        data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text}, timeout=30)
    if not r.ok:
        print("فشل الإرسال:", r.status_code)


def breakout(df):
    """df شموع 5 دقائق مكتملة."""
    if len(df) < 60:
        return False
    close = df["Close"]
    ema = close.ewm(span=50, adjust=False).mean().iloc[-1]
    top = df["High"].iloc[-LOOKBACK - 1:-1].max()
    return bool(close.iloc[-1] > top and close.iloc[-2] <= top and close.iloc[-1] > ema)


def manage(pos, price):
    pos["peak"] = max(pos["peak"], price)
    if pos["peak"] >= pos["entry"] * (1 + TRAIL_START):
        pos["stop"] = max(pos["stop"], pos["entry"], pos["peak"] * (1 - TRAIL))
    gain = price - pos["entry"]
    if price <= pos["stop"]:
        return "exit", f"🔴 خروج من الذهب ({gain:+.1f}$ من الدخول)"
    if price >= pos["next"]:
        pos["next"] = price + pos["entry"] * 0.002
        room = price - pos["stop"]
        return "hold", f"🔵 استمر بالذهب ({gain:+.1f}$) | الوقف تحت السعر بـ {room:.1f}$"
    return None, None


def main():
    import pandas as pd
    import yfinance as yf
    end = time.time() + RUN_MINUTES * 60
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":  # رسالة تجربة عند التشغيل اليدوي فقط
        send("✅ مراقب الذهب شغال")
    pos, trades, seen = None, 0, None
    while time.time() < end:
        try:
            df = yf.Ticker("GC=F").history(period="5d", interval="5m")
            df = df.dropna(subset=["High", "Close"])
            now = pd.Timestamp.now(tz="UTC")
            df = df[df.index <= now - pd.Timedelta(minutes=5)]   # الشموع المكتملة فقط
            fresh = len(df) and now - df.index[-1] < pd.Timedelta(minutes=30)
            if fresh and df.index[-1] != seen:
                seen = df.index[-1]
                price = float(df["Close"].iloc[-1])
                if pos:
                    kind, text = manage(pos, price)
                    if text:
                        send(text)
                    if kind == "exit":
                        pos = None
                elif trades < MAX_TRADES and time.time() < end - 3600 and breakout(df):
                    trades += 1
                    pos = {"entry": price, "peak": price, "stop": price * (1 - STOP),
                           "next": price * 1.002}
                    send(f"🟢 دخول شراء ذهب (العقود {price:.1f})\n"
                         f"الوقف تحت سعر دخولك بـ {price * STOP:.1f}$\n"
                         "تأكد من السعر الحالي قبل الدخول.")
        except Exception as e:
            print("خطأ:", e)
        time.sleep(120)
    if pos:
        send("⏰ انتهت فترة المراقبة: اخرج من صفقة الذهب")


if __name__ == "__main__":
    main()
