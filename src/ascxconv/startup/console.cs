// Windows startup viewer. Compile using the .NET Framework v4 C# compiler.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

internal static class StartupConsole
{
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

    private static bool Write(IntPtr handle, string text)
    {
        for (int offset = 0; offset < text.Length;)
        {
            int length = Math.Min(4096, text.Length - offset);
            uint written;
            if (!WriteConsoleW(handle, text.Substring(offset, length), (uint)length, out written, IntPtr.Zero)
                || written == 0)
                return false;
            offset += (int)written;
        }
        return true;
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
        try
        {
            string file = Path.Combine(directory, size + (color ? (trueColor ? ".ansi" : ".ansi256") : ".txt"));
            if (!HasArtwork(file) && color)
                file = Path.Combine(directory, size + ".txt");
            if (!HasArtwork(file))
                return 1;
            string artwork = File.ReadAllText(file, Encoding.UTF8).Replace("\r\n", "\n").Replace("\n", "\r\n");
            return artwork.Length > 0 && Write(handle, artwork) ? 0 : 1;
        }
        catch (IOException) { return 1; }
        catch (UnauthorizedAccessException) { return 1; }
        finally
        {
            if (color)
                SetConsoleMode(handle, mode);
        }
    }

    private static bool HasArtwork(string file)
    {
        var info = new FileInfo(file);
        return info.Exists && info.Length > 0 && info.Length <= 262144;
    }
}
