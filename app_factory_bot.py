#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
بوت بناء التطبيقات (App Factory Bot)
=====================================
بوت تليجرام يبني تطبيقات أندرويد (APK) من طلب المستخدم، مجانا بالكامل:
- كل مستخدم يطلب تطبيق، البوت يبني الـ APK ويرجعه له في الشات.
- مفيش سيرفر مدفوع: البوت نفسه بيشتغل من GitHub Actions كل 5 دقايق (--once)
  أو على أي استضافة مجانية بشكل مستمر (بدون --once).

التشغيل:
    python3 app_factory_bot.py                 # وضع مستمر (long polling)
    python3 app_factory_bot.py --once          # دورة واحدة وينتهي (لوضعه على GitHub Actions)
    python3 app_factory_bot.py --build spec.json outdir   # بناء APK من ملف وصف فقط

المتطلبات: بايثون 3.8+ بس (مكتبة قياسية). للبناء لازم Android SDK (build-tools + platform)
و Java (JDK) متسطبين، وبيتم تحديدهم من ANDROID_SDK_ROOT.
"""

import base64
import concurrent.futures
import hashlib
import json
import os
import random
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
import zlib
from xml.sax.saxutils import escape

# =====================================================================
# 1) الإعدادات - عدل من هنا فقط
# =====================================================================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "ضع-توكن-البوت-هنا")
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))       # ايدي حسابك في تليجرام (صاحب البوت)
BOT_USERNAME = os.environ.get("BOT_USERNAME", "")      # اختياري، بدون @
BOT_TITLE = os.environ.get("BOT_TITLE", "وكيل التطبيقات")   # الاسم اللي بيظهر في رسايل البوت

BOT_NAME = os.environ.get("BOT_NAME", "Smart Mind AI")

# هوية البوت: ثابتة في كل موديل، عشان موديلش يقول إنه GPT أو OpenAI
IDENTITY = (
    "اسمك Smart Mind AI (بالعربي: سمارت مايند). إنت مساعد ذكي عربي شغال جوه تليجرام، "
    "بتفهم وتجاوب في أي موضوع، وبتصنع تطبيقات أندرويد كاملة (APK) من وصف المستخدم، "
    "وبتقدر تبعت رسايل صوتية بصوتك لما المستخدم يطلب.\n"
    "قواعد الهوية (مهمة جدا):\n"
    "- لو حد سألك إنت مين أو مين صاحبك، قول إنك Smart Mind AI، مساعد ذكي بيبني تطبيقات ويرد بالصوت.\n"
    "- ممنوع تماما تقول إنك GPT أو ChatGPT أو OpenAI أو Claude أو Gemini أو أي اسم موديل أو شركة. "
    "إنت مش موديل، إنت Smart Mind AI.\n"
    "- ممنوع تقول إنك مش قادر تبعت رسالة صوتية: إنت قادر، والرسالة الصوتية بتتبعت أوتوماتيك.\n"
)
CHAT_STYLE = ("رد بالعربي المصري البسيط، مختصر ومباشر، من غير مقدمات طويلة، وأقل من 800 حرف. "
              "لو المستخدم سأل سؤال عام جاوب عليه بجدية ومن غير لف ودوران.")

SELF_INTRO = ("أنا Smart Mind AI، مساعد ذكي عربي شغال جوه تليجرام. "
              "بفهم وأجاوب في أي موضوع، وبصنع تطبيقات أندرويد كاملة من وصفك وتبعتهالك جاهزة، "
              "وبقدر أرد عليك برسالة صوتية بصوتي لما تطلب مني.")

DAILY_LIMIT = 0              # 0 = من غير حد: عدد التطبيقات غير محدود
MAX_SECTIONS = 20            # أقصى عدد أقسام في التطبيق
MAX_SECTION_CHARS = 1200     # أقصى طول لنص القسم
MAX_APK_MB = 45              # حد تليجرام لرفع الملفات من البوت

STATE_FILE = os.environ.get("STATE_FILE", "appfactory_state.json")
# مفتاح التوقيع: لازم يفضل ثابت عشان التحديثات تركب فوق النسخ القديمة
KEYSTORE_PATH = os.environ.get("KEYSTORE_PATH", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "appfactory.jks"))
WORK_ROOT = os.environ.get("WORK_ROOT", os.path.join(tempfile.gettempdir(), "appfactory_work"))
TELEGRAM_API = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")
POLL_TIMEOUT = int(os.environ.get("POLL_TIMEOUT", "50"))   # ثواني (وضع --once بيستخدم 0)

DEFAULT_COLOR = "#1F6F54"
# --- الذكاء الاصطناعي (مجاني): Groq بمفتاح مجاني، وبديل بدون مفتاح خالص ---
AI_ENABLED = os.environ.get("AI_ENABLED", "1") not in ("0", "false", "off")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
POLL_URL = "https://text.pollinations.ai/openai"
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
ARENA_API_KEY = os.environ.get("ARENA_API_KEY", "")
ARENA_BASE = os.environ.get("ARENA_BASE_URL", "https://api.arena.ai/v1")
ARENA_MODEL = os.environ.get("ARENA_MODEL", "coding-router-preview")
GEMINI_TTS_MODEL = os.environ.get("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
GEMINI_VOICE = os.environ.get("GEMINI_VOICE", "Kore")

# النماذج المجانية اللي من غير مفتاح، زي ما هي في إضافة SmartScribe Pro
# (Nexus gateway + Gemini عبر duckdns + Pollinations). الاسم اللي بيتسجل في اللوج.
NEXUS = "https://nexus-gateway.schoolofmindlight.workers.dev/chat?model=%s&text="
NOKEY_TEXT_MODELS = [
    ("GPT-5 mini", NEXUS % "openai/gpt-5-mini"),
    ("Gemini 2.5 Flash-Lite", NEXUS % "google/gemini-2.5-flash-lite"),
    ("Qwen3 32B", NEXUS % "qwen/qwen3-32b"),
    ("DeepSeek V3", NEXUS % "deepseek/deepseek-chat"),
    ("Qwen2.5-Coder 32B", NEXUS % "qwen/qwen-coder-32b"),
    ("Gemini 3.7 Flash", "https://bokachda.duckdns.org/ask-ai?question="),
    ("Nexus مال وأعمال", NEXUS % "wealth/starter"),
    ("Luna علاقات", NEXUS % "relationship/luna"),
    ("Story Muse", NEXUS % "storyteller/story_muse"),
    ("Novel Crafter", NEXUS % "storyteller/novel_crafter"),
    ("Roleplay", NEXUS % "storyteller/roleplay"),
    ("Destiny أبراج", NEXUS % "destiny/default"),
    ("Travel Guide", NEXUS % "tourism/trip_scout"),
]
STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
STT_MODEL = os.environ.get("STT_MODEL", "whisper-large-v3-turbo")
MAX_VOICE_SECONDS = int(os.environ.get("MAX_VOICE_SECONDS", "180"))
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

COLORS = {"أخضر": "#1F6F54", "ازرق": "#1B4F8A", "أزرق": "#1B4F8A", "بنفسجي": "#5B3A8A",
          "احمر": "#A32B2B", "أحمر": "#A32B2B", "برتقالي": "#B4631B", "اسود": "#222222",
          "أسود": "#222222", "بني": "#6B4A2B", "تركواز": "#0E7C7B"}

# =====================================================================
# 2) أدوات مساعدة
# =====================================================================

def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.stdout.decode("utf-8", "replace")
    if p.returncode != 0:
        raise RuntimeError("فشل الأمر (%s): %s\n%s" % (p.returncode, " ".join(cmd), out[-3000:]))
    return out


def find_toolchain():
    sdk = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME") or ""
    bt = plat = None
    if sdk and os.path.isdir(sdk):
        bdir = os.path.join(sdk, "build-tools")
        if os.path.isdir(bdir) and sorted(os.listdir(bdir)):
            bt = os.path.join(bdir, sorted(os.listdir(bdir))[-1])
        pdir = os.path.join(sdk, "platforms")
        if os.path.isdir(pdir) and sorted(os.listdir(pdir)):
            plat = os.path.join(pdir, sorted(os.listdir(pdir))[-1], "android.jar")
    if not bt or not plat:
        raise RuntimeError("Android SDK مش موجود. ظبط ANDROID_SDK_ROOT (build-tools + platforms).")
    return bt, plat


def _hex_rgb(h):
    h = (h or DEFAULT_COLOR).strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6 or re.search(r"[^0-9a-fA-F]", h):
        h = DEFAULT_COLOR.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _png_bytes(w, h, pixel_fn):
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            r, g, b, a = pixel_fn(x, y)
            raw += bytes((r, g, b, a))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def write_icon(path, color):
    r, g, b = _hex_rgb(color)
    size = 192
    cx = cy = size / 2.0
    radius = size * 0.30
    corner = 28

    def in_rounded(x, y):
        pts = [(corner, corner), (size - corner, corner), (corner, size - corner), (size - corner, size - corner)]
        for (ox, oy) in pts:
            if (x < corner and ox == corner) or (x > size - corner and ox == size - corner):
                if (y < corner and oy == corner) or (y > size - corner and oy == size - corner):
                    if ((x - ox) ** 2 + (y - oy) ** 2) ** 0.5 > corner:
                        return False
        return True

    def px(x, y):
        d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
        if d < radius:
            return (255, 255, 255, 255)
        if not in_rounded(x, y):
            return (0, 0, 0, 0)
        return (r, g, b, 255)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(_png_bytes(size, size, px))


# =====================================================================
# 3) مولّد مشروع الأندرويد
# =====================================================================

MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="{pkg}"
    android:versionCode="{code}"
    android:versionName="{ver}">
    <uses-sdk android:minSdkVersion="21" android:targetSdkVersion="34" />
{perm}
    <application
        android:label="@string/app_name"
        android:icon="@mipmap/ic_launcher"
        android:theme="@style/AppTheme"
        android:allowBackup="true"
        android:supportsRtl="true">
        <activity android:name=".MainActivity" android:exported="true" android:label="@string/app_name">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
"""

STYLES = """<?xml version="1.0" encoding="utf-8"?>
<resources>
    <style name="AppTheme" parent="android:Theme.Material.Light.NoActionBar">
        <item name="android:colorPrimary">@color/primary</item>
        <item name="android:colorPrimaryDark">@color/primary_dark</item>
        <item name="android:colorAccent">@color/accent</item>
        <item name="android:windowBackground">#FFFDF8</item>
    </style>
</resources>
"""

COUNTER_JAVA = r"""package {pkg};

import android.app.Activity;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Vibrator;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

public class MainActivity extends Activity {{

    private int count = 0;
    private int target = 33;
    private TextView number;
    private TextView progress;
    private TextView credit;

    private int dp(int v) {{
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }}

    private LinearLayout.LayoutParams wrap() {{
        return new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
    }}

    private void buzz(int ms) {{
        try {{
            Vibrator v = (Vibrator) getSystemService(VIBRATOR_SERVICE);
            if (v != null && v.hasVibrator()) v.vibrate(ms);
        }} catch (Throwable ignored) {{}}
    }}

    private void render() {{
        number.setText(String.valueOf(count));
        int left = target - (count % target);
        progress.setText("الهدف " + target + "  •  باقي " + left);
    }}

    private void tap() {{
        count++;
        if (count % target == 0) buzz(70); else buzz(12);
        render();
    }}

    private Button makeButton(String label, int color, int sizeSp) {{
        Button b = new Button(this);
        b.setText(label);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp);
        b.setTextColor(Color.WHITE);
        b.setAllCaps(false);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(dp(22));
        b.setBackground(bg);
        return b;
    }}

    @Override
    protected void onCreate(Bundle savedInstanceState) {{
        super.onCreate(savedInstanceState);
        int primary = getResources().getColor(R.color.primary);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setBackgroundColor(Color.parseColor("#FFFDF8"));
        int pad = dp(18);
        root.setPadding(pad, pad, pad, pad);

        TextView header = new TextView(this);
        header.setText(getString(R.string.app_name));
        header.setTextSize(TypedValue.COMPLEX_UNIT_SP, 24);
        header.setTextColor(Color.WHITE);
        header.setGravity(Gravity.CENTER);
        header.setPadding(pad, dp(18), pad, dp(18));
        GradientDrawable hbg = new GradientDrawable();
        hbg.setColor(primary);
        hbg.setCornerRadius(dp(18));
        header.setBackground(hbg);
        header.setFocusable(true);
        header.setContentDescription(getString(R.string.app_name));
        root.addView(header, wrap());

        number = new TextView(this);
        number.setText("0");
        number.setTextSize(TypedValue.COMPLEX_UNIT_SP, 92);
        number.setTextColor(primary);
        number.setGravity(Gravity.CENTER);
        number.setPadding(0, dp(26), 0, dp(6));
        number.setFocusable(true);
        number.setContentDescription("العدد الحالي");
        root.addView(number, wrap());

        progress = new TextView(this);
        progress.setTextSize(TypedValue.COMPLEX_UNIT_SP, 18);
        progress.setTextColor(Color.parseColor("#5B5B5B"));
        progress.setGravity(Gravity.CENTER);
        progress.setPadding(0, 0, 0, dp(18));
        progress.setFocusable(true);
        root.addView(progress, wrap());

        Button tapBtn = makeButton("سبّح  +1", primary, 30);
        tapBtn.setContentDescription("زرار التسبيح، يزود العدد واحد");
        tapBtn.setOnClickListener(new View.OnClickListener() {{
            public void onClick(View v) {{ tap(); }}
        }});
        LinearLayout.LayoutParams tapLp = wrap();
        tapLp.height = dp(150);
        root.addView(tapBtn, tapLp);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);

        Button reset = makeButton("تصفير", Color.parseColor("#8A8A8A"), 18);
        reset.setContentDescription("تصفير العداد");
        reset.setOnClickListener(new View.OnClickListener() {{
            public void onClick(View v) {{ count = 0; buzz(30); render(); }}
        }});
        LinearLayout.LayoutParams halfLp = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        halfLp.topMargin = dp(14);
        row.addView(reset, halfLp);

        Button targetBtn = makeButton("الهدف: 33", Color.parseColor("#3D7EA6"), 18);
        targetBtn.setContentDescription("تغيير الهدف");
        final Button tb = targetBtn;
        targetBtn.setOnClickListener(new View.OnClickListener() {{
            public void onClick(View v) {{
                if (target == 33) target = 99; else if (target == 99) target = 1000; else target = 33;
                tb.setText("الهدف: " + target);
                render();
            }}
        }});
        LinearLayout.LayoutParams halfLp2 = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        halfLp2.topMargin = dp(14);
        row.addView(targetBtn, halfLp2);
        root.addView(row, wrap());

        credit = new TextView(this);
        credit.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        credit.setTextColor(Color.parseColor("#7A7A7A"));
        credit.setGravity(Gravity.CENTER);
        credit.setPadding(0, dp(22), 0, 0);
        credit.setFocusable(true);
        credit.setText(getString(R.string.credit));
        if (getString(R.string.credit).length() > 0) root.addView(credit, wrap());

        setContentView(root);
        render();
    }}
}}
"""

MAIN_JAVA = r"""package {pkg};

import android.app.Activity;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

public class MainActivity extends Activity {{

    private int dp(int v) {{
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }}

    private LinearLayout.LayoutParams wrap() {{
        return new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
    }}

    @Override
    protected void onCreate(Bundle savedInstanceState) {{
        super.onCreate(savedInstanceState);
        try {{
            buildUi();
        }} catch (Throwable t) {{
            TextView tv = new TextView(this);
            tv.setText(getString(R.string.app_name));
            tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
            tv.setPadding(dp(24), dp(24), dp(24), dp(24));
            setContentView(tv);
        }}
    }}

    private void buildUi() {{
        int primary = getResources().getColor(R.color.primary);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(Color.parseColor("#FFFDF8"));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setLayoutDirection({direction});
        int pad = dp(16);
        root.setPadding(pad, pad, pad, pad);
        scroll.addView(root, wrap());

        TextView header = new TextView(this);
        header.setText(getString(R.string.app_name));
        header.setTextSize(TypedValue.COMPLEX_UNIT_SP, 26);
        header.setTextColor(Color.WHITE);
        header.setGravity(Gravity.CENTER);
        header.setPadding(pad, dp(22), pad, dp(22));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(primary);
        bg.setCornerRadius(dp(18));
        header.setBackground(bg);
        header.setFocusable(true);
        header.setContentDescription(getString(R.string.app_name));
        root.addView(header, wrap());

        String[] titles = getResources().getStringArray(R.array.section_titles);
        String[] bodies = getResources().getStringArray(R.array.section_bodies);
        for (int i = 0; i < titles.length; i++) {{
            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.VERTICAL);
            card.setPadding(dp(16), dp(14), dp(16), dp(16));
            GradientDrawable cardBg = new GradientDrawable();
            cardBg.setColor(Color.WHITE);
            cardBg.setCornerRadius(dp(14));
            cardBg.setStroke(dp(1), Color.parseColor("#E6E0D4"));
            card.setBackground(cardBg);
            card.setFocusable(true);
            card.setContentDescription(titles[i] + ". " + bodies[i]);

            TextView t = new TextView(this);
            t.setText(titles[i]);
            t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 20);
            t.setTextColor(primary);
            t.setPadding(0, 0, 0, dp(8));
            card.addView(t, wrap());

            TextView body = new TextView(this);
            body.setText(bodies[i]);
            body.setTextSize(TypedValue.COMPLEX_UNIT_SP, 18);
            body.setTextColor(Color.parseColor("#2B2B2B"));
            body.setLineSpacing(dp(4), 1f);
            card.addView(body, wrap());

            LinearLayout.LayoutParams lp = wrap();
            lp.topMargin = dp(12);
            root.addView(card, lp);
        }}

        TextView footer = new TextView(this);
        footer.setText(getString(R.string.about));
        footer.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        footer.setTextColor(Color.parseColor("#6B6B6B"));
        footer.setGravity(Gravity.CENTER);
        footer.setPadding(pad, dp(22), pad, dp(8));
        LinearLayout.LayoutParams fp = wrap();
        fp.topMargin = dp(10);
        root.addView(footer, fp);

        setContentView(scroll);
    }}
}}
"""



WEB_JAVA = r"""package {pkg};

import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.view.KeyEvent;
import android.view.ViewGroup;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

public class MainActivity extends Activity {{

    private WebView web;

    @Override
    protected void onCreate(Bundle savedInstanceState) {{
        super.onCreate(savedInstanceState);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.WHITE);

        web = new WebView(this);
        web.setContentDescription(getString(R.string.app_name));
        WebSettings st = web.getSettings();
        st.setJavaScriptEnabled(true);
        st.setDomStorageEnabled(true);
        st.setLoadWithOverviewMode(true);
        st.setUseWideViewPort(true);
        web.setWebViewClient(new WebViewClient());
        web.loadUrl(getString(R.string.start_url));

        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);
    }}

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {{
        if (keyCode == KeyEvent.KEYCODE_BACK && web != null && web.canGoBack()) {{
            web.goBack();
            return true;
        }}
        return super.onKeyDown(keyCode, event);
    }}
}}
"""

def safe_package(spec, chat_id):
    raw = (spec.get("package") or "").strip().lower()
    if re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2,}", raw):
        return raw
    slug = re.sub(r"[^a-z0-9]+", "", (spec.get("app_name") or "").lower())[:10]
    if not slug:
        slug = "app" + hashlib.sha1((spec.get("app_name") or "").encode("utf-8")).hexdigest()[:5]
    return "com.appfactory.u%s.%s" % (str(chat_id).replace("-", "")[-6:], slug)


def generate_project(spec, workdir, chat_id=0):
    pkg = safe_package(spec, chat_id)
    name = (spec.get("app_name") or "تطبيقي").strip()[:60]
    sections = spec.get("sections") or []
    if not sections:
        sections = [{"title": name, "body": spec.get("description") or "تطبيق جديد."}]
    sections = sections[:MAX_SECTIONS]
    ver = str(spec.get("version") or "1.0")
    color = spec.get("color") or DEFAULT_COLOR
    r, g, b = _hex_rgb(color)
    dark = "#%02X%02X%02X" % (max(r - 30, 0), max(g - 30, 0), max(b - 30, 0))
    rtl = (spec.get("language") or "ar") == "ar"

    proj = os.path.join(workdir, "proj")
    if os.path.isdir(proj):
        shutil.rmtree(proj)
    res = os.path.join(proj, "res")
    src = os.path.join(proj, "src", *pkg.split("."))
    os.makedirs(os.path.join(res, "values"))
    os.makedirs(os.path.join(res, "mipmap-xxhdpi"))
    os.makedirs(src)

    is_web = (spec.get("type") or "content") == "web"
    perm = '    <uses-permission android:name="android.permission.INTERNET" />' if is_web else ""
    with open(os.path.join(proj, "AndroidManifest.xml"), "w", encoding="utf-8") as f:
        f.write(MANIFEST.format(pkg=pkg, ver=escape(ver), code=1, perm=perm))
    with open(os.path.join(res, "values", "styles.xml"), "w", encoding="utf-8") as f:
        f.write(STYLES)
    with open(os.path.join(res, "values", "colors.xml"), "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
                '    <color name="primary">%s</color>\n'
                '    <color name="primary_dark">%s</color>\n'
                '    <color name="accent">%s</color>\n</resources>\n' % (color, dark, color))

    titles = "".join("        <item>%s</item>\n" % escape(s.get("title", "")) for s in sections)
    bodies = "".join("        <item>%s</item>\n" % escape(s.get("body", "")) for s in sections)
    credit = (spec.get("credit") or "").strip()[:60]
    about = spec.get("about") or (("تطوير: " + credit) if credit else "الإصدار %s" % ver)
    with open(os.path.join(res, "values", "strings.xml"), "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
                '    <string name="app_name">%s</string>\n'
                '    <string name="about">%s</string>\n'
                '    <string name="credit">%s</string>\n'
                '    <string name="start_url">%s</string>\n'
                '    <string-array name="section_titles">\n%s    </string-array>\n'
                '    <string-array name="section_bodies">\n%s    </string-array>\n'
                '</resources>\n' % (escape(name), escape(about),
                                     escape(spec.get("url") or "https://example.com"), titles, bodies, escape(credit)))

    is_game = (spec.get("type") or "") == "game"
    if is_game:
        raw = os.path.join(res, "raw")
        os.makedirs(raw, exist_ok=True)
        rows_java = ""
        for i in range(0, len(GAME_SOUNDS), 2):
            pair = GAME_SOUNDS[i:i + 2]
            n_row = i // 2 + 1
            row = '        LinearLayout row%d = new LinearLayout(this);\n' % n_row
            row += '        row%d.setOrientation(LinearLayout.HORIZONTAL);\n' % n_row
            for j, (label, freqs) in enumerate(pair):
                idx = i + j + 1
                synth_wav(os.path.join(raw, "snd%d.wav" % idx), freqs)
                row += '        row%d.addView(pad("%s", R.raw.snd%d, %d));\n' % (n_row, label, idx, idx)
            row += '        root.addView(row%d);\n' % n_row
            rows_java += row
        for name, url, desc in gh_search("cc0 sound effects wav", 3)[:1]:
            log("sound resource candidate:", name, url[:60])

    write_icon(os.path.join(res, "mipmap-xxhdpi", "ic_launcher.png"), color)
    with open(os.path.join(src, "MainActivity.java"), "w", encoding="utf-8") as f:
        if is_web:
            f.write(WEB_JAVA.format(pkg=pkg))
        elif (spec.get("type") or "") == "counter":
            f.write(COUNTER_JAVA.format(pkg=pkg))
        elif is_game:
            f.write(GAME_JAVA.format(pkg=pkg, rows=rows_java))
        else:
            f.write(MAIN_JAVA.format(pkg=pkg,
                                     direction="View.LAYOUT_DIRECTION_RTL" if rtl else "View.LAYOUT_DIRECTION_LTR"))
    return proj, pkg


def build_apk(spec, workdir, chat_id=0, keystore=None):
    bt, android_jar = find_toolchain()
    proj, pkg = generate_project(spec, workdir, chat_id)
    out = os.path.join(workdir, "out")
    os.makedirs(out, exist_ok=True)

    res_zip = os.path.join(out, "res.zip")
    run([os.path.join(bt, "aapt2"), "compile", "--dir", os.path.join(proj, "res"), "-o", res_zip])

    base_apk = os.path.join(out, "base.apk")
    gen = os.path.join(out, "gen")
    os.makedirs(gen, exist_ok=True)
    run([os.path.join(bt, "aapt2"), "link", "-o", base_apk, "-I", android_jar,
         "--manifest", os.path.join(proj, "AndroidManifest.xml"), "-R", res_zip, "--java", gen,
         "--min-sdk-version", "21", "--target-sdk-version", "34",
         "--version-code", "1", "--version-name", str(spec.get("version") or "1.0"),
         "--auto-add-overlay"])

    classes_dir = os.path.join(out, "classes")
    os.makedirs(classes_dir, exist_ok=True)
    java_files = [os.path.join(gen, *pkg.split("."), "R.java")]
    for root, _d, files in os.walk(os.path.join(proj, "src")):
        for fn in files:
            if fn.endswith(".java"):
                java_files.append(os.path.join(root, fn))
    run(["javac", "-source", "8", "-target", "8", "-nowarn",
         "-bootclasspath", android_jar, "-d", classes_dir] + java_files)

    dex_dir = os.path.join(out, "dex")
    os.makedirs(dex_dir, exist_ok=True)
    class_files = [os.path.join(r, f) for r, _d, fs in os.walk(classes_dir) for f in fs if f.endswith(".class")]
    run([os.path.join(bt, "d8"), "--lib", android_jar, "--min-api", "21", "--output", dex_dir] + class_files)

    unsigned = os.path.join(out, "unsigned.apk")
    with zipfile.ZipFile(base_apk) as zin, zipfile.ZipFile(unsigned, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.write(os.path.join(dex_dir, "classes.dex"), "classes.dex")

    aligned = os.path.join(out, "aligned.apk")
    run([os.path.join(bt, "zipalign"), "-f", "-p", "4", unsigned, aligned])

    if not keystore:
        keystore = os.path.join(os.path.dirname(os.path.abspath(__file__)), "appfactory.jks")
    if not os.path.exists(keystore):
        # مفيش مفتاح توقيع: نعمل واحد جديد (JKS عشان apksigner يقدر يقراه في كل إصدارات build-tools)
        run(["keytool", "-genkeypair", "-keystore", keystore, "-storetype", "JKS",
             "-alias", "appfactory", "-storepass", "appfactory", "-keypass", "appfactory",
             "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
             "-dname", "CN=App Factory, O=App Factory, C=EG"])
        if not os.path.exists(keystore):
            raise RuntimeError("keytool مأنشأش ملف التوقيع")

    final = os.path.join(out, "app.apk")
    run([os.path.join(bt, "apksigner"), "sign", "--ks", keystore,
         "--ks-key-alias", "appfactory",
         "--ks-pass", "pass:appfactory", "--key-pass", "pass:appfactory", "--out", final, aligned])
    run([os.path.join(bt, "apksigner"), "verify", final])
    return final, pkg


# =====================================================================
# 4) تليجرام
# =====================================================================

def api(method, payload=None, timeout=60):
    url = "%s/bot%s/%s" % (TELEGRAM_API, BOT_TOKEN, method)
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            log("HTTP", method, e.code, body[:400])
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(3 + attempt * 4)
                continue
            return {"ok": False, "description": body}
        except Exception as e:  # noqa
            log("ERR", method, repr(e))
            if attempt < 2:
                time.sleep(3 + attempt * 4)   # الشبكة بتتقفل أحيانا، نجرب تاني
                continue
            return {"ok": False, "description": str(e)}
    return {"ok": False, "description": "network failed"}


def api_multipart(method, fields, file_field, file_path, timeout=180):
    boundary = "----af" + uuid.uuid4().hex
    body = bytearray()
    for k, v in fields.items():
        body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                 % (boundary, k, v)).encode("utf-8")
    fname = os.path.basename(file_path)
    body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
             "Content-Type: application/vnd.android.package-archive\r\n\r\n"
             % (boundary, file_field, fname)).encode("utf-8")
    with open(file_path, "rb") as f:
        body += f.read()
    body += ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    url = "%s/bot%s/%s" % (TELEGRAM_API, BOT_TOKEN, method)
    raw_body = bytes(body)
    for attempt in range(3):
        req = urllib.request.Request(url, data=raw_body,
                                     headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body_txt = e.read().decode("utf-8", "replace")
            log("HTTP", method, e.code, body_txt[:400])
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(3 + attempt * 4)
                continue
            return {"ok": False, "description": body_txt}
        except Exception as e:  # noqa
            log("ERR", method, repr(e))
            if attempt < 2:
                time.sleep(3 + attempt * 4)   # reset من الشبكة -> نجرب تاني
                continue
            return {"ok": False, "description": str(e)}
    return {"ok": False, "description": "network failed"}


# رد بالخاصية الأصلية في تليجرام: كل رد بيكون رد على رسالة المستخدم نفسها
REPLY_TO = {"id": 0}


def _with_reply(payload):
    rid = REPLY_TO.get("id") or 0
    if rid:
        payload["reply_parameters"] = {"message_id": int(rid),
                                       "allow_sending_without_reply": True}
    return payload


def send(chat_id, text, keyboard=None):
    payload = _with_reply({"chat_id": chat_id, "text": text,
                           "disable_web_page_preview": True})
    if keyboard:
        payload["reply_markup"] = {"inline_keyboard": keyboard}
    return api("sendMessage", payload)


def send_doc(chat_id, path, caption):
    return api_multipart("sendDocument", {"chat_id": str(chat_id), "caption": caption},
                         "document", path)


def send_voice(chat_id, path, caption=""):
    fields = {"chat_id": str(chat_id)}
    if caption:
        fields["caption"] = caption[:1000]
    rid = REPLY_TO.get("id") or 0
    if rid:
        fields["reply_parameters"] = json.dumps({"message_id": int(rid),
                                                 "allow_sending_without_reply": True})
    return api_multipart("sendVoice", fields, "voice", path)


GEMINI_VOICES = [
    ("Kore", "أنثى هادئة"),
    ("Puck", "شاب حيوي"),
    ("Charon", "رجل رسمي"),
    ("Fenrir", "رجل متحمس"),
    ("Aoede", "أنثى مرحة"),
    ("Leda", "بنت صغيرة"),
    ("Achird", "صوت ودود"),
    ("Achernar", "صوت ناعم"),
]
VOICE_BY_STYLE = [
    (("رجالي", "رجل", "راجل", "ولد", "male"), "Charon"),
    (("أنثى", "انثى", "بنت", "نسائي", "female"), "Kore"),
    (("طفل", "صغير", "عيل", "child"), "Leda"),
    (("حماسي", "حماس", "متحمس", "قوي", "اقوى", "أقوى", "energetic"), "Fenrir"),
    (("حيوي", "مرح", "energetic"), "Puck"),
    (("هادي", "هادئ", "ناعم", "calm", "soft"), "Achernar"),
    (("رسمي", "جدي", "مذيع", "formal"), "Alnilam"),
    (("ودود", "طبيعي", "صديق", "friendly"), "Achird"),
]
VOICE_CHANGE_WORDS = ("غير صوتك", "غيّر صوتك", "بدل صوتك", "بدّل صوتك", "صوت تاني",
                      "صوت تانى", "صوت مختلف", "غير الصوت", "غيّر الصوت", "غير لي صوتك",
                      "change your voice", "change voice")
VOICE_SAMPLE = "أهلا بيك، ده صوتي الجديد. قولي تحب نعمل إيه النهاردة؟"


def wants_voice_change(text):
    t = (text or "").lower()
    if any(w in t for w in VOICE_CHANGE_WORDS):
        return True
    # "غيّر لي صوتك"، "عايز صوتك يبقى أقوى" ...
    if "صوتك" in t and any(v in t for v in ("غير", "غيّر", "تغير", "بدل", "بدّل", "خلي", "خلى",
                                               "اقوى", "أقوى", "عايز")):
        return True
    return False


def voice_menu():
    rows = [[{"text": "%s - %s" % (n, d), "callback_data": "v:" + n}] for n, d in GEMINI_VOICES]
    rows.append([{"text": "صوت عشوائي", "callback_data": "v:random"}])
    return rows


def pick_voice_from_text(text):
    t = (text or "").lower()
    for name, _ in GEMINI_VOICES:
        if name.lower() in t:
            return name
    for words, name in VOICE_BY_STYLE:
        if any(w in t for w in words):
            return name
    return None


FFMPEG_CACHE = {"path": None, "tried": False}


def ffmpeg_bin():
    """يلاقي ffmpeg، ولو مش موجود بيحاول يثبته (مجاني) مرة واحدة."""
    if FFMPEG_CACHE["tried"]:
        return FFMPEG_CACHE["path"]
    FFMPEG_CACHE["tried"] = True
    p = shutil.which("ffmpeg")
    if p:
        FFMPEG_CACHE["path"] = p
        return p
    for c in ("/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/instinct/media/bin/ffmpeg"):
        if os.path.exists(c):
            FFMPEG_CACHE["path"] = c
            return c
    log("ffmpeg not found, trying install")
    for cmd in (["sudo", "-n", "apt-get", "update"], ["sudo", "-n", "apt-get", "install", "-y", "ffmpeg"],
                ["apt-get", "install", "-y", "ffmpeg"]):
        try:
            subprocess.run(cmd, capture_output=True, timeout=300)
        except Exception as e:  # noqa
            log("ffmpeg install failed", repr(e)[:120])
        p = shutil.which("ffmpeg")
        if p:
            log("ffmpeg installed at", p)
            FFMPEG_CACHE["path"] = p
            return p
    log("ffmpeg unavailable")
    return None


def tts_ogg(text, voice=None):
    """يحوّل النص لرسالة صوتية OGG/Opus بموديل Gemini. بيرجع المسار أو None."""
    if not GEMINI_API_KEY or not text.strip():
        log("tts skipped: no gemini key or empty text")
        return None
    ff = ffmpeg_bin()
    if not ff:
        log("tts skipped: no ffmpeg")
        return None
    url = ("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
           % (GEMINI_TTS_MODEL, GEMINI_API_KEY))
    body = {"contents": [{"parts": [{"text": text[:900]}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {
                                     "prebuiltVoiceConfig": {"voiceName": voice or GEMINI_VOICE}}}}}
    out = None
    for attempt in (1, 2, 3):
        try:
            out = _post_json(url, body, timeout=90)
            break
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:200]
            except Exception:
                pass
            log("tts http error", e.code, detail)
            if e.code in (400, 429, 500, 503) and attempt < 3:
                time.sleep(13)      # الحد المجاني 3 طلبات في الدقيقة
                continue
            return None
        except Exception as e:  # noqa
            log("tts failed", repr(e)[:200])
            return None
    if not out:
        return None
    try:
        for part in (out["candidates"][0]["content"]["parts"] or []):
            inline = part.get("inlineData") or part.get("inline_data")
            if not inline:
                continue
            raw = base64.b64decode(inline["data"])
            tmpdir = tempfile.mkdtemp(prefix="tts_")
            pcm = os.path.join(tmpdir, "a.pcm")
            ogg = os.path.join(tmpdir, "a.ogg")
            with open(pcm, "wb") as f:
                f.write(raw)
            conv = subprocess.run([ff, "-v", "error", "-y", "-f", "s16le", "-ar", "24000",
                                   "-ac", "1", "-i", pcm, "-c:a", "libopus", "-b:a", "32k", ogg],
                                  capture_output=True, timeout=120)
            if conv.returncode != 0:
                log("ffmpeg convert failed", (conv.stderr or b"")[:200])
            if os.path.exists(ogg) and os.path.getsize(ogg) > 500:
                log("tts ok bytes:", os.path.getsize(ogg))
                return ogg
    except Exception as e:
        log("tts convert failed", repr(e)[:200])
    return None


def answer_cb(cb_id, text=""):
    return api("answerCallbackQuery", {"callback_query_id": cb_id, "text": text[:190]})


def kb(rows):
    return rows


# =====================================================================
# 4b) الذكاء الاصطناعي: وصف حر -> مواصفات تطبيق
# =====================================================================

AI_SYSTEM = (
    "أنت تبني تطبيقات أندرويد بسيطة من وصف المستخدم بالعربي.\n"
    "أرجع JSON فقط بدون أي شرح وبدون علامات كود، بالشكل:\n"
    '{"app_name": "...", "sections": [{"title": "...", "body": "..."}]}\n'
    "قواعد:\n"
    "- app_name قصير وواضح، حتى 40 حرف.\n"
    "- من 3 لـ 10 أقسام، وكل body من 150 لـ 600 حرف.\n"
    "- عربي فصيح مبسط، بدون إيموجي.\n"
    "- ممنوع تأليف آيات قرآنية أو أحاديث أو نسبتها للنبي. استخدم نصوصا مشهورة موثوقة فقط،"
    " ولو مش متأكد اكتب محتوى عام.\n"
    "- المحتوى يخدم طلب المستخدم مباشرة.\n"
    "- لو الطلب تطبيق أزرار أو عدّاد (زي السبحة أو التسبيح أو عدّاد)، أرجع:\n"
    '  {"type": "counter", "app_name": "..."} مع sections فاضية.\n'
    "- غير كده سيب النوع content."
)


def _post_json(url, payload, headers=None, timeout=70):
    h = {"Content-Type": "application/json", "User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _get_json(url, timeout=45):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _scrub_leak(t):
    """يشيل أي كلام من الموديل بيتكلم فيه مع نفسه أو عن البرومبت."""
    if not t:
        return t
    t = re.split(r"(?i)\[main frame", t)[0]
    t = re.sub(r"(?i)let'?s refine:?", " ", t)
    keep = []
    for ln in t.splitlines():
        s = ln.strip()
        low = s.lower()
        if s.startswith("(") and any(k in low for k in ("prompt", "wait", "refine", "character", "system")):
            continue
        if any(k in low for k in ("prompt says", "break character", "i shouldn't", "let's refine")):
            continue
        if low.startswith(("wait,", "hmm,", "okay, so")):
            continue
        keep.append(ln)
    out = "\n".join(keep).strip()
    return re.sub(r"\n{3,}", "\n\n", out)


def _clean_model_text(t):
    t = t or ""
    t = re.sub(r"(?is) thinking.*?</think>", " ", t)
    t = re.sub(r"(?is)<thinking>.*?</thinking>", " ", t)
    return _scrub_leak(t).strip()


def _extract_json(text):
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.lower().startswith("json"):
            t = t[4:]
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(t[i:j + 1])
    except Exception:
        return None


def clean_spec(obj):
    if not isinstance(obj, dict):
        return None
    name = str(obj.get("app_name") or "").strip()[:60]
    secs = []
    for s in (obj.get("sections") or [])[:MAX_SECTIONS]:
        if not isinstance(s, dict):
            continue
        t = str(s.get("title") or "").strip()[:60]
        b = str(s.get("body") or "").strip()[:MAX_SECTION_CHARS]
        if t and b:
            secs.append({"title": t, "body": b})
    kind = str(obj.get("type") or "content").strip().lower()
    if kind not in ("content", "web", "counter", "game"):
        kind = "content"
    if not name:
        return None
    if kind not in ("counter", "game") and not secs:
        return None
    return {"app_name": name, "sections": secs, "type": kind}


# =====================================================================
# 4c) أدوات عامة: بحث في GitHub، تنزيل ملفات، وأصوات حقيقية للتطبيقات
# =====================================================================

def gh_search(query, limit=5):
    """بحث في GitHub عن مستودعات (من غير مفتاح)."""
    url = ("https://api.github.com/search/repositories?q=%s&sort=stars&order=desc&per_page=%d"
           % (urllib.parse.quote(query), limit))
    try:
        out = _gh_get(url)
        items = out.get("items") or []
        found = [(i.get("full_name"), i.get("html_url"), i.get("description") or "") for i in items]
        log("gh search", query[:40], "->", len(found), "repos")
        return found
    except Exception as e:  # noqa
        log("gh search failed", repr(e)[:140])
        return []


def download_file(url, dest, max_mb=6):
    """ينزّل ملف من النت ويحفظه. بيرجع المسار أو None."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=45) as r:
            data = r.read(max_mb * 1024 * 1024 + 1)
        if not data or len(data) > max_mb * 1024 * 1024:
            return None
        with open(dest, "wb") as f:
            f.write(data)
        log("downloaded", url[:60], len(data), "bytes")
        return dest
    except Exception as e:  # noqa
        log("download failed", url[:60], repr(e)[:120])
        return None


def synth_wav(path, freqs, dur_ms=320, rate=22050):
    """يعمل ملف WAV حقيقي (نغمات) من غير أي مكتبة خارجية."""
    import math
    import struct
    import wave
    n = int(rate * dur_ms / 1000.0)
    frames = bytearray()
    for i in range(n):
        t = i / float(rate)
        env = min(1.0, i / 400.0) * min(1.0, (n - i) / 800.0)
        val = 0.0
        for f in freqs:
            val += math.sin(2 * math.pi * f * t)
        val = int(max(-1.0, min(1.0, (val / max(1, len(freqs))) * env)) * 26000)
        frames += struct.pack("<h", val)
    w = wave.open(path, "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(rate)
    w.writeframes(bytes(frames))
    w.close()
    return path


GAME_SOUNDS = [
    ("صوت ١", [523, 659]),
    ("صوت ٢", [659, 784]),
    ("صوت ٣", [784, 988]),
    ("صوت ٤", [440, 554]),
    ("صوت ٥", [988, 1175]),
    ("صوت ٦", [392, 494]),
]

GAME_JAVA = r"""package {pkg};

import android.app.Activity;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.media.MediaPlayer;
import android.os.Bundle;
import android.os.Vibrator;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

public class MainActivity extends Activity {{
    private int score = 0;
    private TextView scoreView;
    private TextView hintView;
    private MediaPlayer mp;

    private void play(int res) {{
        try {{
            if (mp != null) {{ mp.release(); }}
            mp = MediaPlayer.create(this, res);
            if (mp != null) {{ mp.start(); }}
        }} catch (Exception e) {{ }}
        try {{
            Vibrator v = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
            if (v != null) {{ v.vibrate(35); }}
        }} catch (Exception e) {{ }}
    }}

    private Button pad(String label, final int res, final int points) {{
        Button b = new Button(this);
        b.setText(label);
        b.setTextSize(18);
        b.setAllCaps(false);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp.setMargins(6, 6, 6, 6);
        b.setLayoutParams(lp);
        b.setOnClickListener(new View.OnClickListener() {{
            public void onClick(View v) {{
                score += points;
                scoreView.setText("النقاط: " + score);
                hintView.setText("آخر صوت: " + ((Button) v).getText());
                play(res);
            }}
        }});
        return b;
    }}

    @Override
    protected void onCreate(Bundle b) {{
        super.onCreate(b);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#0E1B17"));
        root.setPadding(28, 44, 28, 28);
        root.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);

        TextView title = new TextView(this);
        title.setText(getString(R.string.app_name));
        title.setTextSize(24);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(Color.WHITE);
        title.setGravity(Gravity.CENTER);
        root.addView(title);

        scoreView = new TextView(this);
        scoreView.setText("النقاط: 0");
        scoreView.setTextSize(32);
        scoreView.setTextColor(Color.parseColor("#4ADE80"));
        scoreView.setGravity(Gravity.CENTER);
        scoreView.setPadding(0, 20, 0, 14);
        root.addView(scoreView);

        hintView = new TextView(this);
        hintView.setText("دوس على أي زرار تسمع صوته");
        hintView.setTextSize(16);
        hintView.setTextColor(Color.parseColor("#9FB3AD"));
        hintView.setGravity(Gravity.CENTER);
        hintView.setPadding(0, 0, 0, 16);
        root.addView(hintView);

{rows}
        Button reset = new Button(this);
        reset.setText("تصفير النقاط");
        reset.setOnClickListener(new View.OnClickListener() {{
            public void onClick(View v) {{
                score = 0;
                scoreView.setText("النقاط: 0");
            }}
        }});
        root.addView(reset);

        TextView credit = new TextView(this);
        credit.setText(getString(R.string.credit));
        credit.setTextSize(13);
        credit.setTextColor(Color.parseColor("#7A8C86"));
        credit.setGravity(Gravity.CENTER);
        credit.setPadding(0, 26, 0, 0);
        root.addView(credit);

        ScrollView sc = new ScrollView(this);
        sc.addView(root);
        setContentView(sc);
    }}

    @Override
    protected void onDestroy() {{
        if (mp != null) {{ mp.release(); mp = null; }}
        super.onDestroy();
    }}
}}
"""


# =====================================================================
# 4d) الوكيل العام: متصفح حقيقي (Playwright) ينفذ مهام على أي موقع
# =====================================================================

WEB_READY = {"ok": False, "tried": False}

# حساب جوجل بتاع البوت (لكل المستخدمين). بيتقرأ من أسرار المستودع، مش من الشات.
BOT_GOOGLE_EMAIL = os.environ.get("BOT_GOOGLE_EMAIL", "")
BOT_GOOGLE_PASSWORD = os.environ.get("BOT_GOOGLE_PASSWORD", "")
OWNER_CHAT_ID = int(os.environ.get("OWNER_CHAT_ID", "7784426496"))


def ensure_browser():
    """يتأكد إن Playwright و Chromium موجودين (تنزيل مجاني مرة واحدة لكل تشغيل)."""
    if WEB_READY["tried"]:
        return WEB_READY["ok"]
    WEB_READY["tried"] = True
    try:
        import playwright  # noqa
    except ImportError:
        log("installing playwright")
        try:
            subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "playwright"],
                           timeout=900, capture_output=True)
        except Exception as e:  # noqa
            log("pip playwright failed", repr(e)[:120])
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            br = p.chromium.launch(args=["--no-sandbox"])
            br.close()
        WEB_READY["ok"] = True
        log("browser ready")
        return True
    except Exception as e:  # noqa
        log("chromium launch failed, installing", repr(e)[:140])
    try:
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"],
                       timeout=1200, capture_output=True)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            br = p.chromium.launch(args=["--no-sandbox"])
            br.close()
        WEB_READY["ok"] = True
        log("browser installed and ready")
    except Exception as e:  # noqa
        log("browser install failed", repr(e)[:160])
    return WEB_READY["ok"]


def page_elements(pg, limit=18):
    """قائمة العناصر اللي ينفع يتعامل معاها في الصفحة (مش شريط عنوان المتصفح)."""
    items = []
    try:
        data = pg.evaluate("""() => {
            const out = [];
            document.querySelectorAll('input,textarea,button,a,select').forEach(el => {
                const r = el.getBoundingClientRect();
                if (r.width < 2 || r.height < 2) return;
                const txt = (el.innerText || el.value || '').trim().slice(0, 40);
                const label = (el.getAttribute('aria-label') || el.getAttribute('placeholder') ||
                               el.getAttribute('name') || el.id || '').slice(0, 40);
                const kind = el.tagName.toLowerCase() + (el.type ? '[' + el.type + ']' : '');
                if (!txt && !label) return;
                out.push(kind + ' | ' + label + ' | ' + txt);
            });
            return out.slice(0, 60);
        }""")
        for row in data or []:
            if row not in items:
                items.append(row)
    except Exception as e:  # noqa
        log("elements read failed", repr(e)[:100])
    return "\n".join(items[:limit])


def page_digest(pg, limit=2200):
    """نص الصفحة + العناصر القابلة للاستخدام، اللي الموديل بيقراهم عشان يقرر."""
    try:
        txt = pg.inner_text("body", timeout=15000)
    except Exception:
        try:
            txt = pg.content()
        except Exception:
            txt = ""
    txt = re.sub(r"\n{3,}", "\n\n", (txt or "").strip())
    return txt[:limit] + "\n\n[عناصر الصفحة]\n" + page_elements(pg)


WEB_SYSTEM = (
    "إنت وكيل بيستخدم متصفح كروم حقيقي عشان ينفذ مهمة على موقع نت بالنيابة عن المستخدم.\n"
    "معاك عنوان الصفحة الحالية، ونصها، والخطوات اللي عملتها قبل كده.\n"
    "اختار خطوة واحدة بس في كل مرة، وأرجع JSON فقط بدون أي شرح:\n"
    '{"action":"goto","url":"https://..."}\n'
    '{"action":"click","text":"نص الزرار أو اللينك"}\n'
    '{"action":"fill","label":"اسم أو وصف الحقل","value":"القيمة"}\n'
    '{"action":"press","key":"Enter"}\n'
    '{"action":"done","answer":"الخلاصة النهائية للمستخدم بالعربي المصري"}\n'
    "قواعد: استخدم بس العناصر اللي في قسم [عناصر الصفحة] (شريط عنوان المتصفح مش منها). "
    "متكررش نفس الخطوة اللي فشلت. لو وصلت للمعلومة أو خلصت المهمة استخدم done. "
    "لو الصفحة فيها تسجيل دخول جوجل والبوت عنده حساب، املأه. ممنوع أي دفع أو شراء."
)


def _web_action(pg, act):
    """تنفيذ خطوة واحدة على المتصفح. بيرجع وصف اللي حصل."""
    a = (act.get("action") or "").lower()
    if a == "goto":
        url = act.get("url") or ""
        if not url.startswith(("http://", "https://")):
            return "رابط غير صالح"
        pg.goto(url, timeout=45000, wait_until="domcontentloaded")
        return "فتحت %s" % url
    if a == "click":
        text = (act.get("text") or "").strip()
        for sel in ("text=%s" % text, "a:has-text('%s')" % text, "button:has-text('%s')" % text):
            try:
                pg.click(sel, timeout=5000)
                return "دست على %s" % text
            except Exception:
                continue
        return "ملقيتش حاجة اسمها %s" % text
    if a == "fill":
        label = (act.get("label") or "").strip()
        value = act.get("value") or ""
        for sel in ("input[aria-label*='%s']" % label, "input[placeholder*='%s']" % label,
                    "input[name*='%s']" % label, "input[type='email']", "input[type='password']"):
            try:
                pg.fill(sel, value, timeout=3000)
                return "كتبت في %s" % label
            except Exception:
                continue
        return "ملقيتش حقل %s" % label
    if a == "press":
        pg.keyboard.press(act.get("key") or "Enter")
        return "دست %s" % (act.get("key") or "Enter")
    return "خطوة غير معروفة"


def web_agent(chat_id, goal, max_steps=8):
    """ينفذ مهمة على موقع بمتصفح حقيقي. بيرجع نص النتيجة أو None."""
    if not ensure_browser():
        return None
    from playwright.sync_api import sync_playwright
    steps = []
    try:
        with sync_playwright() as p:
            br = p.chromium.launch(args=["--no-sandbox"])
            ctx = br.new_context(locale="ar-EG", user_agent=USER_AGENT)
            pg = ctx.new_page()
            pg.set_default_timeout(30000)
            for i in range(max_steps):
                digest = page_digest(pg)
                user = ("المهمة: %s\n\nالخطوات السابقة:\n%s\n\nالصفحة الحالية: %s\n\nنص الصفحة:\n%s"
                        % (goal[:400], "\n".join(steps[-6:]) or "لا شيء",
                           pg.url, digest))
                label, raw = ask_models(WEB_SYSTEM, user, max_tries=4, timeout=50)
                act = _extract_json(_clean_model_text(raw or ""))
                if not act:
                    steps.append("رد الموديل مش مفهوم")
                    continue
                if (act.get("action") or "").lower() == "done":
                    ans = (act.get("answer") or "").strip()
                    log("web task done in", i + 1, "steps")
                    return ans or "خلصت المهمة."
                # تسجيل دخول جوجل بحساب البوت لو الطلب عليه
                if BOT_GOOGLE_EMAIL and "accounts.google.com" in pg.url and act.get("action") == "fill":
                    lab = (act.get("label") or "").lower()
                    if "password" in lab or "كلمة" in lab:
                        act["value"] = BOT_GOOGLE_PASSWORD
                res = _web_action(pg, act)
                steps.append("%s -> %s" % (json.dumps(act, ensure_ascii=False)[:120], res))
                log("web step", i + 1, res[:80])
            final = page_digest(pg, 900)
            return "وصلت لآخر خطوة. آخر حاجة في الصفحة: %s" % final[:600]
    except Exception as e:  # noqa
        log("web agent failed", repr(e)[:160])
        return None


def looks_like_web_task(text):
    """مهمة على موقع نت: فتح موقع، تسجيل، تعبئة فورم، حجز، تنزيل."""
    t = (text or "").lower()
    if "http://" in t or "https://" in t:
        return True
    if any(w in t for w in ("سجل دخول", "سجّل دخول", "اعمل حساب", "نفذ مهمة", "browser")):
        return True
    site = ("موقع", "site", "website", "صفحة")
    verbs = ("افتح", "ادخل", "سجل", "سجّل", "ابحث في", "بحث في", "املأ", "احجز", "نزل", "حمّل", "اشترك")
    return any(x in t for x in site) and any(v in t for v in verbs)


def tg_download(file_id):
    """ينزّل ملف من تليجرام ويرجع البايتات (حد 20 ميجا)."""
    r = api("getFile", {"file_id": file_id})
    fp = (r.get("result") or {}).get("file_path")
    if not fp:
        log("getFile failed", str(r)[:200])
        return None
    url = "%s/file/bot%s/%s" % (TELEGRAM_API, BOT_TOKEN, fp)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.read()
    except Exception as e:
        log("download failed", repr(e)[:200])
        return None


def transcribe_audio(data, ext="ogg"):
    """تحويل الصوت لنص عبر Whisper المجاني على Groq."""
    if not GROQ_API_KEY or not data:
        return None
    boundary = "----stt" + uuid.uuid4().hex
    body = bytearray()
    for k, v in (("model", STT_MODEL), ("language", "ar"), ("response_format", "json"),
                 ("temperature", "0")):
        body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                 % (boundary, k, v)).encode()
    body += ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"voice.%s\"\r\n"
             "Content-Type: audio/ogg\r\n\r\n" % (boundary, ext)).encode()
    body += data
    body += ("\r\n--%s--\r\n" % boundary).encode()
    req = urllib.request.Request(STT_URL, data=bytes(body), headers={
        "Authorization": "Bearer " + GROQ_API_KEY,
        "Content-Type": "multipart/form-data; boundary=%s" % boundary,
        "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.loads(r.read().decode("utf-8"))
        text = (out.get("text") or "").strip()
        log("stt ok, chars:", len(text))
        return text or None
    except Exception as e:
        log("stt failed", repr(e)[:200])
        return None


APP_NOUNS = ("تطبيق", "تطبيقات", "ابلكيشن", "أبلكيشن", "ابليكيشن", "apk", "برنامج",
             "لعبة", "لعبه", "game app")
APP_VERBS = ("اعمل", "اعملي", "ابني", "ابنِ", "اصنع", "عايز", "محتاج", "عندي فكرة")


GH_WORDS = ("جيت هاب", "جيتهاب", "جيثب", "جت هاب", "github")


def looks_like_github_search(text):
    """بحث حقيقي على GitHub: كلمة GitHub، أو كلمة مستودع/ريبو مع فعل بحث."""
    t = (text or "").lower()
    has_gh = any(w in t for w in GH_WORDS)
    has_repo = any(w in t for w in ("مستودع", "ريبو", "repository", "repo"))
    if not (has_gh or has_repo):
        return False
    return any(v in t for v in ("ابحث", "دور", "بحث", "هات", "جيب", "لاقي", "رابط", "search", "find"))


GH_TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""


def _gh_token():
    """التوكن بتاع الـcheckout في Actions، عشان حد GitHub يبقى 5000/ساعة."""
    global GH_TOKEN
    if GH_TOKEN:
        return GH_TOKEN
    try:
        out = subprocess.run(["git", "config", "--get", "http.https://github.com/.extraheader"],
                             capture_output=True, text=True, timeout=10)
        line = (out.stdout or "").strip()
        if "basic" in line.lower():
            dec = base64.b64decode(line.split()[-1]).decode("utf-8", "replace")
            tok = dec.split(":", 1)[-1].strip()
            if tok:
                GH_TOKEN = tok
                return GH_TOKEN
    except Exception as e:  # noqa
        log("gh token lookup failed", repr(e)[:120])
    return ""


def _gh_get(url, timeout=30):
    """طلب GitHub، بمفتاح لو موجود عشان الحد يبقى 5000/ساعة بدل 10/دقيقة."""
    h = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    tok = _gh_token()
    if tok:
        h["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def gh_users(query, limit=3):
    """بحث عن مستخدمين على GitHub (من غير مفتاح)."""
    url = ("https://api.github.com/search/users?q=%s&per_page=%d"
           % (urllib.parse.quote(query), limit))
    try:
        out = _gh_get(url)
        return [(i.get("login"), i.get("html_url")) for i in (out.get("items") or [])]
    except Exception as e:  # noqa
        log("gh users failed", repr(e)[:140])
        return []


def gh_user_repos(login, limit=5):
    """أحدث مستودعات مستخدم معيّن على GitHub."""
    url = ("https://api.github.com/users/%s/repos?sort=updated&per_page=%d"
           % (urllib.parse.quote(login), limit))
    try:
        out = _gh_get(url)
        return [(r.get("full_name"), r.get("html_url"), r.get("description") or "")
                for r in (out or [])]
    except Exception as e:  # noqa
        log("gh repos failed", repr(e)[:140])
        return []


def _gh_clean_query(text):
    """يشيل كلام الطلب ويسيب كلمات البحث."""
    q = text or ""
    for w in GH_WORDS:
        q = re.sub(re.escape(w), " ", q, flags=re.I)
    for v in ("ابحث لي في", "ابحث لي عن", "ابحث عن", "ابحث لي", "ابحث في", "ابحث",
              "دور لي على", "دور على", "دور لي", "هات لي", "جيب لي", "بحث عن",
              "دور", "هات", "جيب", "لاقي", "search for", "search", "find"):
        q = re.sub(re.escape(v), " ", q, flags=re.I)
    q = re.sub(r"\b(عن|في|على|لي|من فضلك|لو سمحت|يا)\b", " ", q)
    q = re.sub(r"\s+", " ", q).strip(" .،:!?-")
    return q


def ai_search_query(text):
    """الموديل يطلّع كلمات البحث الحقيقية من الجملة الطويلة."""
    sys_p = ("استخرج من رسالة المستخدم كلمات البحث المناسبة لبحث في GitHub. "
             "أرجع كلمات البحث فقط في سطر واحد، بدون أي شرح، وبدون كلمات مثل ابحث أو هات أو مستودع.")
    try:
        label, txt = ask_models(sys_p, (text or "")[:400], max_tries=2, timeout=20)
        q = _clean_model_text(txt or "").strip()
        q = (q.splitlines() or [""])[0][:80]
        return q.strip(" .،:!?\"'")
    except Exception as e:  # noqa
        log("ai query extract failed", repr(e)[:120])
        return ""


AR_NAMES = {"أحمد": "Ahmed", "احمد": "Ahmed", "وائل": "Wael", "عمران": "Omran", "عمر": "Omar",
            "محمد": "Mohamed", "محمود": "Mahmoud", "علي": "Ali", "حسن": "Hassan", "حسين": "Hussein",
            "ابراهيم": "Ibrahim", "إبراهيم": "Ibrahim", "يوسف": "Yousef", "خالد": "Khaled",
            "فاطمة": "Fatima", "مصطفى": "Mostafa", "كريم": "Karim", "نور": "Nour", "سامي": "Sami",
            "هشام": "Hisham", "طارق": "Tarek", "عمرو": "Amr", "سعيد": "Saeed", "سليمان": "Soliman",
            "عثمان": "Othman", "زياد": "Ziad", "ضياء": "Diaa", "عبد": "Abdel", "الرحمن": "Rahman"}
AR_MAP = {"ا": "a", "أ": "a", "إ": "e", "آ": "a", "ب": "b", "ت": "t", "ث": "th", "ج": "g",
          "ح": "h", "خ": "kh", "د": "d", "ذ": "z", "ر": "r", "ز": "z", "س": "s", "ش": "sh",
          "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "a", "غ": "gh", "ف": "f", "ق": "k",
          "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "و": "o", "ي": "i", "ى": "a",
          "ة": "a", "ء": "", "ئ": "a", "ؤ": "o"}


def _latinize(q):
    """يحوّل الاسم العربي لحروف لاتينية عشان بحث GitHub يلاقيه."""
    out = []
    for tok in (q or "").split():
        tok2 = tok.strip("،.,!?\"'")
        if tok2 in AR_NAMES:
            out.append(AR_NAMES[tok2])
            continue
        if re.search(r"[\u0600-\u06FF]", tok2):
            tr = "".join(AR_MAP.get(ch, "") for ch in tok2)
            if len(tr) >= 3:
                out.append(tr)
        else:
            out.append(tok2)
    return " ".join(out).strip()


def _latinize_names(q):
    """أسماء لاتينية بس: كلمات إنجليزية أو أسماء عربية معروفة، وباقي الكلام يتشال."""
    out = []
    for tok in (q or "").split():
        tok2 = tok.strip("،.,!?\"'")
        if not tok2:
            continue
        if re.fullmatch(r"[A-Za-z0-9_.-]{2,}", tok2):
            out.append(tok2)
        elif tok2 in AR_NAMES:
            out.append(AR_NAMES[tok2])
    return " ".join(out).strip()


def _gh_user_candidates(q):
    """احتمالات اسم الحساب: زي ما هو، أول+آخر اسم، ملزوق، وتهجئات بديلة."""
    cands = [q]
    parts = (q or "").split()
    if len(parts) >= 2:
        cands.append(parts[0] + " " + parts[-1])
        cands.append("".join(parts).lower())
        cands.append(parts[0] + parts[-1])
    alts = {"imran": "omran", "omran": "imran", "emran": "omran", "aumran": "omran",
            "wael": "wail", "wail": "wael", "ahmad": "ahmed", "ahmed": "ahmad"}
    low = (q or "").lower()
    for a, b in alts.items():
        if a in low:
            cands.append(re.sub(a, b, q, flags=re.I))
    out = []
    for c in cands:
        c = (c or "").strip()
        if c and c.lower() not in [x.lower() for x in out]:
            out.append(c)
    return out


def _gh_list(title, items):
    lines = [title, ""]
    for name, url, desc in items:
        d = (desc or "").strip()
        lines.append("• %s\n%s%s" % (name, url, ("\n" + d[:110]) if d else ""))
    lines.append("")
    lines.append("قولي اسم أي واحد فيهم لو عايز تفاصيل أكتر.")
    return "\n".join(lines)[:3500]


def github_search_reply(text):
    """بحث GitHub: مستودعات الأول، وبعدها مستخدمين ومستودعاتهم، ومش بيرجع فاضي أبداً."""
    queries = []
    hq = _gh_clean_query(text)
    aq = ai_search_query(text)
    bases = [_latinize_names(hq), aq, _latinize_names(aq), hq]
    for c in bases:
        c = (c or "").strip()
        if c and c.lower() not in [x.lower() for x in queries]:
            queries.append(c)
    if not queries:
        queries = ["android app"]
    variants = []
    for q in queries:
        for c in _gh_user_candidates(q):
            if c.lower() not in [x.lower() for x in variants]:
                variants.append(c)
    log("gh queries", " | ".join(variants)[:160])
    for i, q in enumerate(variants):
        if i >= 4:
            break
        found = gh_search(q, limit=5)
        if found:
            return _gh_list("نتايج البحث على GitHub عن: %s" % q, found)
    # مفيش مستودعات: نشوف لو ده اسم شخص/حساب
    user_queries = []
    for q in queries:
        for c in _gh_user_candidates(q):
            if c.lower() not in [x.lower() for x in user_queries]:
                user_queries.append(c)
    calls = 0
    for q in user_queries:
        if calls >= 6:
            break
        calls += 1
        users = gh_users(q, limit=8)
        toks = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", q)]
        if toks and len(toks) > 1:
            strict = [(lg, u) for lg, u in users
                      if all(t in lg.lower().replace("-", "").replace("_", "") for t in toks)]
            loose = [(lg, u) for lg, u in users
                     if sum(1 for t in toks if t in lg.lower().replace("-", "").replace("_", "")) >= 2]
            users = strict or loose
        for login, uurl in users:
            repos = gh_user_repos(login, 5)
            if repos:
                lines = ["لقيت الحساب %s على GitHub: %s" % (login, uurl), "", "أحدث مستودعاته:"]
                for name, url, desc in repos:
                    d = (desc or "").strip()
                    lines.append("• %s\n%s%s" % (name, url, ("\n" + d[:110]) if d else ""))
                return "\n".join(lines)[:3500]
        if users:
            lines = ["لقيت حسابات على GitHub:"]
            for login, uurl in users:
                lines.append("• %s\n%s" % (login, uurl))
            return "\n".join(lines)[:2000]
    q = queries[0]
    return ("مش لاقي مستودع بالاسم ده بالظبط على GitHub.\n"
            "دي نتايج البحث عن المستخدمين بالاسم: https://github.com/search?q=%s&type=users\n"
            "وندور على المستودعات: https://github.com/search?q=%s&type=repositories"
            % (urllib.parse.quote(q), urllib.parse.quote(q)))


UA_WEB = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                            "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")}

NET_WORDS = ("على النت", "في النت", "على الانترنت", "على الإنترنت", "في الانترنت", "في الإنترنت",
             "الويب", "الانترنت", "الإنترنت", "جوجل", "google", "web search", "search the web")
SEARCH_VERBS = ("ابحث", "دور", "هات", "جيب", "لاقي", "اعمل بحث", "عايز بحث",
                "search", "find", "look up")


def looks_like_web_search(text):
    """بحث ويب حقيقي: فعل بحث صريح + إشارة للنت."""
    t = (text or "").lower()
    if looks_like_github_search(text):
        return False
    if not any(x in t for x in NET_WORDS):
        return False
    return any(v in t for v in SEARCH_VERBS)


def _get_text(url, timeout=25):
    req = urllib.request.Request(url, headers=UA_WEB)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _ddg_unwrap(href):
    if href.startswith("//"):
        href = "https:" + href
    m = re.search(r"[?&]uddg=([^&]+)", href)
    if m:
        return urllib.parse.unquote(m.group(1))
    return href


def web_search(query, limit=5):
    """بحث ويب مجاني من غير أي مفتاح: DuckDuckGo HTML، وبعده ويكيبيديا كخطة بديلة."""
    q = urllib.parse.quote(query)
    out = []
    try:
        h = _get_text("https://html.duckduckgo.com/html/?q=" + q)
        blocks = re.findall(r'(?is)<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|\Z)', h)
        for href, title, rest in blocks:
            t = re.sub(r"(?s)<.*?>", "", title).strip()
            sn = re.search(r'(?is)class="result__snippet"[^>]*>(.*?)</a>', rest)
            snip = re.sub(r"(?s)<.*?>", " ", sn.group(1)).strip() if sn else ""
            if t:
                out.append((t, _ddg_unwrap(href), snip))
            if len(out) >= limit:
                break
    except Exception as e:
        log("web search ddg failed", repr(e)[:140])
    if not out:
        try:
            j = json.loads(_get_text("https://ar.wikipedia.org/w/api.php?action=opensearch&limit=%d&format=json&search=%s"
                                     % (limit, q)))
            for t, u in zip(j[1], j[3]):
                out.append((t, u, "من ويكيبيديا"))
        except Exception as e:
            log("web search wiki failed", repr(e)[:140])
    log("web search", query[:40], "->", len(out))
    return out


def web_search_reply(text):
    """نتايج بحث الويب في شكل قائمة بلينكات، ومش بيرجع فاضي أبداً."""
    q = text or ""
    for v in ("على الانترنت", "على الإنترنت", "في الانترنت", "في الإنترنت", "على النت",
              "في النت", "على الويب", "على جوجل", "الانترنت", "الإنترنت", "جوجل",
              "ابحث لي على", "ابحث لي في", "ابحث لي", "ابحث على", "ابحث في", "اعمل بحث عن",
              "اعمل بحث", "عايز بحث عن", "دور لي على", "دور على", "دور لي", "هات لي", "جيب لي",
              "لاقي لي", "ابحث", "دور", "هات", "جيب", "لاقي", "search for", "search", "find",
              "look up", "النت"):
        q = re.sub(re.escape(v), " ", q, flags=re.I)
    q = re.sub(r"\b(عن|في|على|لي|من فضلك|لو سمحت|يا|هو|هي)\b", " ", q)
    q = re.sub(r"\s+", " ", q).strip(" .،:!?-")
    if len(q) < 2:
        q = (text or "").strip()[:80]
    res = web_search(q, 5)
    if not res:
        return ("مش قادر أجيب نتايج من النت دلوقتي. تقدر تدور بنفسك على: "
                "https://duckduckgo.com/?q=%s" % urllib.parse.quote(q))
    lines = ["نتايج البحث على النت عن: %s" % q, ""]
    for t, u, snip in res:
        lines.append("• %s\n%s%s" % (t, u, ("\n" + snip[:120]) if snip else ""))
    lines.append("")
    lines.append("قولي لو عايز تفاصيل أكتر عن أي نتيجة.")
    return "\n".join(lines)[:3500]


def looks_like_app(text):
    """تطبيق بس لما المستخدم يطلب تطبيق صريح. أي حاجة تانية تروح للوكيل العام."""
    t = (text or "").lower()
    if not any(n in t for n in APP_NOUNS):
        return False
    # لو قال "تطبيق" بس من غير فعل، برضه طلب تطبيق
    return True


GEMINI_TEXT_MODELS = [("Gemini 3.5 Flash", "gemini-3.5-flash"),
                      ("Gemini Flash-Lite", "gemini-flash-lite-latest")]
MODEL_ROTATION = {"i": 0}
CURRENT_ROLE = {"key": ""}


def model_pool():
    """كل الموديلات المجانية المتاحة: Gemini بمفتاح + اللي من غير مفتاح + Pollinations."""
    pool = []
    if ARENA_API_KEY:
        pool.append({"label": "Arena", "kind": "arena", "target": ARENA_MODEL})
    if GEMINI_API_KEY:
        for label, model in GEMINI_TEXT_MODELS:
            pool.append({"label": label, "kind": "gemini", "target": model})
    for label, base in NOKEY_TEXT_MODELS:
        pool.append({"label": label, "kind": "nokey", "target": base})
    pool.append({"label": "Pollinations", "kind": "pollinations", "target": POLL_URL})
    return pool


def rotated_pool():
    """نفس القائمة بس مبدوءة من مكان مختلف كل مرة، عشان البوت ميتعلقش بموديل واحد."""
    pool = model_pool()
    if not pool:
        return []
    start = MODEL_ROTATION["i"] % len(pool)
    MODEL_ROTATION["i"] = (start + 1) % len(pool)
    return pool[start:] + pool[:start]


def _gemini_text(model, system, user, timeout=60, json_mode=False):
    url = ("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
           % (model, GEMINI_API_KEY))
    cfg = {"temperature": 0.7, "maxOutputTokens": 1600}
    if json_mode:
        cfg["responseMimeType"] = "application/json"
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": cfg}
    out = _post_json(url, body, timeout=timeout)
    cands = out.get("candidates") or []
    parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
    txt = "".join((p.get("text") or "") for p in parts)
    return _clean_model_text(txt) or None


def _openai_compat(base, key, model, system, user, timeout=60, json_mode=False):
    """أي بوابة متوافقة مع OpenAI (زي Arena): base URL + مفتاح + موديل."""
    url = base.rstrip("/") + "/chat/completions"
    body = {"model": model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}]}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.loads(r.read().decode("utf-8", "replace"))
    txt = ((out.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return _clean_model_text(txt) or None


def call_model(entry, system, user, timeout=45, json_mode=False):
    """ينادي موديل واحد ويرجع النص، أو None لو فشل."""
    kind = entry["kind"]
    if kind == "gemini":
        return _gemini_text(entry["target"], system, user, timeout=timeout, json_mode=json_mode)
    if kind == "arena":
        return _openai_compat(ARENA_BASE, ARENA_API_KEY, entry["target"], system, user,
                              timeout=timeout, json_mode=json_mode)
    if kind == "nokey":
        prompt = system + "\n\n" + user
        out = _get_json(entry["target"] + urllib.parse.quote(prompt, safe=""), timeout=timeout)
        return _clean_model_text(out.get("response") or out.get("text") or "") or None
    if kind == "pollinations":
        out = _post_json(POLL_URL, {"model": "openai",
                                    "messages": [{"role": "system", "content": system},
                                                 {"role": "user", "content": user}]},
                         timeout=timeout)
        return _clean_model_text(
            (out.get("choices") or [{}])[0].get("message", {}).get("content") or "") or None
    return None


def ask_models(system, user, max_tries=6, timeout=45):
    """يجرّب الموديلات بالترتيب (بيلف كل مرة) لحد ما واحد يرد. بيرجع (اسم الموديل, النص)."""
    tried = 0
    for entry in rotated_pool():
        if tried >= max_tries:
            break
        tried += 1
        try:
            txt = call_model(entry, system, user, timeout=timeout)
        except Exception as e:  # noqa
            log("model failed", entry["label"], repr(e)[:140])
            txt = None
        if txt:
            log("model ok", entry["label"], "chars:", len(txt))
            return entry["label"], txt
        log("model empty", entry["label"])
    return None, None


BAD_NAME = re.compile(r"(?i)\b(gpt|chatgpt|openai|claude|llama|deepseek|qwen|gemini)\b")


def fix_identity(text):
    """يشيل أي جملة فيها اسم موديل أجنبي (البوت هو Smart Mind AI)."""
    if not text:
        return None
    if not BAD_NAME.search(text):
        return text
    parts = re.split(r"(?<=[.!؟\n])\s+", text)
    kept = [p for p in parts if not BAD_NAME.search(p)]
    out = " ".join(kept).strip()
    return out or None


IDENTITY_Q = ("مين انت", "مين إنت", "من انت", "من إنت", "عرفني", "عرّفني", "اسمك", "انت مين",
              "إنت مين", "who are you", "what are you")


def is_identity_question(text):
    t = (text or "").lower()
    return any(w in t for w in IDENTITY_Q)


VOICE_WORDS = ("صوت", "صوتية", "صوتيه", "صوتى", "بصوتك", "فويس", "voice", "audio", "اسمعني",
               "اسمعنى", "سمعني", "قولها لي بصوت", "رسالة صوتيه")


def wants_voice(text):
    """المستخدم طالب رد صوتي ولو كتب الطلب بالكتابة."""
    t = (text or "").lower()
    return any(w in t for w in VOICE_WORDS)


MODE_AGENTS = {
    "web": ("صانع صفحات", "أنت تبني صفحة هبوط HTML/CSS كاملة في ملف واحد، حديثة ومتجاوبة، وتشرح إزاي يشغلها."),
    "game": ("صانع ألعاب", "أنت تبني لعبة متصفح صغيرة في ملف HTML واحد بجافاسكريبت، وتشرح التحكم."),
    "scene": ("مشاهد 3D", "أنت تبني مشهد ثلاثي الأبعاد بـ three.js في ملف HTML واحد، وتشرح إزاي يشغله."),
}

AGENT_ROLES = {
    "builder": ("المهندس", "أنت مهندس تطبيقات أندرويد. ترد بخطوات تنفيذية دقيقة وكود جاهز."),
    "researcher": ("الباحث", "أنت باحث. تلخص بمصادر ولينكات، وتفرّق بين المؤكد والمشكوك فيه."),
    "reviewer": ("المراجع", "أنت مراجع صارم. تنتقد وتصحح وتذكر المخاطر قبل أي تنفيذ."),
    "teacher": ("المعلم", "أنت مدرس. تشرح ببساطة وبأمثلة قصيرة، خطوة خطوة."),
    "coder": ("المبرمج", "أنت مبرمج. تكتب كود كامل وشغال وتشرح إيه اللي عملته."),
}


def agents_menu():
    lines = ["الوكلاء اللي عندي:"]
    for key, (label, desc) in AGENT_ROLES.items():
        lines.append("• %s — %s\n  /agent %s" % (label, desc[:70], key))
    for key, (label, desc) in MODE_AGENTS.items():
        lines.append("• %s — %s\n  /agent %s" % (label, desc[:70], key))
    lines.append("• وضع المعركة — موديلين يردوا على نفس السؤال وأنا أوريك الاتنين\n  /agent battle")
    lines.append("")
    lines.append("اختار واحد، أو /agent auto عشان أنا أختار المناسب لكل رسالة.")
    return "\n".join(lines)


def pick_agent(text):
    t = (text or "").lower()
    if "battle" in t or "معركة" in text:
        return "battle"
    for table in (AGENT_ROLES, MODE_AGENTS):
        for key, (label, _) in table.items():
            if key in t or label in text:
                return key
    return ""


def battle_reply(question):
    """وضع المعركة: موديلين مختلفين يردوا على نفس السؤال، وكل رد باسمه."""
    pool = rotated_pool()
    picked, seen = [], set()
    for e in pool:
        if e["label"] in seen:
            continue
        seen.add(e["label"])
        picked.append(e)
        if len(picked) == 2:
            break
    if not picked:
        return None
    out = []
    for e in picked:
        try:
            txt = call_model(e, IDENTITY + "\n" + CHAT_STYLE, question[:1200], timeout=45)
        except Exception:
            txt = None
        if txt:
            out.append("🤖 %s:\n%s" % (e["label"], txt[:1200]))
    if not out:
        return None
    return ("⚔️ وضع المعركة — نفس السؤال، موديلين:\n\n" + "\n\n————\n\n".join(out))[:3500]


def ai_chat(question, want_voice=False):
    """رد عام من الموديلات المجانية (مش تطبيق). بيرجع نص أو None."""
    if not AI_ENABLED:
        return None
    system = IDENTITY + "\n" + CHAT_STYLE
    role = (CURRENT_ROLE.get("key") or "")
    if role and role in AGENT_ROLES:
        system += "\n" + AGENT_ROLES[role][1]
    elif role and role in MODE_AGENTS:
        system += "\n" + MODE_AGENTS[role][1]
    if want_voice:
        system += ("\nالمستخدم طالب رد صوتي: خلي الرد أقل من 600 حرف، منطوق وطبيعي، "
                   "من غير إيموجي ولا رموز ولا عناوين ولا نقط، وجمل كاملة.")
    user = "رسالة المستخدم:\n" + question[:1200]
    label, txt = ask_models(system, user, max_tries=6)
    if not txt:
        return None
    fixed = fix_identity(txt)
    if fixed:
        return fixed
    if is_identity_question(question):
        return SELF_INTRO
    swapped = BAD_NAME.sub("Smart Mind AI", txt).strip()
    return swapped or None


CRITIC_SYSTEM = (
    "أنت مراجع خبير لتطبيقات أندرويد. هتاخد طلب المستخدم ومسودة مواصفات تطبيق، "
    "وتحسّنها: تخلي المحتوى أدق وأغنى، تصلح أي معلومة ضعيفة، تزوّد فايدة حقيقية للمستخدم، "
    "وتخلي الأقسام مترابطة ومنظمة. أرجع JSON فقط بنفس الشكل بالظبط، بدون أي شرح:\n"
    '{"app_name": "...", "sections": [{"title": "...", "body": "..."}]}'
)


def _spec_score(spec):
    if not spec:
        return -1
    secs = spec.get("sections") or []
    if spec.get("type") == "counter":
        return 50 + min(len(spec.get("app_name") or ""), 40)
    total = sum(len(s.get("body") or "") for s in secs)
    return len(secs) * 40 + min(total, 4000) // 10


def ai_spec(request_text):
    """أكتر من موديل بيشتغلوا مع بعض: 3 مسودات، أحسن واحدة، وبعدها مراجعة وتحسين."""
    if not AI_ENABLED:
        return None
    req = request_text[:1500]
    pool = rotated_pool()
    drafts = []
    valid = []
    workers = min(6, max(1, len(pool)))
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(call_model, e, AI_SYSTEM, req, 40, True): e for e in pool[:workers]}
            for fut in concurrent.futures.as_completed(futs, timeout=55):
                entry = futs[fut]
                try:
                    content = fut.result()
                except Exception as e:  # noqa
                    log("draft failed", entry["label"], repr(e)[:120])
                    continue
                spec = clean_spec(_extract_json(_clean_model_text(content)))
                if spec:
                    valid.append((entry["label"], spec))
                    log("draft ok via", entry["label"], "sections:", len(spec["sections"]))
                else:
                    log("draft invalid via", entry["label"])
                if len(valid) >= 3:
                    break
    except Exception as e:  # noqa
        log("draft round failed", repr(e)[:160])
    if not valid:
        return None
    valid.sort(key=lambda kv: _spec_score(kv[1]), reverse=True)
    winner_label, best = valid[0]
    log("best draft via", winner_label, "of", len(valid), "drafts")

    # مراجعة وتحسين على موديل تاني
    reviewers = [e for e in rotated_pool() if e["label"] != winner_label][:3]
    for entry in reviewers:
        try:
            content = call_model(entry, CRITIC_SYSTEM,
                                 "طلب المستخدم:\n" + req + "\n\nالمسودة:\n" +
                                 json.dumps(best, ensure_ascii=False), timeout=45, json_mode=True)
            improved = clean_spec(_extract_json(_clean_model_text(content)))
        except Exception as e:  # noqa
            log("review failed", entry["label"], repr(e)[:120])
            continue
        if improved and _spec_score(improved) >= _spec_score(best):
            log("review improved via", entry["label"], "sections:", len(improved["sections"]))
            return improved
        log("review skipped via", entry["label"])
    return best

# =====================================================================
# 5) الحالة
# =====================================================================

ENC_MAGIC = b"AFENC1"      # علامة إن الملف مشفر
# مفتاح تشفير الحالة: من السر STATE_KEY لو موجود، وإلا مشتق من توكن البوت نفسه
# (التوكن سر موجود بالفعل في البيئة، ومش بيتطبع ولا بيتخزن في المستودع)
STATE_KEY = os.environ.get("STATE_KEY", "")
if not STATE_KEY and BOT_TOKEN and len(BOT_TOKEN) > 20:
    STATE_KEY = hashlib.sha256(("appfactory-state:" + BOT_TOKEN).encode("utf-8")).hexdigest()


def _openssl(args, raw):
    env = dict(os.environ)
    env["AF_STATE_KEY"] = STATE_KEY
    return subprocess.run(["openssl"] + args + ["-pass", "env:AF_STATE_KEY"],
                          input=raw, capture_output=True, env=env, timeout=90)


def _encrypt(raw):
    if not STATE_KEY:
        return raw
    r = _openssl(["enc", "-aes-256-cbc", "-pbkdf2", "-salt"], raw)
    if r.returncode != 0 or not r.stdout:
        log("state encrypt failed", (r.stderr or b"")[:160])
        return raw
    return ENC_MAGIC + r.stdout


def _decrypt(raw):
    if not raw.startswith(ENC_MAGIC):
        return raw
    if not STATE_KEY:
        log("state is encrypted but STATE_KEY is missing")
        return b"{}"
    r = _openssl(["enc", "-d", "-aes-256-cbc", "-pbkdf2"], raw[len(ENC_MAGIC):])
    if r.returncode != 0:
        log("state decrypt failed", (r.stderr or b"")[:160])
        return b"{}"
    return r.stdout


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "rb") as f:
                raw = _decrypt(f.read())
            return json.loads(raw.decode("utf-8"))
        except Exception:
            log("state corrupted, starting fresh")
    return {"offset": 0, "users": {}, "builds": {}, "counter": 0}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    raw = _encrypt(json.dumps(state, ensure_ascii=False, indent=1).encode("utf-8"))
    with open(tmp, "wb") as f:
        f.write(raw)
    os.replace(tmp, STATE_FILE)


def git_push_state():
    """Commit and push the state file so a restart resumes without duplicate replies."""
    if os.environ.get("STATE_PUSH", "0") != "1":
        return
    def run(*a):
        return subprocess.run(a, capture_output=True, text=True, timeout=120)
    ident = ["-c", "user.name=app-factory-bot",
             "-c", "user.email=app-factory-bot@users.noreply.github.com"]
    try:
        run("git", "add", STATE_FILE)
        c = run("git", *ident, "commit", "-m", "state update [skip ci]")
        if c.returncode != 0:
            log("state commit skipped:", (c.stdout or c.stderr or "").strip()[-160:])
            return
        if run("git", "push").returncode != 0:
            run("git", "pull", "--rebase", "--no-edit")
            push = run("git", "push")
            if push.returncode != 0:
                log("state push failed:", (push.stderr or "")[-200:])
    except Exception:
        log("state push failed", traceback.format_exc())


def today():
    return time.strftime("%Y-%m-%d")


def user(state, chat_id):
    u = state["users"].setdefault(str(chat_id), {})
    u.setdefault("stage", "idle")
    u.setdefault("draft", {})
    u.setdefault("quota", {"day": today(), "count": 0})
    u.setdefault("apps", [])
    if u["quota"].get("day") != today():
        u["quota"] = {"day": today(), "count": 0}
    return u


# =====================================================================
# 6) نصوص البوت
# =====================================================================

HELP = (
    "أنا " + BOT_TITLE + ".\n"
    "ابعت وصف التطبيق مرة واحدة بكلامك العادي (مثال: عايز تطبيق عن أذكار الصباح والمساء)،"
    " وأنا أختار الاسم وأكتب المحتوى وأبنيلك ملف APK جاهز للتركيب.\n"
    "لو عايز اسم تاني، اضغط غيّر الاسم قبل البناء أو اكتب: غيّر الاسم.\n"
    "أو ابعت رابط موقع وأعملك تطبيق ليه.\n"
    "وتقدر تبعت طلبك رسالة صوتية وأنا أسمعها وأبنيها.\n\n"
    "الأوامر:\n"
    "/new تطبيق جديد\n"
    "/myapps تطبيقاتي\n"
    "/cancel إلغاء\n"
    "/help مساعدة\n\n"
    "الحد اليومي: مفتوح (من غير حد)."
)

WELCOME = (
    "أهلا بيك في " + BOT_TITLE + " 👋\n"
    "ابعت طلبك بكلامك أو رسالة صوتية، وأنا أبنيلك تطبيق APK جاهز."
)


def start_new(chat_id, u):
    u["stage"] = "idle"
    u["draft"] = {}
    send(chat_id,
         "ابعت وصف التطبيق اللي عايزه في رسالة واحدة (كلام عادي أو رسالة صوتية)،"
         " وأنا هختار الاسم وأكتب المحتوى وأبني لك الـAPK.\n\n"
         "مثال: عايز تطبيق أذكار الصباح والمساء فيه الأذكار والأدعية.")


def ask_content(chat_id, u):
    u["stage"] = "ask_content"
    send(chat_id,
         "تمام. ابعت محتوى التطبيق، كل قسم في سطر بالشكل ده:\n\n"
         "العنوان | النص\n\n"
         "مثال:\n"
         "أذكار الصباح | أصبحنا وأصبح الملك لله...\n"
         "أذكار المساء | أمسينا وأمسى الملك لله...\n\n"
         "لحد %d قسم.\n\n"
         "أو لو عايز تطبيق لموقعك، ابعت رابط الموقع لوحده (يبدأ بـ https://)." % MAX_SECTIONS)


def parse_sections(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            title, body = line.split("|", 1)
        else:
            parts = line.split()
            title = " ".join(parts[:4])
            body = line
        title = title.strip()[:60] or "قسم"
        body = body.strip()[:MAX_SECTION_CHARS]
        if body:
            out.append({"title": title, "body": body})
    return out[:MAX_SECTIONS]


def confirm_screen(chat_id, u):
    d = u["draft"]
    secs = d.get("sections") or []
    lines = ["الاسم: %s" % d.get("app_name", "")]
    if d.get("type") == "web":
        lines.append("النوع: تطبيق لموقع")
        lines.append("الرابط: %s" % d.get("url", ""))
    elif d.get("type") == "counter":
        lines.append("النوع: تطبيق أزرار وعدّاد")
        lines.append("فيه زرار كبير بيزوّد العدد، وزرار تصفير، وزرار لتغيير الهدف (33 / 99 / 1000).")
    else:
        lines.append("النوع: تطبيق محتوى")
        lines.append("عدد الأقسام: %d" % len(secs))
        for s in secs[:5]:
            lines.append("• %s" % s["title"])
        if len(secs) > 5:
            lines.append("• ...")
    lines.append("")
    lines.append("حقوق التطبيق: %s" % (d.get("credit") or "بدون اسم"))
    if d.get("ai"):
        lines.append("المحتوى ده مولّد بالذكاء الاصطناعي، راجعه قبل النشر.")
    lines.append("أبني التطبيق؟")
    rows = [[{"text": "ابنِ التطبيق ✅", "callback_data": "build"},
             {"text": "غيّر الاسم", "callback_data": "rename"}],
            [{"text": "الغاء", "callback_data": "cancel"}]]
    if d.get("ai"):
        rows.append([{"text": "اكتب المحتوى بنفسي", "callback_data": "manual"}])
    send(chat_id, "\n".join(lines), kb(rows))


def quota_left(u):
    """مفيش حد يومي: كل مستخدم يبني براحته."""
    if not DAILY_LIMIT:
        return 10 ** 9
    return max(0, DAILY_LIMIT - u["quota"]["count"])


# =====================================================================
# 7) البناء والإرسال
# =====================================================================

def do_build(state, chat_id, u):
    d = u["draft"]
    spec = {
        "app_name": d.get("app_name", "تطبيقي"),
        "color": d.get("color", DEFAULT_COLOR),
        "language": "ar",
        "version": "1.0",
        "type": d.get("type", "content"),
        "url": d.get("url", ""),
        "about": "تم بناء التطبيق بواسطة %s." % BOT_TITLE,
        "sections": d.get("sections", []),
    }
    state["counter"] = state.get("counter", 0) + 1
    build_id = "b%04d" % state["counter"]
    work = os.path.join(WORK_ROOT, build_id)
    os.makedirs(work, exist_ok=True)

    send(chat_id, "جاري بناء التطبيق ⏳ عادة بياخد من دقيقة لتلاتة.")
    t0 = time.time()
    try:
        apk, pkg = build_apk(spec, work, chat_id=chat_id, keystore=KEYSTORE_PATH)
    except Exception as e:
        log("build failed", traceback.format_exc())
        send(chat_id, "حصل خطأ أثناء البناء:\n%s" % str(e)[:300])
        u["stage"] = "idle"
        u["draft"] = {}
        return

    size_mb = os.path.getsize(apk) / (1024.0 * 1024.0)
    if size_mb > MAX_APK_MB:
        send(chat_id, "التطبيق كبر عن حد تليجرام (%d ميجا)." % MAX_APK_MB)
        u["stage"] = "idle"
        u["draft"] = {}
        return

    fname = "%s-%s.apk" % (re.sub(r"[^A-Za-z0-9_-]+", "-", pkg.split(".")[-1]) or "app", build_id)
    named = os.path.join(work, fname)
    shutil.copyfile(apk, named)
    apk = named
    caption = (
        "تطبيقك جاهز ✅\n"
        "الاسم: %s\n"
        "الحزمة: %s\n"
        "الحجم: %.2f ميجا\n\n"
        "نزّل الملف وثبته. لو ظهر تحذير من بلاي بروتكت، اختار \"تثبيت على أي حال\"."
        % (spec["app_name"], pkg, size_mb)
    )
    res = send_doc(chat_id, apk, caption)
    ok = bool(res.get("ok"))
    log("build %s %s pkg=%s size=%.2fMB sent=%s dt=%.1fs"
        % (build_id, "OK" if ok else "SEND-FAIL", pkg, size_mb, ok, time.time() - t0))

    if ok:
        u["quota"]["count"] += 1
        u["apps"].append({"id": build_id, "name": spec["app_name"], "pkg": pkg,
                          "at": int(time.time()), "size": round(size_mb, 2)})
        state.setdefault("builds", {})[build_id] = {"chat": chat_id, "pkg": pkg,
                                                    "name": spec["app_name"], "ok": True}
    else:
        send(chat_id, "بنيت التطبيق بس الإرسال فشل. جرب تاني بعد شوية.")
    u["stage"] = "idle"
    u["draft"] = {}
    shutil.rmtree(work, ignore_errors=True)


# =====================================================================
# 8) معالجة التحديثات
# =====================================================================

def handle_update(state, update):
    if "callback_query" in update:
        cb = update["callback_query"]
        chat_id = cb["message"]["chat"]["id"]
        REPLY_TO["id"] = cb["message"].get("message_id") or 0
        u = user(state, chat_id)
        answer_cb(cb["id"])
        data = cb.get("data", "")
        if data.startswith("v:"):
            choice = data[2:]
            if choice == "random":
                choice = random.choice([n for n, _ in GEMINI_VOICES])
            u["voice"] = choice
            save_state(state)
            send(chat_id, "تمام، صوتي بقا %s. اسمعني:" % choice)
            ogg = tts_ogg(VOICE_SAMPLE, voice=choice)
            if ogg:
                send_voice(chat_id, ogg)
            return
        if data == "new":
            start_new(chat_id, u)
        elif data == "build":
            if u["stage"] != "confirm":
                send(chat_id, "مفيش طلب جاهز. ابعت /new.")
            elif quota_left(u) <= 0:
                send(chat_id, "مش قادر أبني دلوقتي. جرب تاني بعد شوية.")
                u["stage"] = "idle"
            else:
                u["stage"] = "building"
                do_build(state, chat_id, u)
        elif data == "rename":
            if u["stage"] != "confirm":
                send(chat_id, "مفيش طلب جاهز. ابعت وصف التطبيق.")
            else:
                u["stage"] = "rename"
                send(chat_id, "اكتب الاسم الجديد للتطبيق.")
        elif data == "manual":
            u["stage"] = "ask_content"
            ask_content(chat_id, u)
        elif data == "cancel":
            u["stage"] = "idle"
            u["draft"] = {}
            send(chat_id, "تم الإلغاء. ابعت /new لو حبيت تبدأ من جديد.")
        return

    msg = update.get("message") or update.get("edited_message")
    if not msg:
        return
    chat = msg.get("chat", {})
    chat_id = chat.get("id")
    REPLY_TO["id"] = msg.get("message_id") or 0
    text = (msg.get("text") or "").strip()
    if not chat_id:
        return
    u = user(state, chat_id)
    CURRENT_ROLE["key"] = u.get("agent") or ""
    name = msg.get("from", {}).get("first_name", "")

    voice = msg.get("voice") or msg.get("audio") or msg.get("video_note")
    if voice:
        dur = int(voice.get("duration") or 0)
        if dur > MAX_VOICE_SECONDS:
            send(chat_id, "الرسالة طويلة (%d ثانية). خليها أقل من %d ثانية."
                 % (dur, MAX_VOICE_SECONDS))
            return
        send(chat_id, "بسمع الرسالة... ⏳")
        data = tg_download(voice.get("file_id"))
        transcript = transcribe_audio(data) if data else None
        if not transcript:
            send(chat_id, "مقدرتش أسمع الرسالة الصوتية. ابعت طلبك كتابة وأنا أكمّل.")
            return
        send(chat_id, "سمعتك: %s" % transcript[:500])
        text = transcript
    reply_voice = bool(voice)

    if text.startswith("/start"):
        u["stage"] = "idle"
        send(chat_id, WELCOME, kb([[{"text": "تطبيق جديد", "callback_data": "new"}]]))
        return
    if text.startswith("/help"):
        send(chat_id, HELP)
        return
    if text.startswith("/agents"):
        send(chat_id, agents_menu())
        return
    if text.startswith("/agent"):
        arg = text.split(maxsplit=1)[1].strip().lower() if len(text.split(maxsplit=1)) > 1 else ""
        if arg in ("auto", "تلقائي", ""):
            u["agent"] = ""
            save_state(state)
            send(chat_id, "تمام، هختار الوكيل المناسب لكل رسالة لوحدها.")
            return
        key = arg if (arg in AGENT_ROLES or arg in MODE_AGENTS or arg == "battle") else pick_agent(arg)
        if not key:
            send(chat_id, agents_menu())
            return
        u["agent"] = key
        save_state(state)
        label = (AGENT_ROLES.get(key) or MODE_AGENTS.get(key) or ("وضع المعركة",))[0]
        send(chat_id, "تمام، الوكيل اللي معاك دلوقتي: %s" % label)
        return
    if text.startswith("/new"):
        start_new(chat_id, u)
        return
    if text.startswith("/cancel"):
        u["stage"] = "idle"
        u["draft"] = {}
        send(chat_id, "تم الإلغاء.")
        return
    if text.startswith("/myapps"):
        apps = u.get("apps") or []
        if not apps:
            send(chat_id, "لسه مفيش تطبيقات. ابعت /new.")
        else:
            send(chat_id, "تطبيقاتك:\n" + "\n".join("• %s (%s)" % (a["name"], a["id"]) for a in apps[-10:]))
        return
    if text.startswith("/status"):
        if chat_id != OWNER_ID:
            send(chat_id, "الأمر ده لصاحب البوت بس.")
            return
        total = len(state.get("builds", {}))
        send(chat_id, "عدد المستخدمين: %d\nعدد التطبيقات المبنية: %d\nالحصة النهاردة: %d/%d"
             % (len(state["users"]), total, u["quota"]["count"]))
        return

    if u.get("stage", "idle") == "idle" and wants_voice_change(text):
        picked = pick_voice_from_text(text)
        if picked:
            u["voice"] = picked
            save_state(state)
            send(chat_id, "تمام، غيرت صوتي لـ %s. اسمع:" % picked)
            ogg = tts_ogg(VOICE_SAMPLE, voice=picked)
            if ogg:
                send_voice(chat_id, ogg)
        else:
            send(chat_id, "اختار الصوت اللي يعجبك (كل صوت له طابع):", kb(voice_menu()))
        return

    stage = u.get("stage", "idle")
    if stage == "confirm" and re.match(r"^(غيّر|غير|تغيير|بدل)\s+الاسم", text):
        u["stage"] = "rename"
        send(chat_id, "اكتب الاسم الجديد للتطبيق.")
        return
    if stage == "credit":
        credit = "" if text.strip() in ("بدون", "لا", "مفيش", "none", "-") else text.strip()[:60]
        u["draft"]["credit"] = credit
        u["stage"] = "confirm"
        confirm_screen(chat_id, u)
        return
    if stage == "rename":
        if len(text) < 2:
            send(chat_id, "الاسم قصير. اكتب اسم أوضح.")
            return
        u["draft"]["app_name"] = text[:60]
        u["stage"] = "confirm"
        send(chat_id, "تمام، الاسم بقى: %s" % u["draft"]["app_name"])
        confirm_screen(chat_id, u)
        return
    if stage == "ask_name":
        if len(text) < 2:
            send(chat_id, "الاسم قصير. اكتب اسم أوضح.")
            return
        u["draft"]["app_name"] = text[:60]
        ask_content(chat_id, u)
        return
    if stage == "ask_content":
        if re.match(r"^https?://\S+$", text):
            u["draft"]["type"] = "web"
            u["draft"]["url"] = text.strip()
            u["draft"]["sections"] = []
            u["stage"] = "confirm"
            confirm_screen(chat_id, u)
            return
        secs = parse_sections(text)
        if not secs:
            send(chat_id, "مفهمتش محتوى. ابعت الأقسام بالشكل: العنوان | النص")
            return
        u["draft"]["sections"] = secs
        u["stage"] = "confirm"
        confirm_screen(chat_id, u)
        return
    if stage == "building":
        send(chat_id, "استنى شوية، التطبيق لسه بيتبني ⏳")
        return

    # idle / unknown: طلب تطبيق، أو سؤال عام (البوت بيعمل حاجات كتير مش بس تطبيقات)
    if len(text) >= 2:
        if looks_like_github_search(text):
            send(chat_id, "بدور على GitHub... 🔎")
            send(chat_id, github_search_reply(text))
            return
        if looks_like_web_search(text):
            send(chat_id, "بدور على النت... 🌐")
            send(chat_id, web_search_reply(text))
            return
        if AI_ENABLED and looks_like_app(text):
            send(chat_id, "بجهز طلبك... ⏳")
            spec = ai_spec(text)
            if spec:
                if re.search(r"لعبة|لعبه|game", text):
                    spec["type"] = "game"
                    spec["sections"] = []
                elif re.search(r"سبح|تسبيح|عداد|عدّاد|counter", text):
                    spec["type"] = "counter"
                    spec["sections"] = []
                elif re.search(r"أصوات|اصوات|موسيقى|sound", text):
                    spec["type"] = "game"
                    spec["sections"] = []
                u["draft"] = {"app_name": spec["app_name"],
                              "sections": spec.get("sections") or [],
                              "type": spec.get("type") or "content", "ai": True}
                u["stage"] = "credit"
                send(chat_id, "اسم مين يتحط في التطبيق؟ اكتب الاسم زي ما تحب يظهر، أو اكتب: بدون")
                return
            send(chat_id, "مقدرتش أجهزه أوتوماتيك. نمشي خطوة خطوة.")
        elif AI_ENABLED and looks_like_web_task(text):
            send(chat_id, "بشتغل على المتصفح... ⏳")
            res = web_agent(chat_id, text)
            if res:
                if reply_voice:
                    ogg = tts_ogg(res, voice=u.get("voice"))
                    if ogg and send_voice(chat_id, ogg, res[:900]).get("ok"):
                        return
                send(chat_id, res[:3500])
                return
            send(chat_id, "المتصفح مش متاح دلوقتي. جرب تاني بعد شوية.")
            return
        elif AI_ENABLED and (u.get("agent") == "battle"):
            send(chat_id, "وضع المعركة... ⚔️")
            res = battle_reply(text)
            send(chat_id, res or "مقدرتش أجيب ردين دلوقتي، جرب تاني.")
            return
        elif AI_ENABLED:
            want_voice = reply_voice or wants_voice(text)
            ans = ai_chat(text, want_voice=want_voice)
            if ans:
                if want_voice:
                    ogg = tts_ogg(ans, voice=u.get("voice"))
                    if ogg:
                        r = send_voice(chat_id, ogg, ans[:900])
                        if r.get("ok"):
                            log("voice reply sent chars:", len(ans))
                            return
                        log("sendVoice failed", str(r)[:200])
                    else:
                        log("voice reply skipped: tts returned nothing")
                send(chat_id, ans[:3500])
                return
            send(chat_id, "مقدرتش أرد دلوقتي، جرب تاني بعد شوية.")
            return
        u["draft"] = {"app_name": text[:60]}
        u["stage"] = "ask_content"
        send(chat_id, "تمام، اسم التطبيق: %s" % u["draft"]["app_name"])
        ask_content(chat_id, u)
        return
    send(chat_id, "ابعت /new عشان تبدأ تطبيق جديد، أو /help للمساعدة.")


# =====================================================================
# 9) الحلقة الرئيسية
# =====================================================================

def poll_once(state, timeout):
    if not state.get("initialized"):
        state["initialized"] = True
        save_state(state)
        log("first run: processing any pending messages")
    res = api("getUpdates", {"offset": state.get("offset", 0), "timeout": timeout,
                             "allowed_updates": ["message", "callback_query"]},
              timeout=timeout + 20)
    if not res.get("ok"):
        log("getUpdates failed:", str(res.get("description"))[:200])
        return 0
    ups = res.get("result") or []
    for up in ups:
        state["offset"] = up["update_id"] + 1
        try:
            handle_update(state, up)
        except Exception:
            log("handler error", traceback.format_exc())
            try:
                chat = ((up.get("message") or {}).get("chat") or {}).get("id")
                if chat:
                    send(chat, "حصلت مشكلة مؤقتة عندي في الرسالة دي. جرّب تبعت تاني بعد لحظة.")
            except Exception:
                log("error reply failed", traceback.format_exc()[:300])
        save_state(state)
    return len(ups)


def main():
    args = sys.argv[1:]
    if args and args[0] == "--build":
        spec_path = args[1]
        outdir = args[2] if len(args) > 2 else "/tmp/appfactory_build"
        with open(spec_path, encoding="utf-8") as f:
            spec = json.load(f)
        apk, pkg = build_apk(spec, outdir, keystore=KEYSTORE_PATH)
        print("OK", apk, pkg, os.path.getsize(apk))
        return

    if not BOT_TOKEN or BOT_TOKEN == "ضع-توكن-البوت-هنا":
        print("BOT_TOKEN مش متظبط، مفيش حاجة تتعمل في الدورة دي.")
        return

    state = load_state()
    if "--once" in args:
        n = poll_once(state, 0)
        save_state(state)
        log("once done, updates:", n)
        return

    if "--serve" in args:
        minutes = float(os.environ.get("SERVE_MINUTES", "330"))
        deadline = time.time() + minutes * 60
        stop = {"flag": False}

        def _sig(signum, frame):
            stop["flag"] = True

        signal.signal(signal.SIGTERM, _sig)
        signal.signal(signal.SIGINT, _sig)
        log("serve started, max minutes:", minutes)
        last_beat = time.time()
        while not stop["flag"] and time.time() < deadline:
            try:
                n = poll_once(state, POLL_TIMEOUT)
                if n:
                    git_push_state()
            except Exception:
                log("loop error", traceback.format_exc())
                time.sleep(5)
            if time.time() - last_beat > 600:
                last_beat = time.time()
                log("heartbeat, offset", state.get("offset"), "left minutes",
                    int((deadline - time.time()) / 60))
        save_state(state)
        git_push_state()
        log("serve finished")
        return

    log("bot started")
    while True:
        try:
            poll_once(state, POLL_TIMEOUT)
        except KeyboardInterrupt:
            break
        except Exception:
            log("loop error", traceback.format_exc())
            time.sleep(5)


if __name__ == "__main__":
    main()
