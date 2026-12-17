using System;
using System.ComponentModel;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Media.Imaging;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace ChartPreview
{
    internal sealed class ButtonNote
    {
        public double Pulse, Length;
        public int Lane;
        public bool Fx;
    }

    internal sealed class LaserPoint
    {
        public double Pulse, Before, After, CurveX, CurveY;
    }

    internal sealed class LaserSection
    {
        public int Side;
        public bool Wide;
        public readonly List<LaserPoint> Points = new List<LaserPoint>();
    }

    internal sealed class BpmChange
    {
        public double Pulse, Bpm;
    }

    internal sealed class Measure
    {
        public double Start, End, Beat;
    }

    internal sealed class Chart
    {
        public string Path, Title, Artist, Author, Jacket, Difficulty, BpmText;
        public string SourceRoot, CollectionPath;
        public string AudioReference, AudioIdentity, NativeIdentity;
        public int DifficultyOrder, VoxVersion;
        public double Level;
        public readonly List<ButtonNote> Buttons = new List<ButtonNote>();
        public readonly List<LaserSection> Lasers = new List<LaserSection>();
        public readonly List<BpmChange> Bpms = new List<BpmChange>();
        public readonly List<Measure> Measures = new List<Measure>();

        public string LevelText { get { return Library.LevelText(Level); } }
        public bool IsVox { get { return VoxReader.IsVox(System.IO.Path.GetExtension(Path)); } }
        public string DifficultyLabel { get { return Regex.Replace(Difficulty ?? "", @"[\r\n\u0085\u2028\u2029]+", " ") + "   Lv. " + LevelText; } }
        public string AuthorLabel { get { return String.IsNullOrWhiteSpace(Author) ? "" : " · " + Regex.Replace(Author.Trim(), @"[\r\n\u0085\u2028\u2029]+", " "); } }
        public string FormatSuffix { get { return IsVox ? "   · VOX" : ""; } }
        public string Label { get { return DifficultyLabel + AuthorLabel + FormatSuffix; } }
    }

    internal sealed class Song : INotifyPropertyChanged
    {
        public string Title { get; set; }
        public string Artist { get; set; }
        public string Jacket { get; set; }
        public string LevelText { get; set; }
        public string SourceRoot { get; set; }
        public string CollectionPath { get; set; }
        public string BaseTitle { get; set; }
        public string AudioIdentity { get; set; }
        public string GroupIdentity { get; set; }
        public string Key { get { return CollectionPath + "\0" + Title + "\0" + Artist + "\0" + AudioIdentity + "\0" + GroupIdentity + (CanConvert ? "\0ksm" : "\0vox"); } }
        public List<Chart> Charts;
        public bool CanConvert { get { return Charts != null && Charts.All(c => !c.IsVox); } }
        public string FormatLabel { get { return Charts != null && Charts.Any(c => c.IsVox) ? "VOX 铺面" :
            !String.IsNullOrEmpty(AudioIdentity) && AudioIdentity.Length == 64 ? "音频 " + AudioIdentity.Substring(0, 6) : "音频待确认"; } }
        private bool includeInBatch = true;
        public event PropertyChangedEventHandler PropertyChanged;

        public bool IncludeInBatch
        {
            get { return includeInBatch; }
            set
            {
                if (value == includeInBatch) return;
                includeInBatch = value;
                var handler = PropertyChanged;
                if (handler != null) handler(this, new PropertyChangedEventArgs("IncludeInBatch"));
            }
        }
        private BitmapImage thumbnail;
        private bool triedThumbnail;

        public BitmapImage JacketImage
        {
            get
            {
                if (triedThumbnail) return thumbnail;
                triedThumbnail = true;
                if (Jacket == null) return null;
                try
                {
                    using (var stream = File.OpenRead(Jacket))
                    {
                        var image = new BitmapImage();
                        image.BeginInit();
                        image.CacheOption = BitmapCacheOption.OnLoad;
                        image.DecodePixelWidth = 160;
                        image.StreamSource = stream;
                        image.EndInit();
                        image.Freeze();
                        thumbnail = image;
                    }
                }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
                catch (NotSupportedException) { }
                catch (FormatException) { }
                return thumbnail;
            }
        }
    }

    internal sealed class ScanResult
    {
        public readonly List<Song> Songs = new List<Song>();
        public readonly List<string> Issues = new List<string>();
        public int ChartCount;
    }

    internal static class Library
    {
        private static readonly string[] ImageExtensions = { ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff" };
        private static readonly string[] CoverNames = { "cover", "jacket", "jkt", "jak", "album", "albumart", "folder", "曲绘",
            "thumb", "thumbnail", "preview", "预览图" };
        private static readonly Regex JacketSuffix = new Regex(@"[_\-. ](?:b|s|t|preview|thumb(?:nail)?|\d{2,4}(?:x\d{2,4})?)$",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        public static string LevelText(double level)
        {
            return level > 0 ? level.ToString("0.##", CultureInfo.InvariantCulture) : "—";
        }

        public static ScanResult Scan(string directory)
        {
            return ScanCore(directory, "auto");
        }

        public static ScanResult ScanPaths(IEnumerable<ScanPath> paths)
        {
            var result = new ScanResult();
            var charts = new List<Chart>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            // A specifically added subfolder takes precedence over an overlapping parent path.
            foreach (var path in LibraryPaths.Normalize(paths).Where(p => p.Enabled).OrderByDescending(p => p.Path.Length))
            {
                try
                {
                    RunLog.Info("扫描路径 · " + path.Kind + " · " + path.Path);
                    var loaded = ScanCore(path.Path, path.Kind);
                    result.Issues.AddRange(loaded.Issues);
                    foreach (var song in loaded.Songs)
                        foreach (var chart in song.Charts)
                            if (seen.Add(chart.Path)) charts.Add(chart);
                }
                catch (Exception e)
                {
                    if (!(e is IOException) && !(e is UnauthorizedAccessException) && !(e is System.Security.SecurityException)) throw;
                    RunLog.Error("扫描路径失败 · " + path.Path, e);
                    result.Issues.Add(path.Path + " · " + e.Message);
                }
            }
            FillSongs(result, charts);
            return result;
        }

        private static ScanResult ScanCore(string directory, string kind)
        {
            var result = new ScanResult();
            var charts = new List<Chart>();
            var vox = new VoxReader();
            var pending = new Stack<DirectoryInfo>();
            var root = new DirectoryInfo(directory);
            var audioHashes = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            pending.Push(root);
            while (pending.Count != 0)
            {
                var current = pending.Pop();
                try
                {
                    var files = current.GetFiles();
                    var images = files.Where(f => IsImage(f.Name)).OrderBy(f => f.Name, StringComparer.OrdinalIgnoreCase).ToArray();
                    var chartFiles = files.Where(f =>
                        (kind != "mod" && (IsKson(f.Extension) || KshReader.IsKsh(f.Extension))) ||
                        (kind != "ksm" && VoxReader.IsVox(f.Extension)))
                        .GroupBy(f => System.IO.Path.GetFileNameWithoutExtension(f.Name) +
                            (VoxReader.IsVox(f.Extension) ? "\0VOX" : ""), StringComparer.OrdinalIgnoreCase);
                    foreach (var pair in chartFiles)
                    {
                        foreach (var file in pair.OrderByDescending(f => IsKson(f.Extension)))
                        {
                            try
                            {
                                var chart = VoxReader.IsVox(file.Extension) ? vox.Read(file) : Read(file);
                                chart.SourceRoot = root.FullName;
                                chart.CollectionPath = chart.IsVox ? LibraryPaths.VoxCollection(current, root) : root.FullName;
                                if (!chart.IsVox) chart.AudioIdentity = AudioGrouping.Identity(chart, current, root, audioHashes, result.Issues);
                                charts.Add(chart);
                                string reference = chart.Jacket;
                                chart.Jacket = chart.IsVox && File.Exists(reference) ? reference : null;
                                try { if (chart.Jacket == null) chart.Jacket = FindJacket(reference, current, root, images); }
                                catch (IOException) { }
                                catch (UnauthorizedAccessException) { }
                                catch (ArgumentException) { }
                                catch (NotSupportedException) { }
                                break;
                            }
                            catch (Exception e)
                            {
                                RunLog.Error("读取铺面失败 · " + file.FullName, e);
                                result.Issues.Add(file.FullName + " · " + e.Message);
                            }
                        }
                    }

                    foreach (var child in current.GetDirectories())
                    {
                        if (child.Name != "曲库管理记录" && !child.Name.StartsWith(".chart-manager-", StringComparison.OrdinalIgnoreCase) &&
                            (kind == "mod" || (child.Name != "转铺" && child.Name != "ksm_1")) &&
                            !child.Name.StartsWith(".ksm_1-", StringComparison.Ordinal) &&
                            !child.Name.StartsWith(".ksm-append-", StringComparison.Ordinal) &&
                            (child.Attributes & FileAttributes.ReparsePoint) == 0)
                            pending.Push(child);
                    }
                }
                catch (IOException e)
                {
                    if (current == root) throw;
                    RunLog.Error("扫描子目录失败 · " + current.FullName, e);
                    result.Issues.Add(current.FullName + " · " + e.Message);
                }
                catch (UnauthorizedAccessException e)
                {
                    if (current == root) throw;
                    RunLog.Error("无法访问子目录 · " + current.FullName, e);
                    result.Issues.Add(current.FullName + " · " + e.Message);
                }
            }

            FillSongs(result, charts);
            return result;
        }

        private static void FillSongs(ScanResult result, List<Chart> charts)
        {
            foreach (var group in charts.GroupBy(c => c.CollectionPath + "\0" + c.Title + "\0" + c.Artist +
                (c.IsVox ? "\0VOX\0" + c.NativeIdentity : "\0KSM\0" + c.AudioIdentity), StringComparer.OrdinalIgnoreCase))
            {
                var ordered = group.OrderBy(c => c.Level).ThenBy(c => c.DifficultyOrder)
                    .ThenBy(c => c.Author, StringComparer.OrdinalIgnoreCase).ThenBy(c => c.Path, StringComparer.OrdinalIgnoreCase).ToList();
                int parts = ordered[0].IsVox ? 1 : (ordered.Count + 4) / 5;
                for (int i = 0; i < parts; i++)
                {
                    var ranked = (ordered[0].IsVox ? ordered : ordered.Skip(i * 5).Take(5)).OrderByDescending(c => c.Level)
                        .ThenByDescending(c => c.DifficultyOrder).ThenBy(c => c.Path, StringComparer.OrdinalIgnoreCase).ToList();
                    var best = ranked[0];
                    result.Songs.Add(new Song {
                        Title = best.Title + (parts > 1 ? " [CHART " + (i + 1) + "/" + parts + "]" : ""), BaseTitle = best.Title,
                        Artist = best.Artist, LevelText = best.LevelText, Charts = ranked,
                        AudioIdentity = best.IsVox ? best.NativeIdentity : best.AudioIdentity, GroupIdentity = i.ToString(CultureInfo.InvariantCulture),
                        Jacket = ranked.Select(c => c.Jacket).FirstOrDefault(p => !String.IsNullOrEmpty(p)),
                        SourceRoot = best.SourceRoot, CollectionPath = best.CollectionPath, IncludeInBatch = !best.IsVox
                    });
                }
            }
            result.Songs.Sort((a, b) =>
            {
                int order = StringComparer.CurrentCultureIgnoreCase.Compare(a.Title, b.Title);
                return order != 0 ? order : StringComparer.OrdinalIgnoreCase.Compare(a.Artist, b.Artist);
            });
            result.ChartCount = charts.Count;
        }

        private static bool IsImage(string path)
        {
            return ImageExtensions.Contains(System.IO.Path.GetExtension(path), StringComparer.OrdinalIgnoreCase);
        }

        private static bool IsKson(string extension)
        {
            return extension.Equals(".kson", StringComparison.OrdinalIgnoreCase);
        }

        private static string FindJacket(string reference, DirectoryInfo folder, DirectoryInfo root, FileInfo[] images)
        {
            string rootPrefix = root.FullName.TrimEnd('\\') + "\\";
            if (!String.IsNullOrWhiteSpace(reference) && reference.IndexOfAny(System.IO.Path.GetInvalidPathChars()) < 0 &&
                !System.IO.Path.IsPathRooted(reference) && reference.IndexOf(':') < 0)
            {
                for (var source = folder; source != null; source = source.Parent)
                {
                    var normalized = System.IO.Path.GetFullPath(System.IO.Path.Combine(source.FullName, reference));
                    if (normalized.StartsWith(rootPrefix, StringComparison.OrdinalIgnoreCase))
                    {
                        if (IsImage(normalized) && File.Exists(normalized)) return normalized;
                        if (String.IsNullOrEmpty(System.IO.Path.GetExtension(normalized)))
                        {
                            foreach (var extension in ImageExtensions)
                                if (File.Exists(normalized + extension)) return normalized + extension;
                        }
                        var directory = System.IO.Path.GetDirectoryName(normalized);
                        if (Directory.Exists(directory))
                        {
                            string family = JacketFamily(normalized);
                            var related = Directory.GetFiles(directory).Where(p => IsImage(p) &&
                                JacketFamily(p).Equals(family, StringComparison.OrdinalIgnoreCase))
                                .OrderByDescending(p => System.IO.Path.GetFileNameWithoutExtension(p).EndsWith("_b",
                                    StringComparison.OrdinalIgnoreCase))
                                .ThenBy(p => p, StringComparer.OrdinalIgnoreCase).FirstOrDefault();
                            if (related != null) return related;
                        }
                    }
                    if (source.FullName.Equals(root.FullName, StringComparison.OrdinalIgnoreCase)) break;
                }
            }

            var named = images.FirstOrDefault(f => IsCoverName(f.Name));
            if (named != null) return named.FullName;
            if (images.Length == 1) return images[0].FullName;
            if (folder.Parent != null && !folder.FullName.Equals(root.FullName, StringComparison.OrdinalIgnoreCase))
            {
                var parent = folder.Parent.GetFiles().FirstOrDefault(f => IsImage(f.Name) && IsCoverName(f.Name));
                if (parent != null) return parent.FullName;
            }
            return null;
        }

        private static bool IsCoverName(string path)
        {
            string family = JacketFamily(path);
            return family.StartsWith("jk_", StringComparison.OrdinalIgnoreCase) ||
                CoverNames.Any(name => family.Equals(name, StringComparison.OrdinalIgnoreCase) ||
                    family.StartsWith(name + "_", StringComparison.OrdinalIgnoreCase));
        }

        private static string JacketFamily(string path)
        {
            return JacketSuffix.Replace(System.IO.Path.GetFileNameWithoutExtension(path), "");
        }

        private static Chart Read(FileInfo file)
        {
            if (VoxReader.IsVox(file.Extension)) return new VoxReader().Read(file);
            var json = new JavaScriptSerializer { MaxJsonLength = 32 * 1024 * 1024 };
            if (file.Length > json.MaxJsonLength) throw new FormatException("铺面文件超过 32 MB");
            string text = KshReader.IsKsh(file.Extension) ? KshReader.Read(file) :
                File.ReadAllText(file.FullName, new UTF8Encoding(false, true));
            var data = json.DeserializeObject(text) as Map;
            var meta = Field(data, "meta") as Map;
            if (meta == null) throw new FormatException("缺少歌曲信息");
            var version = Field(data, "format_version");
            if (version != null && Number(version, -1) != 1) throw new FormatException("此 KSON 格式版本暂未支持");

            var rawDifficulty = Field(meta, "difficulty");
            string difficulty = rawDifficulty as string;
            int rank = (int)Number(rawDifficulty, 3, 20);
            string[] labels = { "NOVICE", "ADVANCED", "EXHAUST", "MAXIMUM" };
            if (String.IsNullOrWhiteSpace(difficulty))
                difficulty = rank >= 0 && rank < labels.Length ? labels[rank] : "难度 " + rank;
            else
                difficulty = difficulty.Trim().ToUpperInvariant();

            var chart = new Chart
            {
                Path = file.FullName, Title = StringField(meta, "title", file.Directory.Name),
                Artist = StringField(meta, "artist", ""), Author = StringField(meta, "chart_author", ""),
                Jacket = StringField(meta, "jacket_filename", ""),
                Difficulty = difficulty, DifficultyOrder = rank, Level = Number(Field(meta, "level"), 0, 1000),
                BpmText = StringField(meta, "disp_bpm", "")
            };
            if (KshReader.IsKsh(file.Extension)) chart.Level = KshReader.ReadLevel(file, chart.Level);
            chart.AudioReference = StringField(Field(Field(data, "audio") as Map, "bgm") as Map, "filename", "");

            var beat = Field(data, "beat") as Map;
            foreach (var item in List(Field(beat, "bpm")))
            {
                var pair = List(item);
                if (pair.Length < 2) throw new FormatException("BPM 数据不完整");
                chart.Bpms.Add(new BpmChange { Pulse = Pulse(pair[0]), Bpm = Positive(pair[1], "BPM") });
            }
            chart.Bpms.Sort((a, b) => a.Pulse.CompareTo(b.Pulse));
            if (chart.BpmText.Length == 0 && chart.Bpms.Count > 0)
            {
                double min = chart.Bpms.Min(b => b.Bpm), max = chart.Bpms.Max(b => b.Bpm);
                chart.BpmText = LevelText(min) + (min == max ? "" : "–" + LevelText(max));
            }

            var notes = Field(data, "note") as Map;
            double end = 0;
            ReadButtons(chart, Field(notes, "bt"), false, ref end);
            ReadButtons(chart, Field(notes, "fx"), true, ref end);
            ReadLasers(chart, Field(notes, "laser"), ref end);
            if (chart.Bpms.Count != 0) end = Math.Max(end, chart.Bpms.Last().Pulse + 1);
            ReadMeasures(chart, Field(beat, "time_sig"), end);
            return chart;
        }

        private static void ReadButtons(Chart chart, object raw, bool fx, ref double end)
        {
            var lanes = List(raw);
            for (int lane = 0; lane < lanes.Length && lane < (fx ? 2 : 4); lane++)
            {
                foreach (var value in List(lanes[lane]))
                {
                    var pair = value as object[];
                    if (pair != null && pair.Length != 2) throw new FormatException("键位数据不完整");
                    double y = Pulse(pair == null ? value : pair[0]);
                    double length = pair == null ? 0 : Pulse(pair[1]);
                    chart.Buttons.Add(new ButtonNote { Pulse = y, Length = length, Lane = lane, Fx = fx });
                    end = Math.Max(end, y + Math.Max(1, length));
                }
            }
        }

        private static void ReadLasers(Chart chart, object raw, ref double end)
        {
            var lanes = List(raw);
            for (int side = 0; side < lanes.Length && side < 2; side++)
            {
                foreach (var item in List(lanes[side]))
                {
                    var pair = List(item);
                    if (pair.Length < 2) throw new FormatException("激光段数据不完整");
                    double start = Pulse(pair[0]);
                    var section = new LaserSection { Side = side, Wide = pair.Length > 2 && Number(pair[2], 1) == 2 };
                    foreach (var rawPoint in List(pair[1]))
                    {
                        var point = List(rawPoint);
                        if (point.Length < 2) throw new FormatException("激光点数据不完整");
                        double y = start + Pulse(point[0]);
                        var values = List(point[1]);
                        double before = Unit(values.Length == 0 ? point[1] : values[0]);
                        double after = values.Length > 1 ? Unit(values[1]) : before;
                        var curve = point.Length > 2 ? List(point[2]) : new object[0];
                        section.Points.Add(new LaserPoint { Pulse = y, Before = before, After = after,
                            CurveX = curve.Length > 1 ? Unit(curve[0]) : 0, CurveY = curve.Length > 1 ? Unit(curve[1]) : 0 });
                        end = Math.Max(end, y + (before != after || section.Points.Count == 1 ? 1 : 0));
                    }
                    if (section.Points.Count != 0) chart.Lasers.Add(section);
                }
            }
        }

        private static void ReadMeasures(Chart chart, object raw, double end)
        {
            var signatures = new Dictionary<int, double[]>();
            int lastChange = 0;
            foreach (var item in List(raw))
            {
                var pair = List(item);
                if (pair.Length < 2 || List(pair[1]).Length != 2) throw new FormatException("拍号数据不完整");
                int index = (int)Pulse(pair[0]);
                var signature = List(pair[1]);
                signatures[index] = new[] { Positive(signature[0], "拍号"), Positive(signature[1], "拍号") };
                lastChange = Math.Max(lastChange, index);
            }
            double y = 0, count = 4, unit = 240;
            for (int i = 0; y < end || i <= lastChange; i++)
            {
                if (i >= 20000) throw new FormatException("铺面超过 20,000 小节");
                double[] signature;
                if (signatures.TryGetValue(i, out signature))
                {
                    count = signature[0];
                    unit = 960 / signature[1];
                }
                double next = y + count * unit;
                chart.Measures.Add(new Measure { Start = y, End = next, Beat = unit });
                y = next;
            }
        }

        private static object Field(Map map, string key)
        {
            object value;
            return map != null && map.TryGetValue(key, out value) ? value : null;
        }

        private static string StringField(Map map, string key, string fallback)
        {
            string value = Field(map, key) as string;
            return String.IsNullOrWhiteSpace(value) ? fallback : value.Trim();
        }

        private static object[] List(object data) { return data as object[] ?? new object[0]; }

        private static double Number(object raw, double fallback, double max = Double.MaxValue)
        {
            double value;
            return raw != null && Double.TryParse(Convert.ToString(raw, CultureInfo.InvariantCulture),
                NumberStyles.Float, CultureInfo.InvariantCulture, out value) && value >= 0 && value <= max ? value : fallback;
        }

        private static double Pulse(object raw)
        {
            double value = Number(raw, -1, Int32.MaxValue);
            if (value < 0 || value != Math.Floor(value)) throw new FormatException("存在无效的铺面位置");
            return value;
        }

        private static double Positive(object raw, string label)
        {
            double value = Number(raw, 0, 10000);
            if (value <= 0) throw new FormatException(label + "数值无效");
            return value;
        }

        private static double Unit(object raw)
        {
            double value = Number(raw, -1, 1);
            if (value < 0) throw new FormatException("激光坐标超出范围");
            return value;
        }
    }
}
