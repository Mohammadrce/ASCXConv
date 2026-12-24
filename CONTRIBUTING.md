# توسعهٔ ASCXConv

با Python 3.11 یا جدیدتر یه محیط مجازی بساز و تست‌ها رو از پوشهٔ پروژه اجرا کن.

```sh
python -m pip install -e ".[dev,ui]"
ruff check .
ruff format --check .
python -m pytest
```

تست‌های مبتنی بر ویژگی با Hypothesis توی گروه `dev` اجرا می‌شن. برای اجرای عمیق‌تر و فازیگ محدود و قابل‌تکرار:

```sh
HYPOTHESIS_PROFILE=deep python -m pytest tests/test_properties.py
python scripts/fuzz_harness.py --seed 2026 --cases 200 --target all
python benchmarks/measure.py --suite full --repeats 7 --cold
```

برای تست CMD و PowerShell روی ویندوز، `.[terminal-test]` رو هم نصب کن. تست Startup با پروفایل موقت و پوشهٔ کش جدا اجرا می‌شه. اگه خروجی درست نمایش داده نشد، دستور، سیستم‌عامل، اسم ترمینال و خروجی `ascx doctor` رو کنار هم بفرست. برای بازتولید باگ از یه تصویر قابل‌اشتراک استفاده کن.

## ساخت نسخهٔ انتشار

1. شمارهٔ نسخه رو توی `pyproject.toml` و `src/ascxconv/__init__.py` یکی کن.
2. توی یه checkout تمیز، `python -m pip install -e ".[release,bundle]"`، `python -m build` و `python -m twine check --strict dist/*.whl dist/*.tar.gz` رو اجرا کن.
3. فایل اجرایی هر سیستم‌عامل رو روی runner همون سیستم بساز. خروجی و چک‌سام‌ها توی GitHub Actions قابل دانلودن.
4. قبل از گذاشتن فایل‌ها روی GitHub Release، نصب wheel و اجرای هر فایل اجرایی رو چک کن.

`console.exe` از `src/ascxconv/startup/console.cs` ساخته می‌شه. بعد از تغییر کدش، روی ویندوز `scripts/build-viewer.ps1` رو از PowerShell اجرا کن.

برای تغییر آیکون، شکل‌ها رو توی `scripts/build_icon.py` عوض کن و `python scripts/build_icon.py` رو بزن. این دستور SVG، PNG و ICO رو می‌سازه. برای دیدن آیکون تازه توی Explorer دوباره `ascx.exe` رو بساز.
