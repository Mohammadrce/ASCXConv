import os
import shlex
from pathlib import Path


def profile(shell):
    home = Path.home()
    if shell == "fish":
        return (
            Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
            / "fish"
            / "config.fish"
        )
    if shell == "zsh":
        return Path(os.environ.get("ZDOTDIR") or home) / ".zshrc"
    return home / ".bashrc"


def hook(shell, cache):
    if shell == "fish":
        directory = "'" + str(cache).replace("\\", "\\\\").replace("'", "\\'") + "'"
        return f"""if status is-interactive; and isatty stdin; and isatty stdout; and not set -q ASCXCONV_SHOWN; and test "$TERM" != dumb
    function __ascxconv_show
        set -l cols (tput cols 2>/dev/null)
        set -l rows (tput lines 2>/dev/null)
        if test -n "$cols"; and test -n "$rows"
            set -l size small
            if test $cols -ge 75; and test $rows -ge 24
                set size large
            else if test $cols -ge 57; and test $rows -ge 19
                set size medium
            else if test $cols -lt 37; or test $rows -lt 14
                return
            end
            set -l file {directory}/$size.txt
            if not set -q NO_COLOR; and string match -qri '^utf-?8$' -- (locale charmap 2>/dev/null)
                if set -q WT_SESSION; or string match -qri '^(truecolor|24bit)$' -- "$COLORTERM"
                    set file {directory}/$size.ansi
                else if string match -q '*256color*' -- "$TERM"
                    set file {directory}/$size.ansi256
                end
            end
            if not test -r "$file"; or not test -s "$file"
                set file {directory}/$size.txt
            end
            if test -r "$file"; and test -s "$file"
                set -gx ASCXCONV_SHOWN 1
                command cat -- "$file"
            end
        end
    end
    __ascxconv_show
    functions -e __ascxconv_show
end"""
    directory = shlex.quote(str(cache))
    return f"""if [[ $- == *i* && -t 0 && -t 1 && ${{TERM-}} != dumb && -z ${{ASCXCONV_SHOWN-}} ]]; then
    __ascxconv_show() {{
        local cols rows size suffix=txt file
        cols=$(tput cols 2>/dev/null) || return
        rows=$(tput lines 2>/dev/null) || return
        if (( cols >= 75 && rows >= 24 )); then size=large
        elif (( cols >= 57 && rows >= 19 )); then size=medium
        elif (( cols >= 37 && rows >= 14 )); then size=small
        else return
        fi
        if [[ -z ${{NO_COLOR+x}} ]]; then
            case "$(locale charmap 2>/dev/null)" in UTF-8|UTF8|utf-8|utf8)
                if [[ -n ${{WT_SESSION-}} || ${{COLORTERM-}} == truecolor || ${{COLORTERM-}} == 24bit ]]; then suffix=ansi
                elif [[ ${{TERM-}} == *256color* ]]; then suffix=ansi256
                fi;;
            esac
        fi
        file={directory}/"$size.$suffix"
        [[ -r "$file" && -s "$file" ]] || file={directory}/"$size.txt"
        if [[ -r "$file" && -s "$file" ]]; then
            export ASCXCONV_SHOWN=1
            command cat -- "$file"
        fi
    }}
    __ascxconv_show
    unset -f __ascxconv_show
fi"""
