<img src="docs/icon.svg" width="72" alt="ASCXConv">

# ASCXConv

*Every pixel deserves a character.*

با ASCXConv می‌تونی عکس، لوگو یا متن رو به کاراکترهای ترمینال تبدیل کنی و خروجی TXT، ANSI، HTML، PNG یا SVG بگیری. برنامه آفلاین کار می‌کنه.

[English README](docs/README.en.md)

| Classic | Balanced | High |
| --- | --- | --- |
| ![خروجی ASCII](examples/classic.png) | ![خروجی با بلوک‌های چهارخانه](examples/fidelity-balanced.png) | ![خروجی با بلوک و بریل](examples/fidelity-high.png) |

هر سه خروجی با عرض ۸۴ ستون از [fire.png](examples/fire.png) ساخته شدن. [فایل رنگی ANSI](examples/fidelity-high.ansi)

## نصب و اجرا

Python 3.11 یا جدیدتر لازم داری. این دستورها رو از پوشهٔ پروژه اجرا کن.

```sh
python -m pip install .
ascx
```

`ascx` خودش منو رو باز می‌کنه. می‌تونی بدون منو هم مستقیم خروجی بگیری.
اگه فایل اجرایی رو ساخته‌ای، توی ویندوز می‌تونی به جای `ascx` از `.\dist\ascx.exe` استفاده کنی.

```sh
ascx convert examples/fire.png --mode classic --width 80
ascx convert examples/fire.png --quality high -o art.png
ascx convert examples/fire.png --quality high -o art.svg
ascx logo examples/fire.png --width 60 -o logo.ansi
ascx batch ./images --output-dir ./exports --format png --width 120 --jobs 2
ascx show logo.ansi
ascx text "HELLO" --font slant
```

**Classic** با کاراکترهای ASCII تصویر می‌سازه. **Fidelity** رنگ هر قسمت رو با بلوک‌های ترمینال نگه می‌داره. برای سرعت از `fast`، برای پیش‌فرض از `balanced` و برای جزئیات بیشتر از `high` استفاده کن. اگه رنگ ترمینالت محدوده، `--color 256`، `--color 16` یا `--color none` رو امتحان کن.

## نمایش عکس در CMD معمولی

اگه می‌خوای عکس با باز کردن **Command Prompt معمولی** برای **حساب فعلی ویندوز** نمایش داده بشه، موقع نصب `--autorun` رو بزن. دستور اول تغییرات رو نشون می‌ده و دستور دوم اعمالشون می‌کنه.

```cmd
ascx startup install examples/fire.png --shell cmd --autorun
ascx startup install examples/fire.png --shell cmd --autorun --apply
ascx startup status
```

بعد یه CMD جدید باز کن. دسترسی ادمین لازم نیست. اگه برنامهٔ دیگه‌ای قبلاً AutoRun ثبت کرده، ASCXConv مقدار اون رو حفظ می‌کنه. دستور اول پایین AutoRun مربوط به ASCXConv رو حذف می‌کنه. `cmd /d` فقط برای یه نشست AutoRun رو رد می‌کنه.

```cmd
ascx startup uninstall --shell cmd --autorun --apply
cmd /d
```

اگه فقط توی یه تب جدا می‌خوای عکس بیاد، بدون `--autorun` نصب کن و از منوی Windows Terminal گزینهٔ **ASCXConv CMD** رو باز کن.

```cmd
ascx startup preview examples/fire.png --shell cmd
ascx startup install examples/fire.png --shell cmd --apply
```

![پیش‌نمایش Startup](examples/startup-card.png)

برای PowerShell، Bash، Zsh و Fish هم [راهنمای فارسی](docs/quick-start.fa.md) رو ببین. اندازهٔ کارت با پنجره تنظیم می‌شه. برای نگه داشتن پس‌زمینهٔ عکس از `--matte keep` و برای نمایش بدون قاب از `--layout art` استفاده کن.

## راهنما و لینک‌ها

- فرمت‌های تصویر: JPEG، PNG، WebP، BMP، TIFF و فریم اول GIF. سقف ورودی ۲۴ مگاپیکسل و سقف خروجی (شامل قاب کارت) ۱۰۰ هزار سلول و حداکثر ۲۰۰۰ سلول در هر ضلع است.
- خروجی‌های `startup` پیش از نمایش در هر پوسته با سقف ۲۵۶ کیلوبایت و اعتبارسنجی SGR/UTF-8 بررسی می‌شن و تغییرات نصب/حذف با بازگشت تراکنشی انجام می‌شن.
- برای متن فارسی، `--font-file` رو با یه فونت سازگار و Pillow دارای libraqm استفاده کن. [نمونهٔ متن فارسی](docs/quick-start.fa.md#متن-فارسی)
- [تست و ساخت](CONTRIBUTING.md) · [بنچمارک](docs/benchmarks.md) · [مجوز MIT](LICENSE) · [منابع و مجوز وابستگی‌ها](docs/references.md)
