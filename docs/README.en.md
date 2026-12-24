# ASCXConv

<img src="icon.svg" width="72" alt="ASCXConv">

*Every pixel deserves a character.*

ASCXConv turns photos, logos, and text into terminal art. It runs offline and exports TXT, ANSI, HTML, PNG, and standalone vector SVG.

## Get started

Use Python 3.11 or newer and run these commands from the project directory.

```sh
python -m pip install .
ascx
ascx convert examples/fire.png --mode classic --width 80
ascx convert examples/fire.png --quality high -o art.png
ascx convert examples/fire.png --quality high -o art.svg
ascx logo logo.png --width 60 -o logo.ansi
ascx batch ./images --output-dir ./exports --format svg --recursive --jobs 2
ascx show logo.ansi
ascx text "HELLO" --font slant
```

Classic uses an ASCII brightness ramp. Fidelity draws in color using half-blocks (Fast), quadrants (Balanced), or block and Braille masks (High). `logo` and `startup --logo` default to High quality unless overridden. Use `--color 256`, `--color 16`, or `--color none` for other palettes. [Source image](../examples/fire.png) · [Balanced output](../examples/fidelity-balanced.png)

## Show artwork when CMD opens

For regular Command Prompt windows in your Windows account, preview the AutoRun change, then apply it.

```cmd
ascx startup install examples/fire.png --shell cmd --autorun
ascx startup install examples/fire.png --shell cmd --autorun --apply
ascx startup status
```

Open a new CMD window. ASCXConv uses your account's AutoRun entry and leaves another program's existing entry alone. Remove this hook with `ascx startup uninstall --shell cmd --autorun --apply`, or run `cmd /d` to skip AutoRun for one session.

For a separate Windows Terminal tab, install without `--autorun` and open **ASCXConv CMD**. Use `--shell powershell`, `pwsh`, `bash`, `zsh`, or `fish` for those shells. [Startup preview](../examples/startup-card.png)

[Persian README](../README.md) · [Tests and builds](../CONTRIBUTING.md) · [Benchmarks](benchmarks.md) · [Licenses](references.md)
