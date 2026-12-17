using System;
using System.ComponentModel;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media.Imaging;
using System.Windows.Media;
using System.Windows.Controls.Primitives;
using System.Windows.Threading;
using Forms = System.Windows.Forms;

[assembly: AssemblyTitle("KSM to SDVX")]
[assembly: AssemblyProduct("KSM to SDVX")]
[assembly: AssemblyVersion("0.3.2.0")]
[assembly: AssemblyFileVersion("0.3.2.0")]

namespace ChartPreview
{
    internal static class Program
    {
        [STAThread]
        public static void Main(string[] args)
        {
            RunLog.Start();
            if (BundledRuntime.IsDiagnostic(args))
            {
                try { Environment.ExitCode = BundledRuntime.RunDiagnostic(args[0]); }
                catch (Exception error)
                {
                    RunLog.Error("内置组件诊断失败", error);
                    Console.Error.WriteLine(error.Message);
                    Environment.ExitCode = 1;
                }
                return;
            }
            AppDomain.CurrentDomain.UnhandledException += (s, e) =>
            {
                var error = e.ExceptionObject as Exception;
                if (error != null) RunLog.Error("未处理的后台异常", error);
            };
            try
            {
                var app = new Application();
                app.DispatcherUnhandledException += (s, e) => RunLog.Error("未处理的界面异常", e.Exception);
                var controller = new PreviewWindow();
                string folder = args.FirstOrDefault(Directory.Exists);
                RoutedEventHandler loadStartupFolder = null;
                loadStartupFolder = async (s, e) =>
                {
                    controller.Window.Loaded -= loadStartupFolder;
                    if (folder != null)
                        await controller.LoadFolder(folder);
                    else
                        await controller.LoadLastFolder();
                };
                controller.Window.Loaded += loadStartupFolder;
                app.Run(controller.Window);
            }
            catch (Exception e)
            {
                RunLog.Error("软件启动或运行失败", e);
                MessageBox.Show(e.Message, "启动 KSM to SDVX 时遇到问题", MessageBoxButton.OK, MessageBoxImage.Error);
            }
            finally { RunLog.Info("程序退出"); }
        }
    }

    internal static class LastSongFolder
    {
        private static readonly string SettingsPath = Path.Combine(AppPaths.DataDirectory, "上次歌曲路径.txt");

        public static string Read()
        {
            try
            {
                string path = File.ReadAllText(SettingsPath, Encoding.UTF8).TrimEnd('\r', '\n');
                return String.IsNullOrWhiteSpace(path) ? null : path;
            }
            catch (IOException) { return null; }
            catch (UnauthorizedAccessException) { return null; }
            catch (System.Security.SecurityException) { return null; }
        }

        public static bool TrySave(string directory)
        {
            if (String.Equals(Read(), directory, StringComparison.Ordinal)) return true;
            string temporary = SettingsPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(temporary, directory, new UTF8Encoding(false));
                try { File.Move(temporary, SettingsPath); }
                catch (IOException)
                {
                    if (!File.Exists(SettingsPath)) throw;
                    File.Replace(temporary, SettingsPath, null);
                }
                return true;
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
            catch (System.Security.SecurityException) { return false; }
            finally
            {
                try { File.Delete(temporary); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
                catch (System.Security.SecurityException) { }
            }
        }
    }

    internal sealed partial class PreviewWindow
    {
        public readonly Window Window;
        private readonly ChartView chartView = new ChartView();
        private readonly ScrollViewer scroll;
        private readonly TreeView songs;
        private readonly ListBox difficulties, density;
        private readonly Button open, refresh, emptyOpen, previous, next, issueButton, export, openOutput;
        private readonly Button toggleBatch, selectAllBatch, clearBatch, generateBatch, chooseBatchTarget;
        private readonly TextBlock songCount, chartTitle, chartDetails, measureRange, status, emptyTitle, emptyText;
        private readonly TextBlock batchCount, batchTargetPath;
        private readonly Border batchTray;
        private readonly StackPanel empty;
        private readonly Slider position;
        private Chart selectedChart;
        private Song selectedSong;
        private ScanResult scan;
        private List<ScanPath> configuredPaths;
        private List<LibraryNode> libraryNodes = new List<LibraryNode>();
        private string loadedDirectory, outputPath, customBatchTarget;
        private bool scanning, exporting, syncingPosition, batchVisible, updatingBatch;

        public PreviewWindow()
        {
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("MainWindow.xaml"))
                Window = (Window)XamlReader.Load(stream);
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("AppIcon.ico"))
            {
                var icon = new IconBitmapDecoder(stream, BitmapCreateOptions.None, BitmapCacheOption.OnLoad);
                Window.Icon = icon.Frames.OrderByDescending(frame => frame.PixelWidth).First();
            }
            Window.Width = Math.Max(Window.MinWidth, Math.Min(Window.Width, SystemParameters.WorkArea.Width - 24));
            Window.Height = Math.Max(Window.MinHeight, Math.Min(Window.Height, SystemParameters.WorkArea.Height - 24));
            scroll = Find<ScrollViewer>("ChartScroll");
            scroll.Content = chartView;
            songs = Find<TreeView>("Songs");
            difficulties = Find<ListBox>("Difficulties");
            density = Find<ListBox>("Density");
            density.ItemsSource = new[] { 2, 3, 4, 6, 8, 12 };
            density.SelectedItem = 6;
            open = Find<Button>("OpenFolder");
            refresh = Find<Button>("RefreshLibrary");
            emptyOpen = Find<Button>("EmptyOpen");
            previous = Find<Button>("Previous");
            next = Find<Button>("Next");
            issueButton = Find<Button>("IssueButton");
            export = Find<Button>("ExportSong");
            openOutput = Find<Button>("OpenOutput");
            toggleBatch = Find<Button>("ToggleBatch");
            selectAllBatch = Find<Button>("SelectAllBatch");
            clearBatch = Find<Button>("ClearBatch");
            generateBatch = Find<Button>("GenerateBatch");
            chooseBatchTarget = Find<Button>("ChooseBatchTarget");
            batchTray = Find<Border>("BatchTray");
            batchCount = Find<TextBlock>("BatchCount");
            batchTargetPath = Find<TextBlock>("BatchTargetPath");
            songCount = Find<TextBlock>("SongCount");
            chartTitle = Find<TextBlock>("ChartTitle");
            chartDetails = Find<TextBlock>("ChartDetails");
            measureRange = Find<TextBlock>("MeasureRange");
            status = Find<TextBlock>("Status");
            emptyTitle = Find<TextBlock>("EmptyTitle");
            emptyText = Find<TextBlock>("EmptyText");
            empty = Find<StackPanel>("Empty");
            position = Find<Slider>("Position");
            configuredPaths = LibraryPaths.Read();
            InitializeManagement();
            InitializeCameraSettings();

            open.Click += async (s, e) => await ChooseFolder();
            emptyOpen.Click += async (s, e) => await ChooseFolder();
            refresh.Click += async (s, e) => await LoadPaths(configuredPaths, false);
            export.Click += async (s, e) => await ExportSongs(false);
            openOutput.Click += (s, e) => OpenExportFolder();
            toggleBatch.Click += (s, e) => SetBatchVisible(!batchVisible);
            selectAllBatch.Click += (s, e) => SetBatchSelection(true);
            clearBatch.Click += (s, e) => SetBatchSelection(false);
            chooseBatchTarget.Click += (s, e) => PickBatchTarget();
            generateBatch.Click += async (s, e) => await ExportSongs(true);
            issueButton.Click += (s, e) => ShowIssues();
            Window.PreviewKeyDown += async (s, e) =>
            {
                if (e.Key == Key.F5) { e.Handled = true; await LoadPaths(configuredPaths, false); }
                else if (e.Key == Key.O && Keyboard.Modifiers == ModifierKeys.Control)
                { e.Handled = true; await ChooseFolder(); }
            };
            Window.DragOver += (s, e) =>
            {
                e.Effects = !scanning && !exporting && !managing && DroppedFolder(e) != null ? DragDropEffects.Copy : DragDropEffects.None;
                e.Handled = true;
            };
            Window.Drop += async (s, e) =>
            {
                var paths = e.Data.GetData(DataFormats.FileDrop) as string[];
                if (paths == null) return;
                var added = paths.Where(Directory.Exists).Select(path => new ScanPath { Path = path, Kind = LibraryPaths.GuessKind(path) });
                await LoadPaths(configuredPaths.Concat(added), true);
            };
            songs.SelectedItemChanged += (s, e) =>
            {
                var node = e.NewValue as LibraryNode;
                if (node != null && node.Song != null) ShowSong(node.Song);
            };
            songs.PreviewMouseLeftButtonDown += ToggleLibraryFolder;
            songs.AddHandler(ButtonBase.ClickEvent, new RoutedEventHandler(OnCategoryBatchClick));
            difficulties.SelectionChanged += (s, e) => SelectChart();
            difficulties.SizeChanged += (s, e) => { if (e.WidthChanged) FitDifficultyAuthors(); };
            density.SelectionChanged += (s, e) => ShowChart(chartView.FirstVisibleMeasure());
            var equalMeasures = Find<CheckBox>("EqualMeasures");
            equalMeasures.Click += (s, e) => chartView.EqualMeasures = equalMeasures.IsChecked == true;
            scroll.ScrollChanged += (s, e) => UpdateNavigation();
            scroll.PreviewMouseWheel += (s, e) =>
            {
                if (scroll.ScrollableWidth <= 0) return;
                scroll.ScrollToHorizontalOffset(scroll.HorizontalOffset - e.Delta / 120.0 * chartView.Step);
                e.Handled = true;
            };
            position.ValueChanged += (s, e) =>
            {
                if (!syncingPosition) scroll.ScrollToHorizontalOffset(e.NewValue);
            };
            previous.Click += (s, e) => Page(-1);
            next.Click += (s, e) => Page(1);
            UpdateNavigation();
            UpdateActions();
        }

        private T Find<T>(string name) where T : class
        {
            return (T)Window.FindName(name);
        }

        private static string DroppedFolder(DragEventArgs e)
        {
            var paths = e.Data.GetData(DataFormats.FileDrop) as string[];
            return paths == null ? null : paths.FirstOrDefault(Directory.Exists);
        }

        private async Task ChooseFolder()
        {
            if (scanning || exporting || managing) return;
            var dialog = new ScanPathsWindow(Window, configuredPaths);
            if (dialog.Window.ShowDialog() == true) await LoadPaths(dialog.Paths, true);
        }

        public async Task LoadLastFolder()
        {
            await LoadPaths(LibraryPaths.Read(), false);
        }

        public async Task LoadFolder(string directory, bool restored = false)
        {
            var entry = new ScanPath { Path = directory, Kind = restored ? "auto" : LibraryPaths.GuessKind(directory) };
            await LoadPaths(restored ? new[] { entry } : configuredPaths.Concat(new[] { entry }), !restored);
        }

        private void ToggleLibraryFolder(object sender, MouseButtonEventArgs e)
        {
            var target = e.OriginalSource as DependencyObject;
            while (target != null && !(target is TreeViewItem))
            {
                if (target is ButtonBase) return;
                var content = target as FrameworkContentElement;
                target = content != null ? content.Parent : VisualTreeHelper.GetParent(target);
            }
            var item = target as TreeViewItem;
            var node = item == null ? null : item.DataContext as LibraryNode;
            if (node == null || node.IsSong) return;
            node.IsExpanded = !node.IsExpanded;
            item.Focus();
            e.Handled = true;
        }

        public async Task LoadPaths(IEnumerable<ScanPath> paths, bool persist)
        {
            if (scanning || exporting || managing) return;
            var requested = LibraryPaths.Normalize(paths);
            string oldChartPath = preferredChartPath ?? (selectedChart == null ? null : selectedChart.Path);
            preferredChartPath = null;
            var expanded = LibraryTree.Flatten(libraryNodes).ToDictionary(node => node.Key, node => node.IsExpanded, StringComparer.OrdinalIgnoreCase);
            var included = scan == null ? new Dictionary<string,bool>(StringComparer.OrdinalIgnoreCase) :
                scan.Songs.ToDictionary(song => song.Key, song => song.IncludeInBatch, StringComparer.OrdinalIgnoreCase);
            scanning = true;
            UpdateActions();
            openOutput.Visibility = Visibility.Collapsed;
            status.Text = "正在扫描 " + requested.Count(path => path.Enabled) + " 个歌曲路径…";
            issueButton.Visibility = Visibility.Collapsed;
            if (selectedChart == null)
            {
                emptyTitle.Text = "正在扫描歌曲文件夹";
                emptyText.Text = "正在查找 KSH、KSON、VOX 铺面和曲绘…";
            }
            try
            {
                configuredPaths = requested;
                bool saved = !persist || LibraryPaths.TrySave(configuredPaths);
                var loaded = await Task.Run(() => Library.ScanPaths(requested));
                RunLog.Info(String.Format("多路径扫描完成 · {0} 首歌曲 / {1} 张铺面 / {2} 项问题", loaded.Songs.Count, loaded.ChartCount, loaded.Issues.Count));
                if (scan != null)
                    foreach (var existing in scan.Songs) existing.PropertyChanged -= OnBatchSelectionChanged;
                scan = loaded;
                foreach (var found in scan.Songs)
                {
                    bool wasIncluded;
                    if (included.TryGetValue(found.Key, out wasIncluded)) found.IncludeInBatch = wasIncluded && found.CanConvert;
                    found.PropertyChanged += OnBatchSelectionChanged;
                }
                loadedDirectory = requested.Where(path => path.Enabled && path.Kind != "mod" &&
                    scan.Songs.Any(song => song.CanConvert && String.Equals(song.SourceRoot.TrimEnd('\\'), path.Path.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase)))
                    .Select(path => path.Path).FirstOrDefault() ??
                    requested.Where(path => path.Enabled).Select(path => path.Path).FirstOrDefault();
                libraryNodes = LibraryTree.Build(scan);
                foreach (var node in LibraryTree.Flatten(libraryNodes))
                {
                    bool wasExpanded;
                    if (expanded.TryGetValue(node.Key, out wasExpanded)) node.IsExpanded = wasExpanded;
                }
                var chosen = LibraryTree.Flatten(libraryNodes).FirstOrDefault(node => node.Song != null && node.Song.Charts.Any(chart =>
                    String.Equals(chart.Path, oldChartPath, StringComparison.OrdinalIgnoreCase))) ??
                    LibraryTree.Flatten(libraryNodes).FirstOrDefault(node => node.IsSong);
                if (chosen != null)
                {
                    foreach (var root in libraryNodes)
                        foreach (var group in root.Children)
                            if (group.Children.Contains(chosen) && !expanded.ContainsKey(group.Key))
                                root.IsExpanded = group.IsExpanded = true;
                    chosen.IsSelected = true;
                }
                songs.ItemsSource = libraryNodes;
                songCount.Text = scan.Songs.Count + " 首";
                ShowSong(chosen == null ? null : chosen.Song);
                if (!scan.Songs.Any(song => song.CanConvert)) SetBatchVisible(false);
                if (scan.Songs.Count == 0)
                {
                    SetBatchVisible(false);
                    emptyTitle.Text = "没有可预览的铺面";
                    emptyText.Text = scan.Issues.Count == 0
                        ? "请在扫描路径中添加并启用歌曲 Mod 或 KSM 铺面文件夹。"
                        : "可以打开底部的扫描详情查看原因。";
                }
                status.Text = scan.Songs.Count + " 首歌曲  /  " + scan.ChartCount + " 张铺面   ·   " + requested.Count(path => path.Enabled) + " 个扫描路径";
                if (!saved) status.Text += "   ·   路径保存失败，本次仍可使用";
                if (scan.Issues.Count > 0)
                {
                    issueButton.Content = "扫描详情（" + scan.Issues.Count + "）";
                    issueButton.Visibility = Visibility.Visible;
                }
            }
            catch (Exception e)
            {
                RunLog.Error("多路径扫描失败", e);
                status.Text = "扫描失败   ·   " + e.Message;
                if (selectedChart == null)
                {
                    emptyTitle.Text = "扫描路径无法读取";
                    emptyText.Text = "请检查扫描路径设置，或查看运行日志。";
                }
            }
            finally
            {
                scanning = false;
                LibraryManagement.RefreshUndo();
                UpdateActions();
            }
        }

        private void FitDifficultyAuthors()
        {
            if (difficulties.ActualWidth <= 0 || difficulties.Items.Count == 0) return;
            var sample = new TextBlock { FontFamily = difficulties.FontFamily, FontSize = difficulties.FontSize,
                FontWeight = difficulties.FontWeight, FontStyle = difficulties.FontStyle, UseLayoutRounding = true };
            TextOptions.SetTextFormattingMode(sample, TextOptions.GetTextFormattingMode(difficulties));
            Func<string, double> width = text =>
            {
                sample.Text = text;
                sample.Measure(new Size(Double.PositiveInfinity, Double.PositiveInfinity));
                return Math.Ceiling(sample.DesiredSize.Width);
            };
            // Reserve the fixed labels and chip chrome, then share only the
            // remaining space. Short author names return their unused width.
            double remaining = difficulties.ActualWidth - 4;
            var authors = new List<double>();
            foreach (Chart item in difficulties.Items)
            {
                remaining -= width(item.DifficultyLabel) + width(item.FormatSuffix) + 28;
                if (item.AuthorLabel.Length > 0) authors.Add(width(item.AuthorLabel));
            }
            authors.Sort();
            double limit = 0;
            for (int i = 0; i < authors.Count; i++)
            {
                limit = Math.Floor(remaining / (authors.Count - i));
                if (authors[i] > limit) break;
                remaining -= authors[i];
            }
            difficulties.Tag = limit < 30 ? 0.0 : limit;
        }

        private void ShowSong(Song song)
        {
            string oldPath = selectedChart == null ? null : selectedChart.Path;
            selectedSong = song;
            difficulties.ItemsSource = song == null ? null : song.Charts.OrderBy(chart => chart.Level)
                .ThenBy(chart => chart.DifficultyOrder).ToArray();
            difficulties.Visibility = song == null ? Visibility.Collapsed : Visibility.Visible;
            FitDifficultyAuthors();
            difficulties.SelectedItem = song == null ? null : song.Charts.FirstOrDefault(chart => chart.Path == oldPath) ?? song.Charts[0];
            SelectChart();
            UpdateActions();
        }

        private void UpdateActions()
        {
            bool ready = !scanning && !exporting && !managing;
            UpdateManagementActions(ready);
            cameraSettingsButton.IsEnabled = ready;
            open.IsEnabled = emptyOpen.IsEnabled = ready;
            refresh.IsEnabled = ready && configuredPaths.Any(path => path.Enabled);
            var current = selectedSong;
            export.IsEnabled = ready && loadedDirectory != null && current != null && current.CanConvert;
            export.ToolTip = current != null && !current.CanConvert ? "VOX 是已转换铺面，可直接预览。" : "选择六代或七代难度格式及歌曲编号，转换当前歌曲的所有 KSH / KSON 难度";
            int total = scan == null ? 0 : scan.Songs.Count(song => song.CanConvert);
            int selected = scan == null ? 0 : scan.Songs.Count(song => song.CanConvert && song.IncludeInBatch);
            toggleBatch.IsEnabled = ready && total > 0;
            songs.IsEnabled = ready;
            batchCount.Text = "已选 " + selected + " / " + total;
            selectAllBatch.IsEnabled = ready && selected < total;
            clearBatch.IsEnabled = ready && selected > 0;
            generateBatch.IsEnabled = ready && selected > 0;
            chooseBatchTarget.IsEnabled = ready && loadedDirectory != null;
            string targetName = customBatchTarget == null ? null :
                Path.GetFileName(customBatchTarget.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
            batchTargetPath.Text = customBatchTarget == null ? (loadedDirectory == null ? "" : "默认目标  /  " + new DirectoryInfo(loadedDirectory).Name + " / ksm_1") :
                "目标  /  " + (String.IsNullOrEmpty(targetName) ? customBatchTarget : targetName);
            batchTargetPath.ToolTip = BatchTarget();
        }

        private string BatchTarget()
        {
            return customBatchTarget ?? (loadedDirectory == null ? null : Path.Combine(loadedDirectory, "ksm_1"));
        }

        private void PickBatchTarget()
        {
            if (scanning || exporting || managing || loadedDirectory == null) return;
            using (var dialog = new Forms.FolderBrowserDialog())
            {
                dialog.Description = "选择要追加歌曲的 Mod 文件夹，也可以新建一个空文件夹";
                dialog.ShowNewFolderButton = true;
                string target = BatchTarget();
                dialog.SelectedPath = Directory.Exists(target) ? target : loadedDirectory;
                if (dialog.ShowDialog(new NativeOwner(new WindowInteropHelper(Window).Handle)) != Forms.DialogResult.OK) return;
                customBatchTarget = dialog.SelectedPath;
                UpdateActions();
            }
        }

        private void SetBatchVisible(bool visible)
        {
            batchVisible = visible;
            songs.Tag = visible;
            batchTray.Visibility = visible ? Visibility.Visible : Visibility.Collapsed;
            toggleBatch.Content = visible ? "收起批量" : "批量转铺";
            UpdateActions();
        }

        private void OnBatchSelectionChanged(object sender, PropertyChangedEventArgs e)
        {
            if (!updatingBatch) UpdateActions();
        }

        private void SetBatchSelection(bool include)
        {
            if (scan == null) return;
            updatingBatch = true;
            foreach (var song in scan.Songs) song.IncludeInBatch = include && song.CanConvert;
            updatingBatch = false;
            UpdateActions();
        }

        private void OnCategoryBatchClick(object sender, RoutedEventArgs e)
        {
            var button = e.OriginalSource as Button ?? e.Source as Button;
            if (button == null) return;
            string action = button.Tag as string;
            if (action != "CategoryBatchAll" && action != "CategoryBatchClear") return;
            e.Handled = true;
            SetCategoryBatchSelection(button.DataContext as LibraryNode, action == "CategoryBatchAll");
        }

        private void SetCategoryBatchSelection(LibraryNode category, bool include)
        {
            if (scan == null || !batchVisible || scanning || exporting || managing || category == null || !category.CanBatchSelect) return;
            var members = LibraryTree.Flatten(new[] { category }).Where(node => node.IsSong && node.Song.CanConvert)
                .Select(node => node.Song).Distinct().ToArray();
            updatingBatch = true;
            try { foreach (var song in members) song.IncludeInBatch = include; }
            finally { updatingBatch = false; }
            UpdateActions();
            status.Text = (include ? "已全选分类「" : "已清空分类「") + category.Name + "」的 " + members.Length + " 首歌曲";
            RunLog.Info("分类批量选择 · " + category.Name + " · " + (include ? "全选" : "清空") + " · " + members.Length + " 首");
        }

        private Song CollectSongForExport(Song song)
        {
            string title = song.BaseTitle ?? song.Title;
            var family = scan.Songs.Where(item => item.CanConvert &&
                String.Equals(item.CollectionPath, song.CollectionPath, StringComparison.OrdinalIgnoreCase) &&
                String.Equals(item.BaseTitle ?? item.Title, title, StringComparison.OrdinalIgnoreCase) &&
                String.Equals(item.Artist, song.Artist, StringComparison.OrdinalIgnoreCase) &&
                String.Equals(item.AudioIdentity, song.AudioIdentity, StringComparison.OrdinalIgnoreCase));
            var all = family.SelectMany(item => item.Charts).GroupBy(chart => chart.Path, StringComparer.OrdinalIgnoreCase).Select(group => group.First()).ToList();
            return new Song { Title = title, BaseTitle = title, Artist = song.Artist, SourceRoot = song.SourceRoot,
                CollectionPath = song.CollectionPath, Jacket = song.Jacket, AudioIdentity = song.AudioIdentity, Charts = all };
        }

        private async Task ExportSongs(bool batch)
        {
            if (loadedDirectory == null || scanning || exporting || managing) return;
            var song = selectedSong;
            var selected = batch ? scan.Songs.Where(item => item.CanConvert && item.IncludeInBatch).ToArray() : null;
            if (batch ? selected.Length == 0 : song == null || !song.CanConvert) return;
            if (!batch)
                song = CollectSongForExport(song);
            exporting = true;
            UpdateActions();
            var action = batch ? generateBatch : export;
            action.Content = "扫描编号中…";
            openOutput.Visibility = Visibility.Collapsed;
            status.Text = batch ? "正在读取目标歌曲数据库与编号占用 · " + BatchTarget() :
                "正在扫描「" + song.Title + "」转铺前的歌曲编号占用…";
            try
            {
                RunLog.Info(batch ? "批量转铺 · " + selected.Length + " 首 · " + loadedDirectory + " → " + BatchTarget() :
                    "单曲转铺 · " + song.Title + " · " + song.Charts.Count + " 张铺面 · " + song.SourceRoot);
                ExportResult result;
                string target = batch ? BatchTarget() : Path.Combine(song.SourceRoot ?? loadedDirectory, "转铺");
                var requested = batch ? selected : new[] { song };
                var plan = await SongExport.PlanNumbers(loadedDirectory, target, requested, SongNumberPreferences.Read().ManualReservedText);
                string policy = batch && plan.duplicates.Length > 0 ? PromptDuplicates(plan) : "skip";
                if (policy == null)
                {
                    RunLog.Info("已取消转铺"); status.Text = "已取消转铺"; return;
                }
                int count = (plan.planned_songs > 0 ? plan.planned_songs : requested.Length) - (batch && policy == "skip" ? plan.duplicates.Length : 0);
                if (count == 0)
                {
                    status.Text = "已跳过全部 " + (plan.planned_songs > 0 ? plan.planned_songs : requested.Length) + " 首重复歌曲，无需转铺";
                    return;
                }
                action.Content = "设置转铺中…";
                var numbers = new SongNumberWindow(Window, plan, requested.Length, batch && policy == "skip",
                    reserved => SongExport.PlanNumbers(loadedDirectory, target, requested, reserved), batch && policy == "replace");
                if (numbers.Window.ShowDialog() != true)
                {
                    RunLog.Info("已取消编号设定与转铺"); status.Text = "已取消转铺"; return;
                }
                plan = numbers.Plan;
                var selection = numbers.Selection;
                RunLog.Info("难度导出 · SDVX " + selection.DifficultyGeneration + " 代");
                if (!String.IsNullOrEmpty(plan.merge_summary)) RunLog.Info(plan.merge_summary);
                RunLog.Info((policy == "replace" ? "本次沿用替换编号 · " + String.Join(", ", plan.replace_ids ?? new int[0]) + " · 新增歌曲起始编号 " : "本次转铺编号 · ") +
                    selection.StartId + " · 手动预留 " + selection.ManualReservedText);
                if (batch)
                {
                    RunLog.Info("批量转铺计划 · 起始编号 " + selection.StartId + " · 重复 " + plan.duplicates.Length + " 首 · " + policy);
                    action.Content = policy == "replace" ? "替换中…" : "追加中…";
                    status.Text = policy == "replace" ? "正在准备替换已有转铺 · 沿用旧歌曲编号" : "正在准备写入目标文件夹 · 起始编号 " + selection.StartId;
                    result = await SongExport.RunBatchWithNumbers(loadedDirectory, plan, selected, scan.Issues, policy, selection, progress =>
                        status.Text = "正在批量转铺 · " + progress.progress + " / " + progress.total + " · " + progress.title);
                }
                else
                {
                    action.Content = "转铺中…";
                    status.Text = "正在转换「" + song.Title + "」· 歌曲编号 " + selection.StartId;
                    result = await SongExport.RunWithNumbers(song.SourceRoot ?? loadedDirectory, song, plan, selection);
                }
                outputPath = result.path;
                RunLog.Info(String.Format("转铺完成 · {0} 首 / {1} 张铺面 / 跳过 {2} 首 / {3} 项说明 · {4} · 替换 {5} 首", 
                    result.songs, result.charts, result.skipped, result.warnings, outputPath, result.replaced));
                status.Text = (batch ? "批量转铺完成 · 新增 " + result.added + " 首 · 替换 " + result.replaced + " 首 · 跳过 " + result.skipped + " 首 · " : "转铺完成 · ") + result.charts + " 张铺面" +
                    (result.warnings == 0 ? "" : " · " + result.warnings + " 项转换说明见转铺报告") + " · " + outputPath;
                openOutput.Content = batch ? "打开 Mod 文件夹" : "打开转铺文件夹";
                openOutput.Visibility = Visibility.Visible;
            }
            catch (Exception e)
            {
                RunLog.Error(batch ? "批量转铺失败" : "单曲转铺失败 · " + song.Title, e);
                status.Text = "转铺失败 · " + e.Message;
                MessageBox.Show(Window, e.Message, e is SongNumberConflictException ? "歌曲编号冲突" : "转铺失败", MessageBoxButton.OK, MessageBoxImage.Error);
            }
            finally
            {
                exporting = false;
                action.Content = batch ? "开始批量转铺" : "一键转铺";
                UpdateActions();
            }
        }

        private string PromptDuplicates(ExportResult plan)
        {
            string policy = null;
            var dialog = CreateDuplicateDialog(plan, value => policy = value);
            return dialog.ShowDialog() == true ? policy : null;
        }

        private Window CreateDuplicateDialog(ExportResult plan, Action<string> choose)
        {
            var dialog = new Window
            {
                Owner = Window, Title = "目标已收录部分歌曲", Width = 680, Height = 400, MinWidth = 640, MinHeight = 320,
                WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false
            };
            var layout = new DockPanel { Margin = new Thickness(16) };
            var description = new TextBlock
            {
                Text = "以下 " + plan.duplicates.Length + " 首歌曲已存在。可跳过、用新转铺替换旧转铺，或追加副本。替换沿用旧编号，更新全部难度、音频和曲绘；新增歌曲另分配编号。" +
                    (String.IsNullOrEmpty(plan.replace_error) ? "\n将替换编号：" + String.Join(", ", plan.replace_ids ?? new int[0]) : "\n暂不能替换：" + plan.replace_error),
                TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 10)
            };
            var explanation = new ScrollViewer { Content = description, MaxHeight = 150, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
            DockPanel.SetDock(explanation, Dock.Top);
            layout.Children.Add(explanation);
            var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right,
                Margin = new Thickness(0, 10, 0, 0) };
            DockPanel.SetDock(buttons, Dock.Bottom);
            layout.Children.Add(buttons);
            var skip = new Button { Content = "跳过重复", IsDefault = true, Padding = new Thickness(14, 6, 14, 6) };
            var add = new Button { Content = "仍然追加副本", Padding = skip.Padding, Margin = new Thickness(8, 0, 0, 0) };
            var replace = new Button { Content = "替换已有转铺", Padding = skip.Padding, Margin = add.Margin,
                IsEnabled = plan.replace_count > 0 && String.IsNullOrEmpty(plan.replace_error) };
            var cancel = new Button { Content = "取消", IsCancel = true, Padding = skip.Padding, Margin = add.Margin };
            skip.Click += (s, e) => { choose("skip"); dialog.DialogResult = true; };
            add.Click += (s, e) => { choose("add"); dialog.DialogResult = true; };
            replace.Click += (s, e) => { choose("replace"); dialog.DialogResult = true; };
            buttons.Children.Add(skip);
            buttons.Children.Add(replace);
            buttons.Children.Add(add);
            buttons.Children.Add(cancel);
            layout.Children.Add(new ListBox
            {
                ItemsSource = plan.duplicates.Select(item => item.title + " · " + item.artist + "   /   ID " +
                    String.Join(", ", item.ids)).ToArray()
            });
            dialog.Content = layout;
            return dialog;
        }

        private void OpenExportFolder()
        {
            if (!Directory.Exists(outputPath))
            {
                status.Text = "找不到转铺文件夹 · " + outputPath;
                return;
            }
            Process.Start(new ProcessStartInfo(outputPath) { UseShellExecute = true });
        }

        private void SelectChart()
        {
            var chart = difficulties.SelectedItem as Chart;
            if (chart == selectedChart) return;
            selectedChart = chart;
            chartTitle.Text = chart == null ? "铺面预览" : chart.Title;
            chartTitle.ToolTip = chart == null ? null : chart.Title;
            chartDetails.Text = chart == null ? "" : String.Join("   ·   ", new[] {
                chart.Artist,
                chart.BpmText.Length > 0 ? "BPM " + chart.BpmText : "",
                chart.Author.Length > 0 ? "铺面 " + System.Text.RegularExpressions.Regex.Replace(chart.Author, @"[\r\n\u0085\u2028\u2029]+", " ") : "",
                chart.IsVox ? "VOX 铺面 · v" + chart.VoxVersion : Path.GetExtension(chart.Path).TrimStart('.').ToUpperInvariant()
            }.Where(s => s.Length > 0));
            chartDetails.ToolTip = chart == null ? null : chartDetails.Text + Environment.NewLine + chart.Path;
            empty.Visibility = chart == null ? Visibility.Visible : Visibility.Collapsed;
            ShowChart(0);
        }

        private void ShowChart(int firstMeasure)
        {
            if (!(density.SelectedItem is int)) return;
            chartView.Show(selectedChart, (int)density.SelectedItem);
            scroll.ScrollToHorizontalOffset(chartView.OffsetForMeasure(firstMeasure));
            Window.Dispatcher.BeginInvoke(new Action(UpdateNavigation), DispatcherPriority.Loaded);
        }

        private void Page(int direction)
        {
            double page = Math.Max(chartView.Step, Math.Floor(scroll.ViewportWidth / chartView.Step) * chartView.Step);
            scroll.ScrollToHorizontalOffset(scroll.HorizontalOffset + direction * page);
        }

        private void UpdateNavigation()
        {
            chartView.SetViewport(scroll.HorizontalOffset, scroll.ViewportWidth);
            measureRange.Text = chartView.MeasureCount == 0 ? "" : String.Format("第 {0:D2}–{1:D2} 小节  /  共 {2} 小节",
                chartView.FirstVisibleMeasure() + 1, chartView.LastVisibleMeasure(), chartView.MeasureCount);
            previous.IsEnabled = scroll.HorizontalOffset > 0.5;
            next.IsEnabled = scroll.ScrollableWidth - scroll.HorizontalOffset > 0.5;
            position.IsEnabled = scroll.ScrollableWidth > 0.5;
            syncingPosition = true;
            position.Maximum = scroll.ScrollableWidth;
            position.Value = scroll.HorizontalOffset;
            position.SmallChange = chartView.Step;
            position.LargeChange = Math.Max(chartView.Step, scroll.ViewportWidth - chartView.Step);
            syncingPosition = false;
        }

        private void ShowIssues()
        {
            if (scan == null) return;
            var details = new Window
            {
                Owner = Window, Title = "歌曲文件夹扫描详情", Width = 760, Height = 420,
                WindowStartupLocation = WindowStartupLocation.CenterOwner,
                Content = new TextBox
                {
                    Text = String.Join(Environment.NewLine + Environment.NewLine, scan.Issues),
                    IsReadOnly = true, TextWrapping = TextWrapping.Wrap, Padding = new Thickness(12),
                    VerticalScrollBarVisibility = ScrollBarVisibility.Auto
                }
            };
            details.ShowDialog();
        }

        private sealed class NativeOwner : Forms.IWin32Window
        {
            public IntPtr Handle { get; private set; }
            public NativeOwner(IntPtr handle) { Handle = handle; }
        }
    }
}
