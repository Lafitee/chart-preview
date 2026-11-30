using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.RegularExpressions;

namespace ChartPreview
{
    internal static class AudioGrouping
    {
        private static readonly string[] Extensions = { ".wav", ".ogg", ".mp3", ".flac", ".opus", ".m4a", ".aac", ".aif", ".aiff" };
        private static bool Audio(string path) { return Extensions.Contains(Path.GetExtension(path), StringComparer.OrdinalIgnoreCase); }
        public static string Identity(Chart chart, DirectoryInfo folder, DirectoryInfo root, Dictionary<string, string> cache, List<string> issues)
        {
            string unknown = "unknown:" + folder.FullName + "\0" + chart.AudioReference;
            try
            {
                string prefix = root.FullName.TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
                string found = null;
                if (!String.IsNullOrWhiteSpace(chart.AudioReference))
                {
                    for (var current = folder; current != null; current = current.Parent)
                    {
                        if (!current.FullName.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) && !current.FullName.Equals(root.FullName, StringComparison.OrdinalIgnoreCase)) break;
                        string candidate = Path.GetFullPath(Path.Combine(current.FullName, chart.AudioReference));
                        if (candidate.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                        {
                            if (Audio(candidate) && File.Exists(candidate)) { found = candidate; break; }
                            string parent = Path.GetDirectoryName(candidate);
                            if (Directory.Exists(parent))
                            {
                                found = Directory.GetFiles(parent).Where(Audio).OrderBy(p => p, StringComparer.OrdinalIgnoreCase)
                                    .FirstOrDefault(p => Path.GetFileNameWithoutExtension(p).Equals(Path.GetFileNameWithoutExtension(candidate), StringComparison.OrdinalIgnoreCase));
                                if (found != null) break;
                            }
                        }
                        if (current.FullName.Equals(root.FullName, StringComparison.OrdinalIgnoreCase)) break;
                    }
                }
                if (found == null)
                {
                    var candidates = folder.GetFiles().Where(f => Audio(f.Name) &&
                        !Regex.IsMatch(f.Name, @"(?:^|[_\-. ])(?:pre|preview|demo|se|fx|sfx|keysound|试听)(?:[_\-. ]|$)", RegexOptions.IgnoreCase)).ToArray();
                    if (candidates.Length == 1) found = candidates[0].FullName;
                }
                if (found == null) return unknown;
                string identity;
                if (!cache.TryGetValue(found, out identity))
                {
                    using (var stream = File.OpenRead(found))
                    using (var sha = SHA256.Create()) identity = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                    cache.Add(found, identity);
                }
                return identity;
            }
            catch (Exception error)
            {
                if (!(error is IOException) && !(error is UnauthorizedAccessException) && !(error is ArgumentException) && !(error is NotSupportedException) && !(error is System.Security.SecurityException)) throw;
                RunLog.Error("读取歌曲音频指纹失败 · " + chart.Path, error);
                issues.Add(chart.Path + " · 主音频尚不能确认：" + error.Message);
                return unknown;
            }
        }
    }
}
