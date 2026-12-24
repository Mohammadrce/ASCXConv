import os
import shlex
from pathlib import Path

# اعتبارسنجی کش پیش از چاپ (سقف ۲۵۶ کیلوبایت، UTF-8 و SGR مجاز).
_AWK_VALIDATOR = (
    r"function bad(cp){"
    r"if(cp<=31||(cp>=127&&cp<=159)||cp==173||cp==1564||cp==1757||cp==1807||"
    r"cp==2274||cp==6158||cp==65279||cp==69821||cp==69837||cp==917505)return 1;"
    r"if((cp>=1536&&cp<=1541)||(cp>=2192&&cp<=2193)||(cp>=8203&&cp<=8207)||"
    r"(cp>=8232&&cp<=8238)||(cp>=8288&&cp<=8292)||(cp>=8294&&cp<=8303)||"
    r"(cp>=65529&&cp<=65531)||(cp>=78896&&cp<=78911)||(cp>=113824&&cp<=113827)||"
    r"(cp>=119155&&cp<=119162)||(cp>=917536&&cp<=917631))return 1;"
    r"return 0}"
    r"function vsgr(seq, n,p,k,c,m,j,v){"
    r'if(seq=="")seq="0";'
    r'n=split(seq,p,";");'
    r"for(k=1;k<=n;k++){"
    r"if(p[k]!~/^[0-9]+$/)return 0;"
    r"c=p[k]+0;"
    r"if(c in sim)continue;"
    r"if(c==38||c==48){"
    r"if(k+1>n||p[k+1]!~/^[0-9]+$/)return 0;"
    r"m=p[k+1]+0;"
    r"if(m==5){if(k+2>n||p[k+2]!~/^[0-9]+$/)return 0;v=p[k+2]+0;if(v<0||v>255)return 0;k+=2}"
    r"else if(m==2){if(k+4>n)return 0;for(j=2;j<=4;j++){if(p[k+j]!~/^[0-9]+$/)return 0;v=p[k+j]+0;if(v<0||v>255)return 0}k+=4}"
    r"else return 0}else return 0}return 1}"
    r"function vutf8(s, i,n,b1,b2,b3,b4,cp){"
    r"n=length(s);"
    r"for(i=1;i<=n;){"
    r"b1=ord[substr(s,i,1)];"
    r"if(b1<194||b1>244)return 0;"
    r"if(b1<=223){if(i+1>n)return 0;b2=ord[substr(s,i+1,1)];if(b2<128||b2>191)return 0;cp=(b1-192)*64+(b2-128);i+=2}"
    r"else if(b1<=239){if(i+2>n)return 0;b2=ord[substr(s,i+1,1)];b3=ord[substr(s,i+2,1)];if(b3<128||b3>191)return 0;"
    r"if(b1==224&&(b2<160||b2>191))return 0;if(b1==237&&(b2<128||b2>159))return 0;if(b1!=224&&b1!=237&&(b2<128||b2>191))return 0;"
    r"cp=(b1-224)*4096+(b2-128)*64+(b3-128);i+=3}"
    r"else{if(i+3>n)return 0;b2=ord[substr(s,i+1,1)];b3=ord[substr(s,i+2,1)];b4=ord[substr(s,i+3,1)];"
    r"if(b3<128||b3>191||b4<128||b4>191)return 0;if(b1==240&&(b2<144||b2>191))return 0;"
    r"if(b1==244&&(b2<128||b2>143))return 0;if(b1!=240&&b1!=244&&(b2<128||b2>191))return 0;"
    r"cp=(b1-240)*262144+(b2-128)*4096+(b3-128)*64+(b4-128);i+=4}"
    r"if(bad(cp))return 0}return 1}"
    r'BEGIN{RS="\002";for(i=1;i<256;i++)ord[sprintf("%c",i)]=i;'
    r'split("0 1 2 3 4 7 9 22 23 24 27 29 30 31 32 33 34 35 36 37 39 40 41 42 43 44 45 46 47 49 90 91 92 93 94 95 96 97 100 101 102 103 104 105 106 107",t," ");'
    r"for(i in t)sim[t[i]+0]=1;ok=0}"
    r'{if(NR!=1||substr($0,length($0))!="X"){ok=0;exit 1}'
    r"raw=substr($0,1,length($0)-1);"
    r"if(length(raw)<1||length(raw)>262144){ok=0;exit 1}"
    r'gsub(/\r\n/,"\n",raw);'
    r"if(plain_only){if(raw~/[^\011\012\040-\176]/){ok=0;exit 1}has_esc=0}"
    r'else{has_esc=0;nl=split(raw,ls,"\n");'
    r"for(li=1;li<=nl;li++){"
    r's=ls[li];pl="";'
    r'while((pos=index(s,"\033"))>0){'
    r"has_esc=1;pl=pl substr(s,1,pos-1);s=substr(s,pos);"
    r"if(!match(s,/^\033\[[0-9;]*m/)||RLENGTH>83){ok=0;exit 1}"
    r"if(!vsgr(substr(s,3,RLENGTH-3))){ok=0;exit 1}"
    r"s=substr(s,RLENGTH+1)}"
    r"pl=pl s;"
    r"if(pl~/[\001-\010\013-\037\177]/){ok=0;exit 1}"
    r'gsub(/[\011\040-\176]+/,"",pl);'
    r"if(length(pl)>0&&!vutf8(pl)){ok=0;exit 1}}}"
    r"ok=1}"
    r'END{if(!ok)exit 1;printf "%s",raw;if(has_esc)printf "\033[0m"}'
)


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
    function __ascxconv_emit
        set -l target $argv[1]
        set -l plain_only $argv[2]
        test -f "$target"; and test -r "$target"; or return 1
        begin
            command head -c 262145 < "$target" 2>/dev/null; and printf 'X'
        end | env LC_ALL=C command tr '\\000' '\\001' | env LC_ALL=C command awk -v plain_only="$plain_only" '{_AWK_VALIDATOR}'
    end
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
            set -l suffix txt
            if not set -q NO_COLOR; and string match -qri '^utf-?8$' -- (locale charmap 2>/dev/null)
                if set -q WT_SESSION; or string match -qri '^(truecolor|24bit)$' -- "$COLORTERM"
                    set suffix ansi
                else if string match -q '*256color*' -- "$TERM"
                    set suffix ansi256
                end
            end
            if test "$suffix" != txt; and __ascxconv_emit {directory}/$size.$suffix 0
                set -gx ASCXCONV_SHOWN 1
            else if __ascxconv_emit {directory}/$size.txt 1
                set -gx ASCXCONV_SHOWN 1
            end
        end
    end
    __ascxconv_show
    functions -e __ascxconv_show __ascxconv_emit
end"""
    directory = shlex.quote(str(cache))
    return f"""if [[ $- == *i* && -t 0 && -t 1 && ${{TERM-}} != dumb && -z ${{ASCXCONV_SHOWN-}} ]]; then
    __ascxconv_emit() {{
        local target="$1" plain_only="$2"
        [[ -f "$target" && -r "$target" ]] || return 1
        (command head -c 262145 < "$target" 2>/dev/null && printf 'X') | LC_ALL=C command tr '\\000' '\\001' | LC_ALL=C command awk -v plain_only="$plain_only" '{_AWK_VALIDATOR}'
    }}
    __ascxconv_show() {{
        local cols rows size suffix=txt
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
        if [[ "$suffix" != txt ]] && __ascxconv_emit {directory}/"$size.$suffix" 0; then
            export ASCXCONV_SHOWN=1
        elif __ascxconv_emit {directory}/"$size.txt" 1; then
            export ASCXCONV_SHOWN=1
        fi
    }}
    __ascxconv_show
    unset -f __ascxconv_show __ascxconv_emit
fi"""
