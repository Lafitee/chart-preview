using System;
using System.Diagnostics;
using System.IO;
using System.Text;

namespace ChartPreview
{
    internal static class KshReader
    {
        public static bool IsKsh(string extension)
        {
            return extension.Equals(".ksh", StringComparison.OrdinalIgnoreCase);
        }

        public static string Read(FileInfo file)
        {
            string executable = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "ksh2kson.exe");
            if (!File.Exists(executable)) throw new FileNotFoundException("缺少 KSH 读取组件 ksh2kson.exe");
            var settings = new ProcessStartInfo(executable)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            using (var process = Process.Start(settings))
            {
                var output = process.StandardOutput.ReadToEndAsync();
                var errors = process.StandardError.ReadToEndAsync();
                try
                {
                    using (var source = file.OpenRead())
                        source.CopyTo(process.StandardInput.BaseStream);
                }
                catch (IOException)
                {
                    // A parser that exits early can close the pipe before the source is sent.
                    if (!process.HasExited) throw;
                }
                process.StandardInput.Close();
                if (!process.WaitForExit(30000))
                {
                    process.Kill();
                    throw new TimeoutException("KSH 读取超时");
                }
                string data = output.GetAwaiter().GetResult();
                if (process.ExitCode != 0 || String.IsNullOrWhiteSpace(data))
                {
                    string error = errors.GetAwaiter().GetResult().Trim();
                    throw new FormatException(error.Length == 0 ? "无法解析 KSH 铺面" : error);
                }
                return data;
            }
        }
    }
}
