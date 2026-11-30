using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using Forms = System.Windows.Forms;

namespace ChartPreview
{
    internal sealed class ManagementSong
    {
        public string title { get; set; }
        public string artist { get; set; }
        public string collection { get; set; }
        public string jacket { get; set; }
        public string[] charts { get; set; }
        public Dictionary<string,string> chart_jackets { get; set; }
        public static ManagementSong FromSong(Song song)
        {
            return new ManagementSong { title = song.Title, artist = song.Artist, collection = song.CollectionPath,
                jacket = song.Jacket, charts = song.Charts.Select(c => c.Path).ToArray(),
                chart_jackets = song.Charts.ToDictionary(c => c.Path, c => c.Jacket, StringComparer.OrdinalIgnoreCase) };
        }
    }

    internal sealed class ManagementRequest
    {
        public string action { get; set; }
        public string operation { get; set; }
        public string kind { get; set; }
        public string source { get; set; }
        public string destination { get; set; }
        public string name { get; set; }
        public ScanPath[] scan_paths { get; set; }
        public ManagementSong[] selected_songs { get; set; }
        public ManagementSong[] songs { get; set; }
        public string[] mod_collections { get; set; }
        public string current_chart { get; set; }
        public string operation_id { get; set; }
        public string token { get; set; }
    }

    internal sealed class ManagementResult
    {
        public string operation_id { get; set; }
        public string token { get; set; }
        public string title { get; set; }
        public string[] details { get; set; }
        public string[] warnings { get; set; }
        public ScanPath[] paths { get; set; }
        public string selected_chart { get; set; }
        public string message { get; set; }
        public string error { get; set; }
    }

    internal sealed class ManagementJournal
    {
        public string status { get; set; }
        public string operation { get; set; }
        public string undone_by { get; set; }
        public string title { get; set; }
        public double timestamp { get; set; }
    }

    internal static class LibraryManagement
    {
        public static bool CanUndo { get; private set; }
        public static string UndoTitle { get; private set; }
        public static void RefreshUndo()
        {
            CanUndo = false; UndoTitle = null;
            string folder = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "曲库管理记录");
            if (!Directory.Exists(folder)) return;
            try
            {
                var entries = new List<ManagementJournal>();
                var json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
                foreach (string child in Directory.GetDirectories(folder))
                {
                    string file = Path.Combine(child, "operation.json");
                    if (!File.Exists(file)) continue;
                    try
                    {
                        var item = json.Deserialize<ManagementJournal>(File.ReadAllText(file, Encoding.UTF8));
                        if (item != null && item.status == "complete" && item.operation != "undo" && item.undone_by == null) entries.Add(item);
                    }
                    catch (IOException) { }
                    catch (ArgumentException) { }
                    catch (InvalidOperationException) { }
                }
                var latest = entries.OrderByDescending(item => item.timestamp).FirstOrDefault();
                CanUndo = latest != null; UndoTitle = latest == null ? null : latest.title;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        public static async Task<ManagementResult> Run(ManagementRequest request)
        {
            string directory = AppDomain.CurrentDomain.BaseDirectory;
            if (!File.Exists(Path.Combine(directory, "LibraryManager.py"))) throw new FileNotFoundException("缺少曲库管理组件 LibraryManager.py，请保留完整工作文件。");
            var json = new JavaScriptSerializer { MaxJsonLength = Int32.MaxValue };
            var settings = new ProcessStartInfo("python.exe", "-X utf8 -B LibraryManager.py")
            {
                WorkingDirectory = directory, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            using (var process = Process.Start(settings))
            {
                var output = process.StandardOutput.ReadToEndAsync();
                var errors = process.StandardError.ReadToEndAsync();
                byte[] data = Encoding.UTF8.GetBytes(json.Serialize(request));
                try { await process.StandardInput.BaseStream.WriteAsync(data, 0, data.Length); }
                finally { process.StandardInput.Close(); }
                await Task.Run(() => process.WaitForExit());
                string text = (await output).Trim(), diagnostic = (await errors).Trim();
                if (diagnostic.Length > 0) RunLog.Warn("曲库管理诊断" + Environment.NewLine + diagnostic);
                var result = text.Length == 0 ? null : json.Deserialize<ManagementResult>(text);
                if (process.ExitCode != 0 || result == null || !String.IsNullOrEmpty(result.error))
                    throw new InvalidOperationException(result != null && !String.IsNullOrEmpty(result.error) ? result.error : "曲库管理组件未完成操作，请查看运行日志。");
                return result;
            }
        }
    }

    internal sealed class FolderChoice
    {
        public string Name { get; set; }
        public string Folder { get; set; }
    }

    internal static class ManagementDialogs
    {
        private static Window Shell(Window owner, string title, double width, double height)
        {
            return new Window { Owner = owner, Title = title, Width = width, Height = height, MinWidth = Math.Min(width, 540),
                MinHeight = Math.Min(height, 240), WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false,
                Background = owner.Background, Foreground = owner.Foreground, Resources = owner.Resources,
                FontFamily = owner.FontFamily, FontSize = 13, UseLayoutRounding = true };
        }

        public static string Destination(Window owner, string source, string kind, IEnumerable<string> options)
        {
            var window = Shell(owner, kind == "vox" ? "选择目标 Mod 分类" : "选择目标 KSM 分类", 780, 430);
            var layout = new DockPanel { Margin = new Thickness(18) };
            var hint = new TextBlock { Text = kind == "vox" ? "选择一个具体 Mod 或空文件夹。编号冲突会在执行前列出新的歌曲编号。" :
                "选择目标曲库；也可选择新的文件夹并自动加入扫描路径。", TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0,0,0,12) };
            DockPanel.SetDock(hint,Dock.Top); layout.Children.Add(hint);
            var actions = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0,12,0,0) };
            var browse = new Button { Content = "选择文件夹…", Padding = new Thickness(12,6,12,6) };
            var accept = new Button { Content = "选择此分类", Padding = browse.Padding, Margin = new Thickness(8,0,0,0), IsDefault = true, IsEnabled = false };
            var cancel = new Button { Content = "取消", Padding = browse.Padding, Margin = accept.Margin, IsCancel = true };
            actions.Children.Add(browse); actions.Children.Add(accept); actions.Children.Add(cancel);
            DockPanel.SetDock(actions,Dock.Bottom); layout.Children.Add(actions);
            var list = new ListBox { Background = new SolidColorBrush(Color.FromRgb(20,31,44)), Foreground = owner.Foreground,
                BorderBrush = new SolidColorBrush(Color.FromRgb(49,68,88)), Padding = new Thickness(5) };
            var choices = options.Where(Directory.Exists).Where(path => !SamePath(path,source)).Distinct(StringComparer.OrdinalIgnoreCase)
                .Select(path => new FolderChoice { Name = new DirectoryInfo(path).Name, Folder = path }).OrderBy(item => item.Name).ToList();
            list.ItemsSource = choices;
            list.ItemTemplate = (DataTemplate)XamlReader.Parse("<DataTemplate xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation'><StackPanel Margin='5,7'><TextBlock Text='{Binding Name}' FontWeight='SemiBold'/><TextBlock Text='{Binding Folder}' FontSize='11' Foreground='#9DAEC2' Margin='0,4,0,0' TextWrapping='Wrap'/></StackPanel></DataTemplate>");
            list.SelectionChanged += (s,e) => accept.IsEnabled = list.SelectedItem != null;
            string result = null;
            accept.Click += (s,e) => { result = ((FolderChoice)list.SelectedItem).Folder; window.DialogResult = true; };
            browse.Click += (s,e) =>
            {
                using (var dialog = new Forms.FolderBrowserDialog())
                {
                    dialog.Description = kind == "vox" ? "选择目标 Mod 或空文件夹" : "选择目标 KSM 曲库文件夹";
                    dialog.ShowNewFolderButton = true;
                    if (dialog.ShowDialog(new NativeOwner(new WindowInteropHelper(window).Handle)) != Forms.DialogResult.OK) return;
                    if (SamePath(dialog.SelectedPath,source)) return;
                    result = dialog.SelectedPath; window.DialogResult = true;
                }
            };
            layout.Children.Add(list); window.Content = layout;
            return window.ShowDialog() == true ? result : null;
        }

        public static bool SamePath(string a,string b)
        {
            return String.Equals(Path.GetFullPath(a).TrimEnd('\\'),Path.GetFullPath(b).TrimEnd('\\'),StringComparison.OrdinalIgnoreCase);
        }

        public static string NewName(Window owner, string previous)
        {
            var window = Shell(owner,"重命名分类文件夹",600,240);
            var panel = new StackPanel { Margin = new Thickness(18) };
            panel.Children.Add(new TextBlock { Text = "分类名称会同步修改实际文件夹名称和扫描路径。", Margin = new Thickness(0,0,0,12) });
            var input = new TextBox { Text = previous, Padding = new Thickness(8), Background = new SolidColorBrush(Color.FromRgb(20,31,44)), Foreground = owner.Foreground };
            panel.Children.Add(input);
            var actions = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0,16,0,0) };
            var accept = new Button { Content = "查看改名预览", IsDefault = true };
            var cancel = new Button { Content = "取消", IsCancel = true, Margin = new Thickness(8,0,0,0) };
            accept.Click += (s,e) => { if (!String.IsNullOrWhiteSpace(input.Text)) window.DialogResult = true; };
            actions.Children.Add(accept);actions.Children.Add(cancel);panel.Children.Add(actions);window.Content = panel;
            window.Loaded += (s,e) => { input.Focus(); input.SelectAll(); };
            return window.ShowDialog() == true ? input.Text.Trim() : null;
        }

        public static Window Review(Window owner, ManagementResult plan)
        {
            var window = Shell(owner,plan.title + " · 操作预览",800,520);
            var layout = new DockPanel { Margin = new Thickness(18) };
            var title = new TextBlock { Text = "以下操作会同步修改实际文件和歌曲数据库。", FontSize = 16, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0,0,0,12) };
            DockPanel.SetDock(title,Dock.Top);layout.Children.Add(title);
            var actions = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0,14,0,0) };
            var confirm = new Button { Content = "执行" + plan.title, Padding = new Thickness(16,7,16,7) };
            var cancel = new Button { Content = "取消", IsCancel = true, IsDefault = true, Margin = new Thickness(8,0,0,0), Padding = confirm.Padding };
            confirm.Click += (s,e) => window.DialogResult = true;
            actions.Children.Add(confirm);actions.Children.Add(cancel);DockPanel.SetDock(actions,Dock.Bottom);layout.Children.Add(actions);
            layout.Children.Add(new TextBox { Text = String.Join(Environment.NewLine + Environment.NewLine,(plan.details ?? new string[0]).Concat(plan.warnings ?? new string[0])),
                IsReadOnly = true, TextWrapping = TextWrapping.Wrap, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                Background = new SolidColorBrush(Color.FromRgb(20,31,44)), Foreground = owner.Foreground,
                BorderBrush = new SolidColorBrush(Color.FromRgb(49,68,88)), Padding = new Thickness(12) });
            window.Content = layout; return window;
        }

        private sealed class NativeOwner : Forms.IWin32Window
        {
            public IntPtr Handle { get; private set; }
            public NativeOwner(IntPtr value) { Handle = value; }
        }
    }

    internal sealed partial class PreviewWindow
    {
        private bool managing;
        private string preferredChartPath;
        private Button undoManagement;
        private LibraryNode contextNode;
        private void InitializeManagement()
        {
            undoManagement = Find<Button>("UndoManagement");
            LibraryManagement.RefreshUndo();
            undoManagement.Click += async (s,e) => await ManageLibrary("undo",null);
            songs.ContextMenu = new ContextMenu();
            songs.PreviewMouseRightButtonDown += (s,e) =>
            {
                var item = TreeItemFrom(e.OriginalSource as DependencyObject);
                contextNode = item == null ? null : item.DataContext as LibraryNode;
                if (item != null) item.IsSelected = true;
            };
            songs.ContextMenuOpening += (s,e) =>
            {
                if (scanning || exporting || managing) { e.Handled = true; return; }
                if (e.CursorLeft < 0 && e.CursorTop < 0) contextNode = songs.SelectedItem as LibraryNode;
                BuildManagementMenu(contextNode);
                if (songs.ContextMenu.Items.Count == 0) e.Handled = true;
            };
        }

        private static TreeViewItem TreeItemFrom(DependencyObject target)
        {
            while (target != null && !(target is TreeViewItem))
            {
                var content = target as FrameworkContentElement;
                target = content != null ? content.Parent : VisualTreeHelper.GetParent(target);
            }
            return target as TreeViewItem;
        }

        private void BuildManagementMenu(LibraryNode node)
        {
            songs.ContextMenu.Items.Clear();
            if (node == null) return;
            if (node.IsSong)
            {
                AddManagementItem("移动到其他分类…","move_song",node);
                AddManagementItem("删除歌曲及文件…","delete_song",node);
            }
            else if (node.Folder != null)
            {
                AddManagementItem("重命名分类文件夹…","rename_collection",node);
                AddManagementItem("合并到其他分类…","merge_collection",node);
                AddManagementItem("删除分类及文件…","delete_collection",node);
            }
            if (node.Folder != null)
            {
                songs.ContextMenu.Items.Add(new Separator());
                var openFolder = new MenuItem { Header = "打开所在文件夹" };
                openFolder.Click += (s,e) =>
                {
                    string folder = node.Song == null ? node.Folder : Path.GetDirectoryName(node.Song.Charts[0].Path);
                    if (Directory.Exists(folder)) Process.Start(new ProcessStartInfo(folder) { UseShellExecute = true });
                };
                songs.ContextMenu.Items.Add(openFolder);
            }
            var paths = new MenuItem { Header = "管理扫描路径…" };
            paths.Click += async (s,e) => await ChooseFolder(); songs.ContextMenu.Items.Add(paths);
        }

        private void AddManagementItem(string label,string operation,LibraryNode node)
        {
            var item = new MenuItem { Header = label };
            item.Click += async (s,e) => await ManageLibrary(operation,node);songs.ContextMenu.Items.Add(item);
        }

        private void UpdateManagementActions(bool ready)
        {
            undoManagement.IsEnabled = ready && LibraryManagement.CanUndo;
            undoManagement.ToolTip = LibraryManagement.CanUndo ? "撤销上次的“" + LibraryManagement.UndoTitle + "”文件管理操作" : "暂无可撤销的文件管理操作";
        }

        private ManagementRequest ManagementRequestFor(string operation,LibraryNode node,string destination,string name)
        {
            string source = node == null ? null : node.Song == null ? node.Folder : node.Song.CollectionPath;
            var selected = node == null ? new Song[0] : node.Song != null ? new[] { node.Song } :
                scan.Songs.Where(song => ManagementDialogs.SamePath(song.CollectionPath,source)).ToArray();
            return new ManagementRequest { action = "plan", operation = operation, kind = node == null ? null :
                (node.IsSong ? node.Song.CanConvert ? "ksm" : "vox" : node.Key.StartsWith("vox",StringComparison.Ordinal) ? "vox" : "ksm"),
                source = source, destination = destination, name = name, scan_paths = configuredPaths.Select(p => p.Copy()).ToArray(),
                selected_songs = selected.Select(ManagementSong.FromSong).ToArray(),
                songs = scan == null ? new ManagementSong[0] : scan.Songs.Select(ManagementSong.FromSong).ToArray(),
                mod_collections = libraryNodes.Where(root => root.Key == "vox").SelectMany(root => root.Children).Select(group => group.Folder).ToArray(),
                current_chart = selectedChart == null ? null : selectedChart.Path };
        }

        private async Task ManageLibrary(string operation,LibraryNode node)
        {
            if (scanning || exporting || managing || (node == null && operation != "undo")) return;
            var request = ManagementRequestFor(operation,node,null,null);
            if (operation == "move_song" || operation == "merge_collection")
            {
                var options = libraryNodes.Where(root => root.Key == (request.kind == "vox" ? "vox" : "ksm"))
                    .SelectMany(root => root.Children).Select(group => group.Folder)
                    .Concat(configuredPaths.Where(path => path.Enabled && path.Kind == (request.kind == "vox" ? "mod" : "ksm") &&
                        (request.kind != "vox" || LibraryPaths.IsModFolder(path.Path))).Select(path => path.Path));
                request.destination = ManagementDialogs.Destination(Window,request.source,request.kind,options);
                if (request.destination == null) return;
            }
            if (operation == "rename_collection")
            {
                request.name = ManagementDialogs.NewName(Window,node.Name);
                if (request.name == null) return;
            }
            managing = true;UpdateActions();
            try
            {
                status.Text = "正在检查文件、资源引用和歌曲数据库…";
                var plan = await LibraryManagement.Run(request);
                RunLog.Info("曲库管理预览 · " + plan.title + " · " + String.Join(" | ",plan.details));
                if (ManagementDialogs.Review(Window,plan).ShowDialog() != true) { status.Text = "已取消文件管理操作"; return; }
                request.action = "apply";request.operation_id = plan.operation_id;request.token = plan.token;
                status.Text = "正在" + plan.title + "，请稍候…";
                var result = await LibraryManagement.Run(request);
                RunLog.Info("曲库管理完成 · " + result.title + " · 操作编号 " + result.operation_id);
                LibraryManagement.RefreshUndo();
                preferredChartPath = result.selected_chart;
                managing = false;
                await LoadPaths(result.paths ?? LibraryPaths.Read().ToArray(),false);
                status.Text = result.message + "   ·   " + status.Text;
            }
            catch (Exception error)
            {
                RunLog.Error("曲库管理失败 · " + operation,error);status.Text = "管理操作未完成 · " + error.Message;
                MessageBox.Show(Window,error.Message,"曲库管理",MessageBoxButton.OK,MessageBoxImage.Information);
            }
            finally { managing = false;UpdateActions(); }
        }
    }
}
