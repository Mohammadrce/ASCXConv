# راهنمای سریع ASCXConv

با Python 3.11 یا جدیدتر از پوشهٔ پروژه شروع کن.

```sh
python -m pip install .
ascx convert examples/fire.png --mode classic --width 80 -o art.txt
ascx convert examples/fire.png --quality high -o art.png
ascx convert examples/fire.png --quality high -o art.svg
ascx logo examples/fire.png --width 60 -o logo.ansi
ascx batch ./images --output-dir ./exports --format png --width 120 --jobs 2
ascx batch ./images --output-dir ./exports --format html --dry-run
ascx show logo.ansi
ascx text "OLDRCE" --font slant
ascx doctor
```

## متن فارسی

یه فایل فونت سازگار لازم داری. برای شکل‌دهی فارسی و عربی، Pillow هم باید libraqm داشته باشه. برای چک کردنش `ascx doctor` رو بزن.

```sh
ascx text "سلام دنیا" --font-file "path/to/font.ttf" --width 60 --output persian.png
```

## عکس موقع باز شدن CMD

برای اینکه عکس توی **CMD معمولیِ حساب فعلی ویندوز** بیاد، `--autorun` رو بزن. اول دستور بدون `--apply` رو اجرا کن تا ببینی چی تغییر می‌کنه.

```cmd
ascx startup preview examples/fire.png --shell cmd
ascx startup install examples/fire.png --shell cmd --autorun
ascx startup install examples/fire.png --shell cmd --autorun --apply
ascx startup status
```

حالا یه CMD جدید باز کن. برای حذفش `ascx startup uninstall --shell cmd --autorun --apply` رو بزن. `cmd /d` هم AutoRun رو فقط برای همون نشست رد می‌کنه.

اگه نمی‌خوای AutoRun فعال کنی، بدون `--autorun` نصب کن و از منوی Windows Terminal گزینهٔ **ASCXConv CMD** رو باز کن.

## پوسته‌های دیگه

این مثال برای Windows PowerShell هست. برای PowerShell 7 از `--shell pwsh` و برای پوسته‌های لینوکس از `--shell bash`، `--shell zsh` یا `--shell fish` استفاده کن.

```sh
ascx startup preview examples/fire.png --shell powershell
ascx startup install examples/fire.png --shell powershell
ascx startup install examples/fire.png --shell powershell --apply
ascx startup status
ascx startup uninstall --shell powershell --apply
```

اگه PowerShell اجرای پروفایل رو محدود کرده باشه، ASCXConv یه نمایهٔ جدا در Windows Terminal می‌سازه. برای باز کردن PowerShell بدون پروفایل، از `powershell -NoProfile` یا `pwsh -NoProfile` استفاده کن.

اندازهٔ کارت با پنجره تنظیم می‌شه. `--matte keep` پس‌زمینهٔ عکس رو نگه می‌داره و `--title "My workspace"` عنوان رو عوض می‌کنه.
