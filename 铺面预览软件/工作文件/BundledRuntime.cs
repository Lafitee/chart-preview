using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace ChartPreview
{
    internal static class AppPaths
    {
        public static readonly string DataDirectory = FindDataDirectory();
        private static string FindDataDirectory()
        {
            using (var process = Process.GetCurrentProcess())
                return Path.GetDirectoryName(process.MainModule.FileName);
        }
    }

    internal sealed class RuntimeFile
    {
        public string path { get; set; }
        public long bytes { get; set; }
        public string sha256 { get; set; }
    }

    internal sealed class RuntimeManifest
    {
        public int version { get; set; }
        public string bundle_sha256 { get; set; }
        public RuntimeFile[] files { get; set; }
    }

    internal static class BundledRuntime
    {
        private static readonly object Sync = new object();
        private static string readyDirectory;
        private const string ManifestResource = "ChartPreview.RuntimeManifest.json";
        private const string BundleResource = "ChartPreview.Runtime.zip";

        public static string ComponentDirectory
        { get { return Path.Combine(Ensure(), "铺面预览软件", "工作文件"); } }

        public static string KshExecutable
        { get { return Path.Combine(ComponentDirectory, "ksh2kson.exe"); } }

        private static string FilePath(string root, string relative)
        {
            if (String.IsNullOrWhiteSpace(relative) || Path.IsPathRooted(relative) || relative.Contains(":") ||
                relative.Split('/', '\\').Any(part => part == ".." || part == "." || part.Length == 0))
                throw new InvalidDataException("内置组件路径无效。");
            string full = Path.GetFullPath(Path.Combine(root, relative.Replace('/', Path.DirectorySeparatorChar)));
            if (!full.StartsWith(root.TrimEnd('\\', '/') + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("内置组件路径超出缓存目录。");
            return full;
        }

        private static void RejectLinks(string path)
        {
            for (var part = new DirectoryInfo(path); part != null; part = part.Parent)
                if (part.Exists && (part.Attributes & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("内置组件缓存不能使用链接目录：" + part.FullName);
        }

        private static string Hash(Stream stream)
        {
            using (var algorithm = SHA256.Create())
                return BitConverter.ToString(algorithm.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
        }

        private static bool Verify(string root, RuntimeManifest manifest)
        {
            if (!Directory.Exists(root)) return false;
            RejectLinks(root);
            foreach (var entry in manifest.files)
            {
                string path = FilePath(root, entry.path);
                if (!File.Exists(path)) return false;
                RejectLinks(Path.GetDirectoryName(path));
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new IOException("内置组件不能使用文件链接。");
                if (new FileInfo(path).Length != entry.bytes) return false;
                using (var stream = File.OpenRead(path))
                    if (!String.Equals(Hash(stream), entry.sha256, StringComparison.Ordinal)) return false;
            }
            return true;
        }

        // Only remove a staging directory that this invocation itself created.
        private static void RemoveStage(string stage, string parent)
        {
            string full = Path.GetFullPath(stage);
            if (!String.Equals(Path.GetDirectoryName(full), parent, StringComparison.OrdinalIgnoreCase) ||
                !Path.GetFileName(full).StartsWith(".extract-", StringComparison.Ordinal))
                throw new IOException("临时组件目录校验失败。");
            RemovePlainTree(full);
        }

        private static void RemovePlainTree(string path)
        {
            if (!Directory.Exists(path)) return;
            RejectLinks(path);
            foreach (string item in Directory.GetFileSystemEntries(path))
            {
                var attributes = File.GetAttributes(item);
                if ((attributes & FileAttributes.ReparsePoint) != 0) throw new IOException("缓存中出现链接，未自动清理。");
                if ((attributes & FileAttributes.Directory) != 0) RemovePlainTree(item);
                else File.Delete(item);
            }
            Directory.Delete(path);
        }

        public static string Ensure()
        {
            lock (Sync)
            {
                if (readyDirectory != null) return readyDirectory;
                var assembly = Assembly.GetExecutingAssembly();
                RuntimeManifest manifest;
                using (var source = assembly.GetManifestResourceStream(ManifestResource))
                {
                    if (source == null) throw new InvalidDataException("此 EXE 缺少内置运行组件，请重新生成完整版本。");
                    using (var reader = new StreamReader(source, Encoding.UTF8))
                        manifest = new JavaScriptSerializer { MaxJsonLength = 8 * 1024 * 1024 }.Deserialize<RuntimeManifest>(reader.ReadToEnd());
                }
                if (manifest == null || manifest.version != 1 || manifest.files == null || manifest.files.Length == 0 ||
                    manifest.bundle_sha256 == null || manifest.bundle_sha256.Length != 64)
                    throw new InvalidDataException("内置组件清单无效。");
                string parent = Environment.GetEnvironmentVariable("CHART_PREVIEW_CACHE_ROOT");
                if (String.IsNullOrWhiteSpace(parent)) parent = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ChartPreview", "Runtime");
                parent = Path.GetFullPath(parent);
                RejectLinks(parent);
                Directory.CreateDirectory(parent);
                string root = Path.Combine(parent, manifest.bundle_sha256.Substring(0, 24));
                bool entered = false;
                using (var mutex = new Mutex(false, @"Local\ChartPreviewRuntime-" + manifest.bundle_sha256.Substring(0, 24)))
                {
                    try
                    {
                        try { entered = mutex.WaitOne(TimeSpan.FromMinutes(3)); }
                        catch (AbandonedMutexException) { entered = true; }
                        if (!entered) throw new TimeoutException("其他软件实例正在准备内置组件，请稍后重试。");
                        string marker = Path.Combine(root, ".ready");
                        if (File.Exists(marker) && File.ReadAllText(marker) == manifest.bundle_sha256 && Verify(root, manifest))
                        {
                            readyDirectory = root;
                            RunLog.Info("复用已校验的内置运行组件 · " + root);
                            return root;
                        }
                        RunLog.Info("正在准备内置运行组件 · " + manifest.files.Length + " 个文件 · " + root);
                        string stage = Path.Combine(parent, ".extract-" + Guid.NewGuid().ToString("N"));
                        Directory.CreateDirectory(stage);
                        try
                        {
                            using (var source = assembly.GetManifestResourceStream(BundleResource))
                            {
                                if (source == null || Hash(source) != manifest.bundle_sha256)
                                    throw new InvalidDataException("内置组件校验失败，请重新复制完整 EXE。");
                                source.Position = 0;
                                using (var archive = new ZipArchive(source, ZipArchiveMode.Read))
                                {
                                    var expected = manifest.files.ToDictionary(entry => entry.path, StringComparer.OrdinalIgnoreCase);
                                    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                                    foreach (var item in archive.Entries)
                                    {
                                        RuntimeFile entry;
                                        if (!expected.TryGetValue(item.FullName, out entry) || !seen.Add(item.FullName) || item.Length != entry.bytes)
                                            throw new InvalidDataException("内置组件内容与清单不一致。");
                                        string destination = FilePath(stage, item.FullName);
                                        Directory.CreateDirectory(Path.GetDirectoryName(destination));
                                        using (var input = item.Open())
                                        using (var output = new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                                            input.CopyTo(output);
                                    }
                                    if (seen.Count != manifest.files.Length) throw new InvalidDataException("内置组件不完整。");
                                }
                            }
                            if (!Verify(stage, manifest)) throw new InvalidDataException("解包后的内置组件校验失败。");
                            File.WriteAllText(Path.Combine(stage, ".ready"), manifest.bundle_sha256, new UTF8Encoding(false));
                            if (Directory.Exists(root))
                            {
                                RejectLinks(root);
                                Directory.Move(root, root + ".invalid-" + Guid.NewGuid().ToString("N"));
                            }
                            Directory.Move(stage, root);
                        }
                        finally
                        {
                            if (Directory.Exists(stage))
                            {
                                try { RemoveStage(stage, parent); }
                                catch (Exception cleanupError) { RunLog.Error("清理内置组件临时文件失败", cleanupError); }
                            }
                        }
                        readyDirectory = root;
                        RunLog.Info("内置运行组件准备完成 · " + root);
                        return root;
                    }
                    finally { if (entered) mutex.ReleaseMutex(); }
                }
            }
        }

        public static ProcessStartInfo Python(string script, bool diagnostics)
        {
            if (script != "ExportSong.py" && script != "LibraryManager.py" && script != "RuntimeCheck.py")
                throw new ArgumentException("无效的内置组件名称。", "script");
            string root = Ensure();
            string component = ComponentDirectory;
            var start = new ProcessStartInfo(Path.Combine(root, "python", "python.exe"),
                "-X utf8 -B \"" + Path.Combine(component, script) + "\"" + (diagnostics ? " --diagnostics" : ""))
            {
                WorkingDirectory = component, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            start.EnvironmentVariables["CHART_PREVIEW_DATA_DIR"] = AppPaths.DataDirectory;
            return start;
        }

        public static bool IsDiagnostic(string[] args)
        { return args.Length == 1 && (args[0] == "--runtime-check" || args[0] == "--backend-export" || args[0] == "--backend-manage"); }

        public static int RunDiagnostic(string argument)
        {
            string script = argument == "--backend-export" ? "ExportSong.py" : argument == "--backend-manage" ? "LibraryManager.py" : "RuntimeCheck.py";
            using (var process = Process.Start(Python(script, script == "ExportSong.py")))
            {
                var input = Task.Run(() =>
                {
                    try { Console.OpenStandardInput().CopyTo(process.StandardInput.BaseStream); }
                    finally { process.StandardInput.Close(); }
                });
                var output = process.StandardOutput.BaseStream.CopyToAsync(Console.OpenStandardOutput());
                var errors = process.StandardError.BaseStream.CopyToAsync(Console.OpenStandardError());
                process.WaitForExit();
                Task.WaitAll(input, output, errors);
                return process.ExitCode;
            }
        }
    }
}
