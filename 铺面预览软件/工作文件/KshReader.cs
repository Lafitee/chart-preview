using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Globalization;

namespace ChartPreview
{
    internal static class KshReader
    {
        public static bool IsKsh(string extension)
        {
            return extension.Equals(".ksh", StringComparison.OrdinalIgnoreCase);
        }

        // libkson returns an integer even when a KSH author supplied a decimal.
        public static double ReadLevel(FileInfo file, double fallback)
        {
            using (var input = new StreamReader(file.FullName, Encoding.UTF8, true))
            {
                string line;
                while ((line = input.ReadLine()) != null && line.Trim() != "--")
                {
                    var match = Regex.Match(line, @"^\s*level\s*=\s*([0-9]{1,2}\.[0-9]+)\s*$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
                    double value;
                    if (match.Success && Double.TryParse(match.Groups[1].Value, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out value))
                        return value;
                }
            }
            return fallback;
        }

        public static string Read(FileInfo file)
        {
            string executable = BundledRuntime.KshExecutable;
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
