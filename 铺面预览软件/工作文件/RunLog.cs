using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;

namespace ChartPreview
{
    internal static class RunLog
    {
        private const string FileName = "运行日志.log";
        private static readonly Encoding Utf8 = new UTF8Encoding(false);
        private static readonly byte[] Header = Utf8.GetBytes("铺面预览软件 · 会话 " + Guid.NewGuid().ToString("N") + Environment.NewLine);
        private static Mutex writerLock;
        private static string path;

        public static void Start()
        {
            try { writerLock = new Mutex(false, @"Local\ChartPreviewRunLog"); }
            catch (Exception e) { Debug.WriteLine(e); return; }

            TryWrite(() =>
            {
                string preferred = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, FileName);
                try { Create(preferred); }
                catch (Exception e)
                {
                    string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "铺面预览软件");
                    Directory.CreateDirectory(folder);
                    Create(Path.Combine(folder, FileName));
                    using (var file = new FileStream(path, FileMode.Append, FileAccess.Write, FileShare.ReadWrite))
                        WriteEntry(file, "WARN", "程序目录无法写入日志，已使用用户目录" + Environment.NewLine + e);
                }
            });
        }

        private static void Create(string location)
        {
            using (var file = new FileStream(location, FileMode.Create, FileAccess.Write, FileShare.ReadWrite))
            {
                file.Write(Header, 0, Header.Length);
                using (var process = Process.GetCurrentProcess())
                    WriteEntry(file, "INFO", "程序启动 · PID " + process.Id + " · " + AppDomain.CurrentDomain.BaseDirectory);
            }
            path = location;
        }

        public static void Info(string message) { Append("INFO", message); }
        public static void Warn(string message) { Append("WARN", message); }
        public static void Error(string message, Exception error) { Append("ERROR", message + Environment.NewLine + error); }

        private static void Append(string level, string message)
        {
            if (path == null) return;
            TryWrite(() =>
            {
                if (path == null) return;
                using (var file = new FileStream(path, FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite))
                {
                    // A newer launch replaces the file. Older instances then stop logging to it.
                    foreach (byte value in Header)
                    {
                        if (file.ReadByte() == value) continue;
                        path = null;
                        return;
                    }
                    file.Seek(0, SeekOrigin.End);
                    WriteEntry(file, level, message);
                }
            });
        }

        private static void WriteEntry(Stream stream, string level, string message)
        {
            string time = DateTimeOffset.Now.ToString("yyyy-MM-dd HH:mm:ss.fff zzz", CultureInfo.InvariantCulture);
            byte[] entry = Utf8.GetBytes(time + " [" + level + "] " + message + Environment.NewLine);
            stream.Write(entry, 0, entry.Length);
        }

        private static void TryWrite(Action write)
        {
            bool entered = false;
            try
            {
                try { entered = writerLock.WaitOne(2000); }
                catch (AbandonedMutexException) { entered = true; }
                if (entered) write();
            }
            catch (Exception e) { Debug.WriteLine(e); }
            finally { if (entered) writerLock.ReleaseMutex(); }
        }
    }
}
