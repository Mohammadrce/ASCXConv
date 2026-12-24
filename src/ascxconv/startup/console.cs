// Windows startup viewer. Compile using the .NET Framework v4 C# compiler.
using System;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

internal static class StartupConsole
{
    private const int MaxCacheBytes = 262144;

    [StructLayout(LayoutKind.Sequential)]
    private struct Coord { public short X, Y; }
    [StructLayout(LayoutKind.Sequential)]
    private struct Rectangle { public short Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)]
    private struct BufferInfo
    {
        public Coord Size, Cursor;
        public ushort Attributes;
        public Rectangle Window;
        public Coord Maximum;
    }

    [DllImport("kernel32.dll")]
    private static extern IntPtr GetStdHandle(int handle);
    [DllImport("kernel32.dll")]
    private static extern bool GetConsoleMode(IntPtr handle, out uint mode);
    [DllImport("kernel32.dll")]
    private static extern bool SetConsoleMode(IntPtr handle, uint mode);
    [DllImport("kernel32.dll")]
    private static extern bool GetConsoleScreenBufferInfo(IntPtr handle, out BufferInfo info);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern bool WriteConsoleW(
        IntPtr handle, string text, uint length, out uint written, IntPtr reserved);

    private static bool Write(IntPtr handle, string text, ref bool wroteAny)
    {
        for (int offset = 0; offset < text.Length;)
        {
            int length = Math.Min(4096, text.Length - offset);
            if (offset + length < text.Length && char.IsHighSurrogate(text[offset + length - 1]))
                length--;
            if (length <= 0)
                return false;
            uint written;
            if (!WriteConsoleW(handle, text.Substring(offset, length), (uint)length, out written, IntPtr.Zero)
                || written == 0)
                return false;
            wroteAny = true;
            offset += (int)written;
        }
        return true;
    }

    private static bool IsForbiddenCategory(UnicodeCategory category)
    {
        return category == UnicodeCategory.Control
            || category == UnicodeCategory.Format
            || category == UnicodeCategory.Surrogate
            || category == UnicodeCategory.LineSeparator
            || category == UnicodeCategory.ParagraphSeparator;
    }

    private static bool IsSimpleSgr(int code)
    {
        if (code == 0 || code == 1 || code == 2 || code == 3 || code == 4
            || code == 7 || code == 9 || code == 22 || code == 23 || code == 24
            || code == 27 || code == 29 || code == 39 || code == 49)
            return true;
        return (code >= 30 && code <= 37)
            || (code >= 40 && code <= 47)
            || (code >= 90 && code <= 97)
            || (code >= 100 && code <= 107);
    }

    private static bool NextParam(string text, ref int pos, int end, out int value)
    {
        value = 0;
        if (pos >= end)
            return false;
        int start = pos;
        int acc = 0;
        while (pos < end && text[pos] != ';')
        {
            char c = text[pos];
            if (c < '0' || c > '9')
                return false;
            if (acc < 1000)
                acc = acc * 10 + (c - '0');
            pos++;
        }
        if (pos == start)
            return false;
        if (pos < end)
        {
            pos++;
            if (pos == end)
                return false;
        }
        value = acc;
        return true;
    }

    private static bool ValidSgr(string text, int start, int end)
    {
        if (start == end)
            return true;
        int pos = start;
        while (pos < end)
        {
            int code;
            if (!NextParam(text, ref pos, end, out code))
                return false;
            if (IsSimpleSgr(code))
                continue;
            if (code == 38 || code == 48)
            {
                int mode;
                if (!NextParam(text, ref pos, end, out mode))
                    return false;
                if (mode == 5)
                {
                    int idx;
                    if (!NextParam(text, ref pos, end, out idx) || idx > 255)
                        return false;
                }
                else if (mode == 2)
                {
                    int r, g, b;
                    if (!NextParam(text, ref pos, end, out r) || r > 255
                        || !NextParam(text, ref pos, end, out g) || g > 255
                        || !NextParam(text, ref pos, end, out b) || b > 255)
                        return false;
                }
                else
                {
                    return false;
                }
            }
            else
            {
                return false;
            }
        }
        return true;
    }

    private static string LoadValidated(string file, bool plainOnly, out bool hasEscape)
    {
        hasEscape = false;
        byte[] buffer = new byte[MaxCacheBytes + 1];
        int total = 0;
        try
        {
            using (var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                while (total < buffer.Length)
                {
                    int read = stream.Read(buffer, total, buffer.Length - total);
                    if (read <= 0)
                        break;
                    total += read;
                }
            }
        }
        catch (IOException) { return null; }
        catch (UnauthorizedAccessException) { return null; }

        if (total <= 0 || total > MaxCacheBytes)
            return null;

        string text;
        if (plainOnly)
        {
            for (int i = 0; i < total; i++)
            {
                if (buffer[i] >= 0x80)
                    return null;
            }
            text = Encoding.ASCII.GetString(buffer, 0, total);
        }
        else
        {
            try
            {
                text = new UTF8Encoding(false, true).GetString(buffer, 0, total);
            }
            catch (DecoderFallbackException)
            {
                return null;
            }
        }

        if (plainOnly)
        {
            bool hasBareLf = false;
            for (int i = 0; i < text.Length; i++)
            {
                char ch = text[i];
                if (ch >= 0x20 && ch <= 0x7E)
                    continue;
                if (ch == '\t')
                    continue;
                if (ch == '\r')
                {
                    if (i + 1 >= text.Length || text[i + 1] != '\n')
                        return null;
                    i++;
                    continue;
                }
                if (ch == '\n')
                {
                    hasBareLf = true;
                    continue;
                }
                return null;
            }
            return hasBareLf ? text.Replace("\r\n", "\n").Replace("\n", "\r\n") : text;
        }

        bool needsCrlf = false;
        for (int i = 0; i < text.Length;)
        {
            char ch = text[i];
            if (ch >= 0x20 && ch <= 0x7E)
            {
                i++;
                continue;
            }
            if (ch == '\x1b')
            {
                hasEscape = true;
                if (i + 1 >= text.Length || text[i + 1] != '[')
                    return null;
                int start = i + 2;
                int end = start;
                while (end < text.Length && end - start <= 80
                    && ((text[end] >= '0' && text[end] <= '9') || text[end] == ';'))
                {
                    end++;
                }
                if (end >= text.Length || text[end] != 'm')
                    return null;
                if (!ValidSgr(text, start, end))
                    return null;
                i = end + 1;
                continue;
            }
            if (ch == '\t')
            {
                i++;
                continue;
            }
            if (ch == '\r')
            {
                if (i + 1 >= text.Length || text[i + 1] != '\n')
                    return null;
                i += 2;
                continue;
            }
            if (ch == '\n')
            {
                needsCrlf = true;
                i++;
                continue;
            }
            if (ch < 0x80)
                return null;
            if (char.IsHighSurrogate(ch))
            {
                if (i + 1 >= text.Length || !char.IsLowSurrogate(text[i + 1]))
                    return null;
                if (IsForbiddenCategory(CharUnicodeInfo.GetUnicodeCategory(text, i)))
                    return null;
                i += 2;
                continue;
            }
            if (char.IsLowSurrogate(ch))
                return null;
            if (IsForbiddenCategory(CharUnicodeInfo.GetUnicodeCategory(ch)))
                return null;
            i++;
        }
        return needsCrlf ? text.Replace("\r\n", "\n").Replace("\n", "\r\n") : text;
    }

    private static int Main()
    {
        if (Environment.GetEnvironmentVariable("ASCXCONV_SHOWN") != null
            || Environment.GetEnvironmentVariable("TERM") == "dumb")
            return 1;

        IntPtr handle = GetStdHandle(-11);
        uint mode, inputMode;
        BufferInfo info;
        if (!GetConsoleMode(GetStdHandle(-10), out inputMode)
            || !GetConsoleMode(handle, out mode)
            || !GetConsoleScreenBufferInfo(handle, out info))
            return 1;

        int cols = info.Window.Right - info.Window.Left + 1;
        int rows = info.Window.Bottom - info.Window.Top + 1;
        string size = cols >= 75 && rows >= 24 ? "large"
                    : cols >= 57 && rows >= 19 ? "medium"
                    : cols >= 37 && rows >= 14 ? "small" : null;
        if (size == null)
            return 1;

        string directory = AppDomain.CurrentDomain.BaseDirectory;
        string terminalColor = Environment.GetEnvironmentVariable("COLORTERM");
        bool trueColor = !String.IsNullOrEmpty(Environment.GetEnvironmentVariable("WT_SESSION"))
            || "truecolor".Equals(terminalColor, StringComparison.OrdinalIgnoreCase)
            || "24bit".Equals(terminalColor, StringComparison.OrdinalIgnoreCase);
        bool color = Environment.GetEnvironmentVariable("NO_COLOR") == null
            && SetConsoleMode(handle, mode | 4u);
        bool hasEscape = false;
        bool wroteAny = false;
        try
        {
            string artwork = null;
            if (color)
            {
                string styledFile = Path.Combine(directory, size + (trueColor ? ".ansi" : ".ansi256"));
                artwork = LoadValidated(styledFile, false, out hasEscape);
            }
            if (artwork == null)
            {
                hasEscape = false;
                string plainFile = Path.Combine(directory, size + ".txt");
                artwork = LoadValidated(plainFile, true, out hasEscape);
            }
            if (String.IsNullOrEmpty(artwork))
                return 1;
            return Write(handle, artwork, ref wroteAny) ? 0 : 1;
        }
        catch (IOException) { return 1; }
        catch (UnauthorizedAccessException) { return 1; }
        finally
        {
            if (color)
            {
                if (hasEscape && wroteAny)
                {
                    bool resetDummy = false;
                    Write(handle, "\x1b[0m", ref resetDummy);
                }
                SetConsoleMode(handle, mode);
            }
        }
    }
}
