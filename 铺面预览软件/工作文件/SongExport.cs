using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace ChartPreview
{
    internal sealed class DuplicateSong
    {
        public string title { get; set; }
        public string artist { get; set; }
        public int[] ids { get; set; }
    }

    internal sealed class ExportResult
    {
        public string path { get; set; }
        public int charts { get; set; }
        public int warnings { get; set; }
        public int songs { get; set; }
        public int progress { get; set; }
        public int total { get; set; }
        public string title { get; set; }
        public string token { get; set; }
        public string error { get; set; }
        public string error_code { get; set; }
        public int next_id { get; set; }
        public int skipped { get; set; }
        public int added { get; set; }
        public int replaced { get; set; }
        public int replace_count { get; set; }
        public int[] replace_ids { get; set; }
        public string replace_token { get; set; }
        public string replace_error { get; set; }
        public DuplicateSong[] duplicates { get; set; }
        public OccupiedSongId[] occupied { get; set; }
        public string id_token { get; set; }
        public int max_id { get; set; }
        public int planned_songs { get; set; }
        public string merge_token { get; set; }
        public string merge_summary { get; set; }
    }

    internal static class SongExport
    {
        private static object SongData(Song song)
        {
            if (!song.CanConvert) throw new InvalidOperationException("VOX 是已转换铺面，可直接预览，无需再次转铺。");
            return new
            {
                title = song.Title,
                base_title = song.BaseTitle,
                artist = song.Artist,
                root = song.SourceRoot,
                jacket = song.Jacket,
                charts = song.Charts.Select(chart => new { path = chart.Path, jacket = chart.Jacket, root = chart.SourceRoot ?? song.SourceRoot }).ToArray()
            };
        }

        public static Task<ExportResult> Run(string directory, Song song)
        {
            return RunCore(directory, new { root = song.SourceRoot ?? directory, song = SongData(song) }, null);
        }

        public static Task<ExportResult> PlanBatch(string directory, string target, IEnumerable<Song> selected)
        {
            return PlanNumbers(directory, target, selected, SongNumberPreferences.Read().ManualReservedText);
        }

        public static Task<ExportResult> PlanNumbers(string directory, string target, IEnumerable<Song> selected, string reserved)
        {
            return RunCore(directory, new { action = "plan", root = directory, target, songs = selected.Select(SongData).ToArray(), manual_reserved_text = reserved }, null);
        }

        public static Task<ExportResult> RunWithNumbers(string directory, Song song, ExportResult plan, SongNumberSelection selection)
        {
            return RunCore(directory, new { root = song.SourceRoot ?? directory, song = SongData(song), token = plan.token,
                start_id = selection.StartId, id_token = plan.id_token, merge_token = plan.merge_token, manual_reserved_text = selection.ManualReservedText }, null);
        }

        public static Task<ExportResult> RunBatchWithNumbers(string directory, ExportResult plan, IEnumerable<Song> selected,
            IEnumerable<string> scanIssues, string duplicatePolicy, SongNumberSelection selection, Action<ExportResult> onProgress)
        {
            return RunCore(directory, new {
                root = directory, target = plan.path, token = plan.token, songs = selected.Select(SongData).ToArray(),
                scan_issues = scanIssues.ToArray(), duplicate_policy = duplicatePolicy,
                replace_token = plan.replace_token,
                start_id = selection.StartId, id_token = plan.id_token, merge_token = plan.merge_token, manual_reserved_text = selection.ManualReservedText
            }, onProgress);
        }

        public static Task<ExportResult> RunBatch(string directory, ExportResult plan, IEnumerable<Song> selected,
            IEnumerable<string> scanIssues, string duplicatePolicy, Action<ExportResult> onProgress)
        {
            return RunCore(directory, new
            {
                root = directory, target = plan.path, token = plan.token, songs = selected.Select(SongData).ToArray(),
                merge_token = plan.merge_token,
                replace_token = plan.replace_token,
                scan_issues = scanIssues.ToArray(), duplicate_policy = duplicatePolicy
            }, onProgress);
        }

        private static async Task<ExportResult> RunCore(string directory, object payload, Action<ExportResult> onProgress)
        {
            string appDirectory = AppDomain.CurrentDomain.BaseDirectory;
            if (!File.Exists(Path.Combine(appDirectory, "ExportSong.py")))
                throw new FileNotFoundException("找不到转铺脚本 ExportSong.py。请将完整的工作文件放在一起。");
            var json = new JavaScriptSerializer { MaxJsonLength = Int32.MaxValue };
            var requestData = json.Deserialize<Dictionary<string, object>>(json.Serialize(payload));
            var games = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var path in LibraryPaths.Read().Where(p => p.Enabled && p.Kind == "mod"))
            {
                for (var folder = new DirectoryInfo(path.Path); folder != null; folder = folder.Parent)
                {
                    if (File.Exists(Path.Combine(folder.FullName, "modules", "soundvoltex.dll")) &&
                        File.Exists(Path.Combine(folder.FullName, "data", "others", "music_db.xml")))
                    {
                        games.Add(folder.FullName);
                        break;
                    }
                }
            }
            requestData["game_roots"] = games.ToArray();
            requestData["scan_roots"] = LibraryPaths.Read().Where(p => p.Enabled).Select(p => new { path = p.Path, kind = p.Kind }).ToArray();
            if (!requestData.ContainsKey("manual_reserved_text")) requestData["manual_reserved_text"] = SongNumberPreferences.Read().ManualReservedText;
            requestData["camera_options"] = CameraPreferences.Read().ToRequest();
            RunLog.Info("转铺镜头设置 · " + json.Serialize(requestData["camera_options"]));
            byte[] request = Encoding.UTF8.GetBytes(json.Serialize(requestData));
            var start = new ProcessStartInfo("python.exe", "-X utf8 -B ExportSong.py --diagnostics")
            {
                WorkingDirectory = appDirectory,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            using (var process = new Process { StartInfo = start })
            {
                try { process.Start(); }
                catch (Win32Exception e)
                {
                    throw new InvalidOperationException("找不到 Python。转铺使用本项目现有转换工具和 Python。", e);
                }
                var errorTask = process.StandardError.ReadToEndAsync();
                try { await process.StandardInput.BaseStream.WriteAsync(request, 0, request.Length); }
                catch (IOException e) { RunLog.Error("向转铺组件发送请求失败", e); }
                finally { process.StandardInput.Close(); }
                ExportResult result = null;
                string line;
                while ((line = await process.StandardOutput.ReadLineAsync()) != null)
                {
                    var message = json.Deserialize<ExportResult>(line);
                    if (message.progress > 0)
                    {
                        RunLog.Info("批量转铺进度 · " + message.progress + " / " + message.total + " · " + message.title);
                        if (onProgress != null) onProgress(message);
                    }
                    else
                        result = message;
                }
                string errors = (await errorTask).Trim();
                await Task.Run(() => process.WaitForExit());
                RunLog.Info("转铺组件退出 · 退出码 " + process.ExitCode);
                if (errors.Length > 0) RunLog.Warn("转铺组件诊断输出" + Environment.NewLine + errors);
                if (process.ExitCode != 0)
                {
                    string message = result == null ? null : result.error;
                    if (String.IsNullOrWhiteSpace(message))
                        message = errors.Length == 0 ? "转换工具退出，未生成完整转铺文件夹。" : errors;
                    if (result != null && result.error_code == "id_conflict") throw new SongNumberConflictException(message);
                    throw new InvalidOperationException(message);
                }
                if (result == null || String.IsNullOrEmpty(result.path))
                    throw new InvalidOperationException("转换工具未返回输出位置：" + directory);
                return result;
            }
        }
    }
}
