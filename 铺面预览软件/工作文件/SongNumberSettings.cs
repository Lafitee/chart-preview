using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace ChartPreview
{
    internal sealed class OccupiedSongId
    {
        public int id { get; set; }
        public string title { get; set; }
        public string source { get; set; }
        public string SourceDisplay { get { var lines = (source ?? "").Split('\n'); return lines[0] + (lines.Length > 1 ? "  （另 " + (lines.Length - 1) + " 处）" : ""); } }
    }

    internal sealed class SongNumberConflictException : InvalidOperationException
    { public SongNumberConflictException(string message) : base(message) { } }

    internal sealed class SongNumberPreferences
    {
        public int Version { get; set; }
        public bool Automatic { get; set; }
        public int StartId { get; set; }
        public string ManualReservedText { get; set; }
        public int DifficultyGeneration { get; set; }
        public SongNumberPreferences() { Version = 1; Automatic = true; StartId = 2000; ManualReservedText = ""; DifficultyGeneration = 7; }
        internal static string SettingsFile { get { return Path.Combine(AppPaths.DataDirectory, "编号设置.json"); } }
        public static SongNumberPreferences Read()
        {
            try
            {
                if (File.Exists(SettingsFile))
                {
                    var value = new JavaScriptSerializer().Deserialize<SongNumberPreferences>(File.ReadAllText(SettingsFile, Encoding.UTF8));
                    if (value == null || value.Version != 1 || value.StartId < 1 || value.StartId > 3071 || value.ManualReservedText == null)
                        throw new FormatException("编号设置格式无效");
                    return value;
                }
            }
            catch (Exception error)
            {
                if (!(error is IOException) && !(error is UnauthorizedAccessException) && !(error is ArgumentException) &&
                    !(error is InvalidOperationException) && !(error is FormatException) && !(error is System.Security.SecurityException)) throw;
                RunLog.Error("读取编号设置失败", error);
            }
            return new SongNumberPreferences();
        }
        public void Save()
        {
            string temporary = SettingsFile + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(temporary, new JavaScriptSerializer().Serialize(this), new UTF8Encoding(false));
                if (File.Exists(SettingsFile)) File.Replace(temporary, SettingsFile, null);
                else File.Move(temporary, SettingsFile);
            }
            finally
            {
                try { if (File.Exists(temporary)) File.Delete(temporary); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }
    }

    internal sealed class SongNumberSelection
    {
        public int StartId { get; set; }
        public string ManualReservedText { get; set; }
        public int DifficultyGeneration { get; set; }
    }

    internal sealed class SongNumberWindow
    {
        public readonly Window Window;
        public ExportResult Plan { get; private set; }
        public SongNumberSelection Selection { get; private set; }
        private readonly CheckBox automatic;
        private readonly RadioButton sixth, seventh;
        private readonly TextBox startId, reserved;
        private readonly TextBlock summary, range, state;
        private readonly ListView occupied;
        private readonly Button refresh, begin;
        private readonly Func<string, Task<ExportResult>> reload;
        private readonly int total;
        private readonly bool skipDuplicates;
        private readonly bool replaceDuplicates;
        private readonly string approvedReplaceToken;
        private bool busy;
        private int Count { get { return (Plan.planned_songs > 0 ? Plan.planned_songs : total) - (skipDuplicates || replaceDuplicates ? (Plan.duplicates ?? new DuplicateSong[0]).Length : 0); } }

        public SongNumberWindow(Window owner, ExportResult plan, int total, bool skipDuplicates, Func<string, Task<ExportResult>> reload, bool replaceDuplicates = false)
        {
            Plan = plan; this.total = total; this.skipDuplicates = skipDuplicates; this.reload = reload; this.replaceDuplicates = replaceDuplicates;
            approvedReplaceToken = plan.replace_token;
            var preferences = SongNumberPreferences.Read();
            Window = new Window { Owner = owner, Title = "KSM to SDVX · 转铺设置", Width = 820, Height = Math.Min(750, SystemParameters.WorkArea.Height - 24), MinWidth = 650, MinHeight = 570,
                WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false,
                Background = new SolidColorBrush(Color.FromRgb(19, 28, 41)), Foreground = Brushes.White,
                FontFamily = new FontFamily("Microsoft YaHei UI"), FontSize = 13 };
            Window.Resources.MergedDictionaries.Add(owner.Resources);
            var root = new DockPanel { Margin = new Thickness(22) }; Window.Content = root;
            var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 14, 0, 0) };
            DockPanel.SetDock(buttons, Dock.Bottom); root.Children.Add(buttons);
            var cancel = new Button { Content = "取消", IsCancel = true, Padding = new Thickness(14, 7, 14, 7), Margin = new Thickness(0, 0, 9, 0) };
            begin = new Button { Content = "确认并开始转铺", IsDefault = true, Padding = new Thickness(14, 7, 14, 7) };
            buttons.Children.Add(cancel); buttons.Children.Add(begin);
            var top = new StackPanel(); DockPanel.SetDock(top, Dock.Top); root.Children.Add(top);
            top.Children.Add(new TextBlock { Text = "难度格式与歌曲编号", FontSize = 23, FontWeight = FontWeights.SemiBold });
            summary = Note(""); top.Children.Add(summary);
            var formats = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 14, 0, 0) };
            formats.Children.Add(new TextBlock { Text = "难度导出", Width = 82, FontWeight = FontWeights.SemiBold });
            sixth = new RadioButton { Content = "六代 VI   ·   18.7 → 18", GroupName = "DifficultyGeneration",
                Foreground = Brushes.White, Margin = new Thickness(0, 0, 30, 0), IsChecked = preferences.DifficultyGeneration == 6 };
            seventh = new RadioButton { Content = "七代 VII   ·   18.7 → 187", GroupName = "DifficultyGeneration",
                Foreground = Brushes.White, IsChecked = preferences.DifficultyGeneration != 6 };
            formats.Children.Add(sixth); formats.Children.Add(seventh); top.Children.Add(formats);
            top.Children.Add(Note("六代只取整数，七代保留一位小数。仅影响本次新增和替换的歌曲，追加时请与目标曲库保持一致。"));
            automatic = new CheckBox { Content = "自动接续最高已占用编号", Foreground = Brushes.White, Margin = new Thickness(0, 12, 0, 7) }; top.Children.Add(automatic);
            var numberRow = new StackPanel { Orientation = Orientation.Horizontal };
            numberRow.Children.Add(new TextBlock { Text = "开始编号", VerticalAlignment = VerticalAlignment.Center, Width = 82 });
            startId = new TextBox { Width = 100, Padding = new Thickness(7, 5, 7, 5), MaxLength = 10 };
            numberRow.Children.Add(startId);
            range = Note(""); range.Margin = new Thickness(14, 0, 0, 0); range.VerticalAlignment = VerticalAlignment.Center; numberRow.Children.Add(range); top.Children.Add(numberRow);
            top.Children.Add(Note("手动预留编号（可填单个编号或范围，例如 1-1650,1883-1968,2050）"));
            var reservedRow = new DockPanel { Margin = new Thickness(0, 3, 0, 0) };
            refresh = new Button { Content = "应用预留并刷新", Padding = new Thickness(10, 5, 10, 5), Margin = new Thickness(9, 0, 0, 0) };
            DockPanel.SetDock(refresh, Dock.Right); reservedRow.Children.Add(refresh);
            reserved = new TextBox { Text = preferences.ManualReservedText, Padding = new Thickness(7, 5, 7, 5), MinHeight = 40, MaxHeight = 65,
                TextWrapping = TextWrapping.Wrap, AcceptsReturn = true, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
            reservedRow.Children.Add(reserved); top.Children.Add(reservedRow);
            top.Children.Add(Note("占用来自启用的扫描路径、目标目录和关联游戏数据库。未提供的其他歌曲库，请在此手动预留。新增歌曲使用连续空闲编号；替换歌曲沿用旧编号。"));
            state = Note(""); state.Margin = new Thickness(0, 8, 0, 8); top.Children.Add(state);
            occupied = new ListView { Background = new SolidColorBrush(Color.FromRgb(24, 35, 49)), Foreground = Brushes.White,
                BorderBrush = new SolidColorBrush(Color.FromRgb(53, 73, 92)) };
            VirtualizingStackPanel.SetIsVirtualizing(occupied, true);
            VirtualizingStackPanel.SetVirtualizationMode(occupied, VirtualizationMode.Recycling);
            var columns = new GridView(); occupied.View = columns;
            columns.Columns.Add(new GridViewColumn { Header = "已占用编号", Width = 85, DisplayMemberBinding = new System.Windows.Data.Binding("id") });
            columns.Columns.Add(new GridViewColumn { Header = "歌曲 / 占用类型", Width = 210, DisplayMemberBinding = new System.Windows.Data.Binding("title") });
            columns.Columns.Add(new GridViewColumn { Header = "来源（悬停查看完整路径）", Width = 420, DisplayMemberBinding = new System.Windows.Data.Binding("SourceDisplay") });
            var itemStyle = new Style(typeof(ListViewItem)); itemStyle.Setters.Add(new Setter(FrameworkElement.ToolTipProperty, new System.Windows.Data.Binding("source")));
            occupied.ItemContainerStyle = itemStyle; root.Children.Add(occupied);
            automatic.Checked += (s, e) => { startId.IsEnabled = false; startId.Text = Plan.next_id.ToString(); UpdateRange(); };
            automatic.Unchecked += (s, e) => { startId.IsEnabled = Count > 0; UpdateRange(); };
            startId.TextChanged += (s, e) => UpdateRange();
            reserved.TextChanged += (s, e) => { if (!busy) state.Text = "预留内容已修改；确认转铺时会先重新扫描。"; };
            refresh.Click += async (s, e) => await Refresh();
            begin.Click += async (s, e) => await Accept();
            Window.Closing += (s, e) => { if (busy) e.Cancel = true; };
            automatic.IsChecked = preferences.Automatic;
            startId.IsEnabled = Count > 0 && !preferences.Automatic;
            automatic.IsEnabled = Count > 0;
            startId.Text = (preferences.Automatic ? Plan.next_id : preferences.StartId).ToString();
            ShowPlan();
        }

        private static TextBlock Note(string text)
        { return new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap, Foreground = new SolidColorBrush(Color.FromRgb(171, 190, 207)), Margin = new Thickness(0, 8, 0, 0), FontSize = 12 }; }

        private void ShowPlan()
        {
            var records = Plan.occupied ?? new OccupiedSongId[0];
            occupied.ItemsSource = records;
            summary.Text = (String.IsNullOrEmpty(Plan.merge_summary) ? "" : Plan.merge_summary + "\n") +
                "本次新增 " + Count + " 首歌曲，每首全部难度共用一个编号。编号范围 1–" + Plan.max_id + "。" +
                (replaceDuplicates ? "\n替换 " + Plan.replace_count + " 首已有歌曲，沿用编号：" + String.Join(", ", Plan.replace_ids ?? new int[0]) + "。下方开始编号仅用于新增歌曲。" : "");
            state.Text = "已占用 " + records.Length + " 个编号" + (records.Length == 0 ? "" : " · 最高 " + records.Max(r => r.id)) + " · 选中条目后可悬停查看来源";
            if (Count == 0 && replaceDuplicates) startId.Text = "沿用旧编号";
            else if (automatic.IsChecked == true) startId.Text = Plan.next_id.ToString();
            UpdateRange();
        }

        private void UpdateRange()
        {
            if (Count == 0 && replaceDuplicates)
            { range.Text = "仅替换已有歌曲，无需分配新编号"; range.Foreground = Brushes.Aquamarine; return; }
            int first;
            if (!Int32.TryParse(startId.Text.Trim(), out first) || first < 1 || first > Plan.max_id || (long)first + Count - 1 > Plan.max_id)
            { range.Text = "编号或本批范围超出 1–" + Plan.max_id; range.Foreground = Brushes.Salmon; return; }
            int last = first + Count - 1;
            int conflicts = (Plan.occupied ?? new OccupiedSongId[0]).Count(r => first <= r.id && r.id <= last);
            range.Text = Count == 0 ? "重复歌曲将全部跳过" : first + "–" + last + (conflicts == 0 ? " · 当前无冲突" : " · " + conflicts + " 个编号冲突");
            range.Foreground = conflicts == 0 ? Brushes.Aquamarine : Brushes.Salmon;
        }

        private async Task<bool> Refresh()
        {
            if (busy) return false;
            busy = true; refresh.IsEnabled = begin.IsEnabled = reserved.IsEnabled = automatic.IsEnabled = false; startId.IsEnabled = false;
            state.Text = "正在重新扫描编号占用…";
            try
            {
                var updated = await reload(reserved.Text);
                if (replaceDuplicates && (updated.token != Plan.token || updated.merge_token != Plan.merge_token ||
                    String.IsNullOrEmpty(updated.replace_error) && updated.replace_token != approvedReplaceToken))
                    throw new InvalidOperationException("待替换的歌曲或资源已变化，请取消此窗口后重新开始转铺，核对替换列表。");
                Plan = updated;
                ShowPlan();
                return true;
            }
            catch (Exception error)
            {
                RunLog.Error("扫描转铺编号失败", error); state.Text = "扫描未完成 · " + error.Message;
                MessageBox.Show(Window, error.Message, "编号扫描失败", MessageBoxButton.OK, MessageBoxImage.Error);
                return false;
            }
            finally
            {
                busy = false; refresh.IsEnabled = begin.IsEnabled = reserved.IsEnabled = true;
                automatic.IsEnabled = Count > 0;
                startId.IsEnabled = Count > 0 && automatic.IsChecked != true;
            }
        }

        private async Task Accept()
        {
            if (!await Refresh()) return;
            if (replaceDuplicates && (!String.IsNullOrEmpty(Plan.replace_error) || Plan.replace_count < 1))
            {
                MessageBox.Show(Window, Plan.replace_error ?? "当前没有可替换的歌曲，请取消后重新选择。", "无法替换已有转铺", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            int first = SongNumberPreferences.Read().StartId;
            if (Count < 0 || Count == 0 && !replaceDuplicates || Count > 0 &&
                (!Int32.TryParse(startId.Text.Trim(), out first) || first < 1 || first > Plan.max_id || (long)first + Count - 1 > Plan.max_id))
            {
                MessageBox.Show(Window, Count < 1 ? "本次没有需要转铺的新歌曲，请取消后重新选择。" : "起始编号与本批最后一首的编号必须在 1–" + Plan.max_id + " 内。", "歌曲编号无效", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            var conflicts = (Plan.occupied ?? new OccupiedSongId[0]).Where(r => first <= r.id && r.id < first + Count).ToArray();
            if (conflicts.Length > 0)
            {
                string message = "本次编号与以下已有歌曲或预留编号冲突，尚未开始转铺。请修改开始编号：\n\n" +
                    String.Join("\n\n", conflicts.Take(12).Select(r => "编号 " + r.id + " · " + r.title + "\n" + r.SourceDisplay)) +
                    (conflicts.Length > 12 ? "\n另有 " + (conflicts.Length - 12) + " 个冲突编号。" : "");
                MessageBox.Show(Window, message, "歌曲编号冲突", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            try
            {
                int generation = sixth.IsChecked == true ? 6 : 7;
                new SongNumberPreferences { Automatic = automatic.IsChecked == true, StartId = first, ManualReservedText = reserved.Text, DifficultyGeneration = generation }.Save();
                Selection = new SongNumberSelection { StartId = first, ManualReservedText = reserved.Text, DifficultyGeneration = generation };
                Window.DialogResult = true;
            }
            catch (Exception error)
            {
                if (!(error is IOException) && !(error is UnauthorizedAccessException) && !(error is System.Security.SecurityException)) throw;
                RunLog.Error("保存编号设置失败", error);
                MessageBox.Show(Window, error.Message, "无法保存编号设置", MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }
    }
}
