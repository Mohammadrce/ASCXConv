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
        $file = [IO.Path]::Combine($dir, $size + $ext)
        if (![IO.File]::Exists($file) -or ([IO.FileInfo]::new($file)).Length -eq 0) {{
            $file = [IO.Path]::Combine($dir, $size + '.txt')
        }}
        if ([IO.File]::Exists($file) -and ([IO.FileInfo]::new($file)).Length -gt 0) {{
            Write-Host -NoNewline ([IO.File]::ReadAllText($file, [Text.Encoding]::UTF8))
            $env:ASCXCONV_SHOWN = '1'
        }}
    }} catch {{ }}
}}"""
    )


def _units(path):
    utf16 = path.encode("utf-16-le")
    return (utf16[i : i + 2] for i in range(0, len(utf16), 2))
