#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
بوت ماسح السوق على Binance
يبحث عن فرص التداول باستخدام مؤشر RSI و Bollinger Bands
معدل للعمل على Render Web Service
"""

import os
import time
import threading
import requests
import pandas as pd
from datetime import datetime
from dotenv import load_dotenv
from binance.client import Client
from binance.exceptions import BinanceAPIException
from flask import Flask, jsonify

# تحميل متغيرات البيئة
load_dotenv()

# ==============================================================================
# الخطوة 1: قراءة البيانات من متغيرات البيئة
# ==============================================================================
API_KEY = os.getenv("API_KEY")
API_SECRET = os.getenv("API_SECRET")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# التحقق من وجود البيانات المطلوبة
if not all([API_KEY, API_SECRET, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID]):
    print("❌ خطأ: يجب تعيين جميع متغيرات البيئة المطلوبة!")
    print("المتغيرات المطلوبة: API_KEY, API_SECRET, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID")
    exit(1)

# ==============================================================================
# الخطوة 2: إعدادات استراتيجية المسح
# ==============================================================================
RSI_PERIOD = int(os.getenv("RSI_PERIOD", 14))
RSI_OVERSOLD = int(os.getenv("RSI_OVERSOLD", 30))
RSI_OVERBOUGHT = int(os.getenv("RSI_OVERBOUGHT", 70))
TIMEFRAME = os.getenv("TIMEFRAME", Client.KLINE_INTERVAL_4HOUR)
BASE_ASSET = os.getenv("BASE_ASSET", "USDT")
SCAN_INTERVAL = int(os.getenv("SCAN_INTERVAL", 900))  # 15 دقيقة
PORT = int(os.getenv("PORT", 5000))

# ==============================================================================
# الخطوة 3: إعداد المكتبات والاتصال
# ==============================================================================
try:
    import pandas_ta as ta
except ImportError:
    print("❌ خطأ: مكتبة pandas_ta غير مثبتة. يرجى تشغيل: pip install pandas-ta")
    exit(1)

# إنشاء Flask app
app = Flask(__name__)

# متغير عام لتتبع حالة البوت
bot_status = {
    "running": False,
    "last_scan": None,
    "total_scans": 0,
    "errors": 0,
    "last_error": None
}

# الاتصال ببينانس
try:
    client = Client(API_KEY, API_SECRET)
    print("✅ تم الاتصال ببينانس بنجاح!")
except Exception as e:
    print(f"❌ خطأ في الاتصال ببينانس: {e}")
    exit(1)

# ==============================================================================
# الخطوة 4: وظائف الإرسال والتحليل
# ==============================================================================

def send_telegram_message(message):
    """إرسال رسالة إلى Telegram"""
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        'chat_id': TELEGRAM_CHAT_ID,
        'text': message,
        'parse_mode': 'Markdown'
    }
    try:
        response = requests.post(url, json=payload, timeout=10)
        if response.status_code == 200:
            print("✅ تم إرسال إشعار Telegram بنجاح")
            return True
        else:
            print(f"⚠️ فشل إرسال الرسالة: {response.text}")
            return False
    except Exception as e:
        print(f"❌ خطأ في إرسال Telegram: {e}")
        return False

def get_rsi(symbol, interval, period):
    """حساب مؤشر RSI للعملة"""
    try:
        klines = client.get_klines(symbol=symbol, interval=interval, limit=100)
        if not klines:
            return None
        
        df = pd.DataFrame(klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_av', 'trades', 'tb_base_av', 'tb_quote_av', 'ignore'
        ])
        df['close'] = pd.to_numeric(df['close'])
        
        df.ta.rsi(length=period, append=True)
        
        last_rsi = df[f'RSI_{period}'].iloc[-1]
        return last_rsi
    except (BinanceAPIException, Exception) as e:
        print(f"⚠️ خطأ في حساب RSI للعملة {symbol}: {e}")
        return None

def get_bollinger_bands(symbol, interval, period=20):
    """حساب Bollinger Bands للعملة"""
    try:
        klines = client.get_klines(symbol=symbol, interval=interval, limit=100)
        if not klines:
            return None, None, None
        
        df = pd.DataFrame(klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_av', 'trades', 'tb_base_av', 'tb_quote_av', 'ignore'
        ])
        df['close'] = pd.to_numeric(df['close'])
        
        df.ta.bbands(length=period, append=True)
        
        upper_band = df[f'BBU_{period}_2.0'].iloc[-1]
        middle_band = df[f'BBM_{period}_2.0'].iloc[-1]
        lower_band = df[f'BBL_{period}_2.0'].iloc[-1]
        
        return upper_band, middle_band, lower_band
    except (BinanceAPIException, Exception) as e:
        print(f"⚠️ خطأ في حساب Bollinger Bands للعملة {symbol}: {e}")
        return None, None, None

def analyze_symbol(symbol):
    """تحليل العملة وإرجاع الإشارة"""
    try:
        # حساب RSI
        rsi = get_rsi(symbol, TIMEFRAME, RSI_PERIOD)
        if rsi is None:
            return None
        
        # حساب Bollinger Bands
        upper, middle, lower = get_bollinger_bands(symbol, TIMEFRAME)
        if upper is None:
            return None
        
        # الحصول على السعر الحالي والحجم
        ticker = client.get_symbol_ticker(symbol=symbol)
        current_price = float(ticker['price'])
        
        # حساب نسبة الحجم
        klines = client.get_klines(symbol=symbol, interval=TIMEFRAME, limit=2)
        current_volume = float(klines[-1][7])
        previous_volume = float(klines[-2][7]) if len(klines) > 1 else current_volume
        volume_factor = current_volume / previous_volume if previous_volume > 0 else 1
        
        # تحديد الإشارة
        signal = None
        signal_text = None
        
        if rsi < RSI_OVERSOLD and current_price < lower:
            signal = "BUY"
            signal_text = f"🟢 شراء قوي (RSI: {rsi:.2f}, كسر BB)"
        elif rsi > RSI_OVERBOUGHT and current_price > upper:
            signal = "SELL"
            signal_text = f"🔴 بيع قوي (RSI: {rsi:.2f}, كسر BB)"
        elif rsi < RSI_OVERSOLD:
            signal = "BUY"
            signal_text = f"🟢 شراء (RSI: {rsi:.2f})"
        elif rsi > RSI_OVERBOUGHT:
            signal = "SELL"
            signal_text = f"🔴 بيع (RSI: {rsi:.2f})"
        
        if signal:
            return {
                'symbol': symbol,
                'signal': signal,
                'signal_text': signal_text,
                'price': current_price,
                'rsi': rsi,
                'upper_band': upper,
                'lower_band': lower,
                'volume_factor': volume_factor
            }
        
        return None
    
    except Exception as e:
        print(f"⚠️ خطأ في تحليل {symbol}: {e}")
        return None

# ==============================================================================
# الخطوة 5: حلقة المسح الرئيسية
# ==============================================================================

already_notified = {}

def scan_market():
    """حلقة مسح السوق الرئيسية"""
    global already_notified
    
    print("\n" + "="*80)
    print("🚀 بدء دورة مسح جديدة للسوق")
    print("="*80)
    
    try:
        # الحصول على قائمة العملات
        exchange_info = client.get_exchange_info()
        symbols = [
            s['symbol'] for s in exchange_info['symbols']
            if s['symbol'].endswith(BASE_ASSET) and s['status'] == 'TRADING'
        ]
        
        print(f"📊 تم العثور على {len(symbols)} عملة. بدء التحليل...")
        
        opportunities = []
        found_count = 0
        
        for i, symbol in enumerate(symbols):
            print(f"[{i+1}/{len(symbols)}] تحليل {symbol}...", end='\r')
            
            # تجاهل العملات التي تم إخطار المستخدم عنها مؤخراً
            if symbol in already_notified:
                if time.time() - already_notified[symbol] < 3600 * 4:  # 4 ساعات
                    continue
            
            # تحليل العملة
            result = analyze_symbol(symbol)
            
            if result:
                found_count += 1
                opportunities.append(result)
                already_notified[symbol] = time.time()
                
                # إرسال رسالة فورية
                message = (
                    f"{result['signal_text']}\n\n"
                    f"*العملة*: {result['symbol']}\n"
                    f"*السعر*: {result['price']}\n"
                    f"*RSI*: {result['rsi']:.2f}\n"
                    f"*الحد الأعلى*: {result['upper_band']:.8f}\n"
                    f"*الحد الأدنى*: {result['lower_band']:.8f}\n"
                    f"*قوة الحجم*: {result['volume_factor']:.2f}x"
                )
                send_telegram_message(message)
            
            time.sleep(0.5)  # تأخير بسيط لتجنب حد معدل الطلبات
        
        # إرسال تقرير ملخص
        if opportunities:
            print(f"\n✅ تم العثور على {found_count} فرصة محتملة!")
            
            # إنشاء جدول التقرير
            df = pd.DataFrame([
                {
                    'Symbol': opp['symbol'],
                    'Signal': opp['signal_text'],
                    'Price': f"{opp['price']:.8f}",
                    'Level': f"{opp['upper_band']:.8f}" if opp['signal'] == 'SELL' else f"{opp['lower_band']:.8f}",
                    'Volume Factor': f"{opp['volume_factor']:.2f}x",
                    'Timeframe': TIMEFRAME
                }
                for opp in opportunities
            ])
            
            # إرسال الجدول
            table_message = (
                f"📈 *تقرير ماسح بينانس*\n\n"
                f"`{df.to_string()}`\n\n"
                f"⏰ الوقت: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            )
            send_telegram_message(table_message)
        else:
            print(f"\n⏳ لم يتم العثور على فرص محتملة في هذه الدورة")
        
        # تحديث حالة البوت
        bot_status['last_scan'] = datetime.now().isoformat()
        bot_status['total_scans'] += 1
        
        print(f"✅ انتهت دورة المسح. تم العثور على {found_count} فرصة محتملة.")
        print(f"⏱️  الانتظار لمدة {int(SCAN_INTERVAL/60)} دقيقة قبل دورة المسح التالية...")
        
    except Exception as e:
        print(f"\n❌ حدث خطأ فادح في حلقة المسح: {e}")
        bot_status['errors'] += 1
        bot_status['last_error'] = str(e)
        send_telegram_message(f"⚠️ *حدث خطأ فادح في بوت ماسح السوق*:\n`{e}`")

def run_bot():
    """تشغيل البوت في thread منفصل"""
    bot_status['running'] = True
    
    # إرسال رسالة البدء
    send_telegram_message(
        f"🚀 *بوت ماسح السوق بدأ العمل!*\n\n"
        f"سأقوم بمسح جميع عملات *{BASE_ASSET}* كل *{int(SCAN_INTERVAL/60)}* دقيقة "
        f"بحثاً عن فرص في مؤشرات RSI و Bollinger Bands.\n\n"
        f"⚙️ الإعدادات:\n"
        f"• RSI Period: {RSI_PERIOD}\n"
        f"• Oversold: {RSI_OVERSOLD}\n"
        f"• Overbought: {RSI_OVERBOUGHT}\n"
        f"• Timeframe: {TIMEFRAME}"
    )
    
    while bot_status['running']:
        try:
            scan_market()
            time.sleep(SCAN_INTERVAL)
        except KeyboardInterrupt:
            print("\n⛔ تم إيقاف البوت")
            bot_status['running'] = False
            break
        except Exception as e:
            print(f"❌ خطأ غير متوقع: {e}")
            bot_status['errors'] += 1
            bot_status['last_error'] = str(e)
            time.sleep(60)

# ==============================================================================
# الخطوة 6: Flask Routes
# ==============================================================================

@app.route('/')
def home():
    """الصفحة الرئيسية"""
    return jsonify({
        'status': 'Bot is running',
        'message': 'Binance Market Scanner Bot',
        'bot_status': bot_status
    }), 200

@app.route('/health')
def health():
    """فحص صحة البوت"""
    return jsonify({
        'status': 'healthy',
        'running': bot_status['running'],
        'last_scan': bot_status['last_scan'],
        'total_scans': bot_status['total_scans'],
        'errors': bot_status['errors']
    }), 200

@app.route('/status')
def status():
    """الحصول على حالة البوت"""
    return jsonify(bot_status), 200

# ==============================================================================
# الخطوة 7: تشغيل البوت و Flask
# ==============================================================================

if __name__ == '__main__':
    print("\n" + "="*80)
    print("🤖 بوت ماسح السوق على Binance")
    print("="*80)
    print(f"⚙️  الإعدادات:")
    print(f"   • API Key: {API_KEY[:10]}...")
    print(f"   • Base Asset: {BASE_ASSET}")
    print(f"   • Timeframe: {TIMEFRAME}")
    print(f"   • RSI Period: {RSI_PERIOD}")
    print(f"   • Scan Interval: {int(SCAN_INTERVAL/60)} دقيقة")
    print(f"   • Port: {PORT}")
    print("="*80 + "\n")
    
    # تشغيل البوت في thread منفصل
    bot_thread = threading.Thread(target=run_bot, daemon=True)
    bot_thread.start()
    
    # تشغيل Flask
    print(f"🌐 تشغيل Flask على http://0.0.0.0:{PORT}")
    app.run(host='0.0.0.0', port=PORT, debug=False)
