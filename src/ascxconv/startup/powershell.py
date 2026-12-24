import os
import shutil
import subprocess
from base64 import b64encode
from pathlib import Path


def details(shell):
    executable = "powershell.exe" if shell == "powershell" else "pwsh"
    path = shutil.which(executable)
    if not path:
        raise ValueError(f"{executable} is unavailable")
    try:
        result = subprocess.run(
            [
                path,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                (
                    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                    "$PROFILE.CurrentUserCurrentHost; "
                    "$env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules'); "
                    "try { Get-ExecutionPolicy -ErrorAction Stop } catch { 'Unknown' }"
                ),
            ],
            capture_output=True,
            timeout=10,
            encoding="utf-8",
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Timed out discovering the {shell} profile") from exc
    lines = result.stdout.strip().splitlines()
    if result.returncode or len(lines) != 2:
        raise ValueError(f"Unable to discover the {shell} profile")
    return Path(lines[0]), lines[1]


def directory_expression(cache):
    # Windows PowerShell ممکنه پروفایل بدون BOM رو با کدپیج قدیمی بخونه.
    codes = ",".join(str(int.from_bytes(unit, "little")) for unit in _units(str(cache)))
    return f"-join ([char[]]({codes}))"


def launch_viewer(cache):
    directory = directory_expression(cache)
    return f"""    $dir = {directory}
    $viewer = [IO.Path]::Combine($dir, 'console.exe')
    if (![IO.File]::Exists($viewer)) {{ return }}
    $previous = Test-Path Variable:LASTEXITCODE
    $exitCode = Get-Variable LASTEXITCODE -Scope Global -ValueOnly -ErrorAction Ignore
    try {{
        & $viewer
        if ($LASTEXITCODE -eq 0) {{ $env:ASCXCONV_SHOWN = '1' }}
    }} finally {{
        if ($previous) {{ Set-Variable LASTEXITCODE -Scope Global -Value $exitCode }}
        else {{ Remove-Variable LASTEXITCODE -Scope Global -ErrorAction Ignore }}
    }}"""


def terminal_command(shell, cache):
    executable = "powershell.exe" if shell == "powershell" else "pwsh.exe"
    code = "& {\n" + launch_viewer(cache) + "\n}"
    encoded = b64encode(code.encode("utf-16-le")).decode("ascii")
    return f"{executable} -NoLogo -NoProfile -NoExit -EncodedCommand {encoded}"


def hook(cache):
    header = """& {
    if ($Host.Name -ne 'ConsoleHost' -or [Console]::IsOutputRedirected -or
        [Console]::IsInputRedirected -or $env:TERM -eq 'dumb' -or $env:ASCXCONV_SHOWN) { return }
    foreach ($arg in [Environment]::GetCommandLineArgs() | Select-Object -Skip 1) {
        if ($arg -notmatch '^[-/](nologo|noexit|noprofile|login)$') { return }
    }"""
    if os.name == "nt":
        return header + "\n" + launch_viewer(cache) + "\n}"
    directory = directory_expression(cache)
    return (
        header
        + f"""
    try {{
        $extent = $Host.UI.RawUI.WindowSize
        if ($extent.Width -ge 75 -and $extent.Height -ge 24) {{ $size = 'large' }}
        elseif ($extent.Width -ge 57 -and $extent.Height -ge 19) {{ $size = 'medium' }}
        elseif ($extent.Width -ge 37 -and $extent.Height -ge 14) {{ $size = 'small' }}
        else {{ return }}
        $dir = {directory}
        $ext = '.txt'
        if (!(Test-Path Env:NO_COLOR) -and $Host.UI.SupportsVirtualTerminal) {{
            if ($env:WT_SESSION -or $env:COLORTERM -match '^(truecolor|24bit)$') {{ $ext = '.ansi' }}
            elseif ($env:TERM -like '*256color*' -or $env:OS -eq 'Windows_NT') {{ $ext = '.ansi256' }}
        }}
        $simple = [Collections.Generic.HashSet[int]]::new([int[]](0,1,2,3,4,7,9,22,23,24,27,29,30,31,32,33,34,35,36,37,39,40,41,42,43,44,45,46,47,49,90,91,92,93,94,95,96,97,100,101,102,103,104,105,106,107))
        $readSafe = {{
            param([string]$path, [bool]$plainOnly)
            $buf = New-Object byte[] 262145
            $total = 0
            try {{
                $fs = [IO.FileStream]::new($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
                try {{
                    while ($total -lt 262145) {{
                        $n = $fs.Read($buf, $total, 262145 - $total)
                        if ($n -le 0) {{ break }}
                        $total += $n
                    }}
                }} finally {{ $fs.Dispose() }}
            }} catch {{ return $null }}
            if ($total -le 0 -or $total -gt 262144) {{ return $null }}
            if ($plainOnly) {{
                for ($i = 0; $i -lt $total; $i++) {{ if ($buf[$i] -ge 0x80) {{ return $null }} }}
                $text = [Text.Encoding]::ASCII.GetString($buf, 0, $total)
            }} else {{
                try {{ $text = [Text.UTF8Encoding]::new($false, $true).GetString($buf, 0, $total) }}
                catch {{ return $null }}
            }}
            $text = $text.Replace("`r`n", "`n")
            if ($plainOnly) {{
                for ($i = 0; $i -lt $text.Length; $i++) {{
                    $c = [int]$text[$i]
                    if ($c -ne 10 -and $c -ne 9 -and ($c -lt 32 -or $c -gt 126)) {{ return $null }}
                }}
                return @($text, $false)
            }}
            $hasEsc = $false
            for ($i = 0; $i -lt $text.Length;) {{
                $ch = $text[$i]
                if ($ch -eq [char]27) {{
                    $hasEsc = $true
                    if ($i + 1 -ge $text.Length -or $text[$i + 1] -ne '[') {{ return $null }}
                    $start = $i + 2
                    $end = $start
                    while ($end -lt $text.Length -and ($end - $start) -le 80 -and (($text[$end] -ge '0' -and $text[$end] -le '9') -or $text[$end] -eq ';')) {{ $end++ }}
                    if ($end -ge $text.Length -or $text[$end] -ne 'm') {{ return $null }}
                    $seq = $text.Substring($start, $end - $start)
                    if ($seq.Length -gt 0) {{
                        $parts = $seq.Split(';')
                        for ($k = 0; $k -lt $parts.Length; $k++) {{
                            $code = 0
                            if ($parts[$k] -notmatch '^[0-9]+$' -or ![int]::TryParse($parts[$k], [Globalization.NumberStyles]::None, [Globalization.CultureInfo]::InvariantCulture, [ref]$code)) {{ return $null }}
                            if ($simple.Contains($code)) {{ continue }}
                            if ($code -eq 38 -or $code -eq 48) {{
                                $mode = 0
                                if ($k + 1 -ge $parts.Length -or $parts[$k + 1] -notmatch '^[0-9]+$' -or ![int]::TryParse($parts[$k + 1], [Globalization.NumberStyles]::None, [Globalization.CultureInfo]::InvariantCulture, [ref]$mode)) {{ return $null }}
                                if ($mode -eq 5) {{
                                    $v = 0
                                    if ($k + 2 -ge $parts.Length -or $parts[$k + 2] -notmatch '^[0-9]+$' -or ![int]::TryParse($parts[$k + 2], [Globalization.NumberStyles]::None, [Globalization.CultureInfo]::InvariantCulture, [ref]$v) -or $v -lt 0 -or $v -gt 255) {{ return $null }}
                                    $k += 2
                                }} elseif ($mode -eq 2) {{
                                    if ($k + 4 -ge $parts.Length) {{ return $null }}
                                    for ($j = 2; $j -le 4; $j++) {{
                                        $v = 0
                                        if ($parts[$k + $j] -notmatch '^[0-9]+$' -or ![int]::TryParse($parts[$k + $j], [Globalization.NumberStyles]::None, [Globalization.CultureInfo]::InvariantCulture, [ref]$v) -or $v -lt 0 -or $v -gt 255) {{ return $null }}
                                    }}
                                    $k += 4
                                }} else {{ return $null }}
                            }} else {{ return $null }}
                        }}
                    }}
                    $i = $end + 1
                    continue
                }}
                if ($ch -eq "`n" -or $ch -eq "`t") {{ $i++; continue }}
                if ([char]::IsHighSurrogate($ch)) {{
                    if ($i + 1 -ge $text.Length -or ![char]::IsLowSurrogate($text[$i + 1])) {{ return $null }}
                    $cat = [Globalization.CharUnicodeInfo]::GetUnicodeCategory($text, $i)
                    if ($cat -in @([Globalization.UnicodeCategory]::Control,[Globalization.UnicodeCategory]::Format,[Globalization.UnicodeCategory]::Surrogate,[Globalization.UnicodeCategory]::LineSeparator,[Globalization.UnicodeCategory]::ParagraphSeparator)) {{ return $null }}
                    $i += 2; continue
                }}
                if ([char]::IsLowSurrogate($ch)) {{ return $null }}
                $cat = [Globalization.CharUnicodeInfo]::GetUnicodeCategory($ch)
                if ($cat -in @([Globalization.UnicodeCategory]::Control,[Globalization.UnicodeCategory]::Format,[Globalization.UnicodeCategory]::Surrogate,[Globalization.UnicodeCategory]::LineSeparator,[Globalization.UnicodeCategory]::ParagraphSeparator)) {{ return $null }}
                $i++
            }}
            return @($text, $hasEsc)
        }}
        $loaded = $null
        if ($ext -ne '.txt') {{
            $loaded = & $readSafe ([IO.Path]::Combine($dir, $size + $ext)) $false
        }}
        if ($null -eq $loaded) {{
            $loaded = & $readSafe ([IO.Path]::Combine($dir, $size + '.txt')) $true
        }}
        if ($null -ne $loaded) {{
            Write-Host -NoNewline $loaded[0]
            if ($loaded[1]) {{ Write-Host -NoNewline ("$([char]27)[0m") }}
            $env:ASCXCONV_SHOWN = '1'
        }}
    }} catch {{ }}
}}"""
    )


def _units(path):
    utf16 = path.encode("utf-16-le")
    return (utf16[i : i + 2] for i in range(0, len(utf16), 2))
