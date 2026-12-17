using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using System.Xml;
using System.Web.Script.Serialization;

namespace ChartPreview
{
    internal sealed class VoxReader
    {
#if MODERN_DOTNET
        static VoxReader()
        {
            // The native song database declares Shift-JIS, which .NET 10
            // does not enable until the Windows code pages are registered.
            System.Text.Encoding.RegisterProvider(System.Text.CodePagesEncodingProvider.Instance);
        }
#endif
        private static readonly string[] DatabaseNames = {
            "music_db.merged.xml", "music_db.xml", "others/music_db.merged.xml", "others/music_db.xml"
        };
        private static readonly string[] DifficultyNames = { "novice", "advanced", "exhaust", "infinite", "maximum", "ultimate" };
        private static readonly string[] DifficultyCodes = { "1n", "2a", "3e", "4i", "5m", "6u" };
        private readonly Dictionary<string, Dictionary<string, XmlElement>> databases =
            new Dictionary<string, Dictionary<string, XmlElement>>(StringComparer.OrdinalIgnoreCase);
        private readonly HashSet<string> tenthsDatabases = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        public static bool IsVox(string extension)
        {
            return extension.Equals(".vox", StringComparison.OrdinalIgnoreCase);
        }

        public Chart Read(FileInfo file)
        {
            if (file.Length > 32 * 1024 * 1024) throw new FormatException("铺面文件超过 32 MB");
            var sections = new Dictionary<string, List<string[]>>(StringComparer.OrdinalIgnoreCase);
            List<string[]> section = null;
            bool legacyTrack = false;
            foreach (string raw in File.ReadLines(file.FullName))
            {
                string line = raw.Split(new[] { "//" }, StringSplitOptions.None)[0].Trim().TrimStart('\uFEFF');
                if (line.Length == 0) continue;
                if (line.StartsWith("#"))
                {
                    string name = line.Substring(1).Trim();
                    if (legacyTrack && (name.Equals("LINE", StringComparison.OrdinalIgnoreCase) ||
                        name.Equals("ITEM", StringComparison.OrdinalIgnoreCase))) continue;
                    legacyTrack = Regex.IsMatch(name, @"^TRACK[1-8] START$", RegexOptions.IgnoreCase);
                    if (legacyTrack) name = name.Substring(0, 6);
                    section = null;
                    if (!name.Equals("END", StringComparison.OrdinalIgnoreCase))
                    {
                        if (sections.ContainsKey(name)) throw new FormatException("重复的 VOX 区段 · " + name);
                        section = new List<string[]>();
                        sections.Add(name, section);
                    }
                }
                else if (section != null)
                    section.Add(line.Split((char[])null, StringSplitOptions.RemoveEmptyEntries));
            }

            int version = Integer(First(sections, "FORMAT VERSION", "10"));
            if (version < 1 || version > 13) throw new FormatException("暂不支持 VOX " + version);
            double resolution = Number(First(sections, "BEAT RESOLUTION", "48"));
            if (resolution <= 0 || resolution > 96000) throw new FormatException("无效的 VOX 时间分辨率");
            var chart = new Chart { Path = file.FullName, VoxVersion = version };
            FillMetadata(chart, file);
            var clock = new Clock(chart.Measures, Rows(sections, "BEAT INFO"), resolution);
            double end = 1;
            foreach (var row in Rows(sections, "BPM INFO"))
            {
                if (row.Length < 2 || row[1].Equals("BAROFF", StringComparison.OrdinalIgnoreCase)) continue;
                double bpm = Number(row[1]);
                if (bpm <= 0) throw new FormatException("VOX BPM 必须大于零");
                chart.Bpms.Add(new BpmChange { Pulse = clock.Pulse(row[0]), Bpm = bpm });
            }
            if (chart.Bpms.Count == 0)
            {
                double bpm = Number(First(sections, "BPM", "120"));
                if (bpm <= 0) throw new FormatException("VOX BPM 必须大于零");
                chart.Bpms.Add(new BpmChange { Pulse = 0, Bpm = bpm });
            }
            chart.Bpms.Sort((a, b) => a.Pulse.CompareTo(b.Pulse));
            double minimum = chart.Bpms.Min(b => b.Bpm), maximum = chart.Bpms.Max(b => b.Bpm);
            chart.BpmText = Library.LevelText(minimum) + (minimum == maximum ? "" : "–" + Library.LevelText(maximum));
            for (int track = 1; track <= 8; track++)
            {
                string name = "TRACK" + track;
                if (!sections.ContainsKey(name)) throw new FormatException("缺少 VOX 区段 · " + name);
                if (track == 1 || track == 8)
                {
                    ReadLasers(chart, Rows(sections, name), clock, version, track == 1 ? 0 : 1, ref end);
                    continue;
                }
                bool fx = track == 2 || track == 7;
                foreach (var row in Rows(sections, name))
                {
                    if (row.Length < 2) throw new FormatException(name + " 按键数据不完整");
                    double pulse = clock.Pulse(row[0]), length = Number(row[1]) * 240 / resolution;
                    if (length < 0) throw new FormatException(name + " 长条长度为负数");
                    chart.Buttons.Add(new ButtonNote { Pulse = pulse, Length = length, Fx = fx,
                        Lane = fx ? (track == 2 ? 0 : 1) : track - 3 });
                    end = Math.Max(end, pulse + Math.Max(1, length));
                }
            }
            var ending = Rows(sections, "END POSITION");
            if (ending.Count > 0) end = Math.Max(end, clock.Pulse(ending[0][0]));
            clock.Complete(end);
            return chart;
        }

        private static void ReadLasers(Chart chart, List<string[]> rows, Clock clock, int version, int side, ref double end)
        {
            LaserSection current = null;
            double previous = -1;
            int previousMode = 0;
            foreach (var row in rows)
            {
                if (row.Length < 5) throw new FormatException("VOX 激光数据不完整");
                double pulse = clock.Pulse(row[0]);
                if (pulse < previous) throw new FormatException("VOX 激光节点时间倒序");
                previous = pulse;
                double value = Number(row[1]);
                if (version < 12) value = value == 63 || value == 64 ? 0.5 : value / 127;
                int flag = Integer(row[2]);
                int width = Integer(row[row.Length == 5 ? 4 : 5]);
                if (value < 0 || value > 1 || flag < 0 || flag > 2 || (width != 1 && width != 2))
                    throw new FormatException("VOX 激光坐标、标记或宽度无效");
                // The optional coordinate mode is the last v13 extension, not the curve/type column.
                int mode = version >= 13 && row.Length > 10 ? Integer(row[10]) : 0;
                if (flag == 1 || current == null)
                {
                    current = new LaserSection { Side = side, Wide = width == 2 };
                    chart.Lasers.Add(current);
                    previousMode = mode;
                }
                // The head defines the range; native tail rows may reset width to 1.
                var last = current.Points.LastOrDefault();
                if (last != null && last.Pulse == pulse)
                    last.After = Coordinate(value, mode, side);
                else
                    current.Points.Add(new LaserPoint { Pulse = pulse, Before = Coordinate(value, previousMode, side),
                        After = Coordinate(value, mode, side) });
                previousMode = mode;
                end = Math.Max(end, pulse + 1);
                if (flag == 2) current = null;
            }
        }

        private static double Coordinate(double value, int mode, int side)
        {
            return mode == 0 ? value : mode == 1 ? 1 - value : side == 0 ? 0 : 1;
        }

        private void FillMetadata(Chart chart, FileInfo file)
        {
            var match = Regex.Match(file.Name, @"^(?<base>.+)_(?<slot>[1-6][naeimu])\.vox$", RegexOptions.IgnoreCase);
            string basename = match.Success ? match.Groups["base"].Value : file.Directory.Name;
            string slot = match.Groups["slot"].Value.ToLowerInvariant();
            int difficulty = Array.IndexOf(DifficultyCodes, slot);
            chart.DifficultyOrder = difficulty < 0 ? 0 : difficulty;
            chart.Difficulty = difficulty < 0 ? "VOX" : DifficultyNames[difficulty].ToUpperInvariant();
            var identity = Regex.Match(basename, @"^(?<id>\d+)_(?<name>.+)$");
            string id = identity.Groups["id"].Value;
            string resource = identity.Groups["name"].Value;
            string databaseId = id.Length > 0 ? Integer(id).ToString(CultureInfo.InvariantCulture) : "";
            chart.NativeIdentity = databaseId + "\0" + basename;
            chart.Title = resource.Length > 0 ? resource.Replace('_', ' ') : basename;
            chart.Artist = chart.Author = "";
            for (var folder = file.Directory; folder != null; folder = folder.Parent)
            {
                foreach (string relative in DatabaseNames)
                {
                    string path = System.IO.Path.Combine(folder.FullName, relative.Replace('/', System.IO.Path.DirectorySeparatorChar));
                    XmlElement music;
                    if (!ReadDatabase(path).TryGetValue(databaseId + "\0" + resource, out music)) continue;
                    chart.Title = Text(music, "info/title_name", chart.Title);
                    chart.Artist = Text(music, "info/artist_name", "");
                    var info = difficulty < 0 ? null : music.SelectSingleNode("difficulty/" + DifficultyNames[difficulty]);
                    if (info != null)
                    {
                        chart.Author = Text(info, "effected_by", "");
                        chart.Level = DecodeLevel(file.Directory, path, music, Number(Text(info, "difnum", "0")));
                    }
                    if (slot == "4i")
                    {
                        int infinity = Integer(Text(music, "info/inf_ver", "2"));
                        string[] names = { "INFINITE", "GRAVITY", "HEAVENLY", "VIVID", "EXCEED", "NABLA" };
                        if (infinity >= 2 && infinity < names.Length + 2) chart.Difficulty = names[infinity - 2];
                    }
                    chart.Jacket = Jacket(file.Directory, id, difficulty);
                    return;
                }
            }
            chart.Jacket = Jacket(file.Directory, id, difficulty);
        }

        private double DecodeLevel(DirectoryInfo directory, string database, XmlElement music, double raw)
        {
            if (raw == 0) return 0;
            if (raw > 99) return raw / 10;
            // A lone 10 or 20 may mean VI Lv.10/20 or VII Lv.1/2.
            // Use the per-song marker first, even in a mixed collection.
            string marker = Path.Combine(directory.FullName, "歌曲识别.json");
            try
            {
                if (File.Exists(marker) && new FileInfo(marker).Length <= 65536)
                {
                    var record = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(marker)) as Dictionary<string, object>;
                    object generation;
                    if (record != null && record.TryGetValue("difficulty_generation", out generation))
                    {
                        if (Object.Equals(generation, 6)) return raw;
                        if (Object.Equals(generation, 7)) return raw / 10;
                    }
                    else if (record != null && record.ContainsKey("chart_signatures")) return raw / 10;
                }
            }
            catch (Exception error)
            {
                if (!(error is IOException) && !(error is UnauthorizedAccessException) && !(error is ArgumentException) &&
                    !(error is InvalidOperationException) && !(error is System.Security.SecurityException)) throw;
                RunLog.Error("读取难度格式标记失败 · " + marker, error);
            }
            if (music.SelectSingleNode("difficulty/*/difnum[number(.) > 25]") != null) return raw / 10;
            if (music.SelectSingleNode("difficulty/*/difnum[number(.) > 0 and number(.) mod 10 != 0]") != null) return raw;
            return tenthsDatabases.Contains(database) ? raw / 10 : raw;
        }

        private Dictionary<string, XmlElement> ReadDatabase(string path)
        {
            Dictionary<string, XmlElement> entries;
            if (databases.TryGetValue(path, out entries)) return entries;
            entries = new Dictionary<string, XmlElement>(StringComparer.OrdinalIgnoreCase);
            databases.Add(path, entries);
            if (!File.Exists(path)) return entries;
            try
            {
                var settings = new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null };
                using (var reader = XmlReader.Create(path, settings))
                {
                    var document = new XmlDocument { XmlResolver = null };
                    document.Load(reader);
                    if (document.SelectSingleNode("/mdb/music/difficulty/*/difnum[number(.) > 25]") != null)
                        tenthsDatabases.Add(path);
                    foreach (XmlElement music in document.SelectNodes("/mdb/music"))
                        entries[music.GetAttribute("id").TrimStart('0') + "\0" + Text(music, "info/ascii", "")] = music;
                }
            }
            catch (Exception e)
            {
                if (!(e is IOException) && !(e is UnauthorizedAccessException) && !(e is XmlException)) throw;
                RunLog.Error("读取 VOX 歌曲数据库失败 · " + path, e);
            }
            return entries;
        }

        private static string Jacket(DirectoryInfo directory, string id, int difficulty)
        {
            if (id.Length == 0) return null;
            string[] slots = { (difficulty + 1).ToString(CultureInfo.InvariantCulture), "1" };
            foreach (string slot in slots)
                foreach (string suffix in new[] { "_b.png", ".png", "_s.png" })
                {
                    string path = System.IO.Path.Combine(directory.FullName, "jk_" + id + "_" + slot + suffix);
                    if (File.Exists(path)) return path;
                }
            return null;
        }

        private static string Text(XmlNode node, string path, string fallback)
        {
            var child = node.SelectSingleNode(path);
            return child == null || String.IsNullOrWhiteSpace(child.InnerText) ? fallback : child.InnerText.Trim();
        }

        private static List<string[]> Rows(Dictionary<string, List<string[]>> sections, string name)
        {
            List<string[]> rows;
            return sections.TryGetValue(name, out rows) ? rows : new List<string[]>();
        }

        private static string First(Dictionary<string, List<string[]>> sections, string name, string fallback)
        {
            var rows = Rows(sections, name);
            return rows.Count == 0 ? fallback : rows[0][0];
        }

        private static double Number(string text)
        {
            double value;
            if (!Double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out value) || Double.IsNaN(value) || Double.IsInfinity(value))
                throw new FormatException("无效的 VOX 数值 · " + text);
            return value;
        }

        private static int Integer(string text)
        {
            double value = Number(text);
            if (value != Math.Floor(value) || value < 0 || value > Int32.MaxValue) throw new FormatException("无效的 VOX 整数 · " + text);
            return (int)value;
        }

        private sealed class Clock
        {
            private readonly List<Measure> measures;
            private readonly Dictionary<int, double[]> signatures = new Dictionary<int, double[]>();
            private readonly double resolution;
            private double count = 4, beat = 240;

            public Clock(List<Measure> target, List<string[]> changes, double units)
            {
                measures = target;
                resolution = units;
                foreach (var row in changes)
                {
                    if (row.Length < 3) throw new FormatException("VOX 拍号数据不完整");
                    var position = Position(row[0]);
                    if (position[1] != 1 || position[2] != 0) throw new FormatException("VOX 拍号变化应位于小节起点");
                    double n = Number(row[1]), d = Number(row[2]);
                    if (n <= 0 || d <= 0 || n > 10000 || d > 10000) throw new FormatException("VOX 拍号无效");
                    signatures[position[0] - 1] = new[] { n, 960 / d };
                }
            }

            private static int[] Position(string text)
            {
                string[] values = text.Split(',');
                if (values.Length != 3) throw new FormatException("VOX 时间位置无效 · " + text);
                var position = values.Select(Integer).ToArray();
                if (position[0] < 1 || position[0] > 20000 || position[1] < 1) throw new FormatException("VOX 小节或拍数无效 · " + text);
                return position;
            }

            private void Extend()
            {
                if (measures.Count >= 20000) throw new FormatException("铺面超过 20,000 小节");
                double[] signature;
                if (signatures.TryGetValue(measures.Count, out signature)) { count = signature[0]; beat = signature[1]; }
                double start = measures.Count == 0 ? 0 : measures[measures.Count - 1].End;
                measures.Add(new Measure { Start = start, End = start + count * beat, Beat = beat });
            }

            public double Pulse(string text)
            {
                int[] position = Position(text);
                while (measures.Count < position[0]) Extend();
                var measure = measures[position[0] - 1];
                return measure.Start + (position[1] - 1) * measure.Beat + position[2] * 240 / resolution;
            }

            public void Complete(double end)
            {
                while (measures.Count == 0 || measures[measures.Count - 1].End < end) Extend();
                while (measures.Count > 1 && measures[measures.Count - 1].Start >= end) measures.RemoveAt(measures.Count - 1);
            }
        }
    }
}
