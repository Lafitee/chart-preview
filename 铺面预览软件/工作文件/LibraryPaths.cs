using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using Forms = System.Windows.Forms;

namespace ChartPreview
{
    internal sealed class ScanPath
    {
        public string Path { get; set; }
        public string Kind { get; set; }
        public bool Enabled { get; set; }
        public ScanPath() { Enabled = true; }
        public ScanPath Copy() { return new ScanPath { Path = Path, Kind = Kind, Enabled = Enabled }; }
    }

    internal sealed class PathSettings
    {
        public int Version { get; set; }
        public List<ScanPath> Paths { get; set; }
    }

    internal static class LibraryPaths
    {
        private static readonly string SettingsFile = System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "歌曲扫描路径.json");

        public static List<ScanPath> Normalize(IEnumerable<ScanPath> paths)
        {
            var result = new List<ScanPath>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var entry in paths)
            {
                if (entry == null || String.IsNullOrWhiteSpace(entry.Path)) continue;
                string full = System.IO.Path.GetFullPath(entry.Path);
                string kind = entry.Kind == "mod" ? "mod" : entry.Kind == "auto" ? "auto" : "ksm";
                if (seen.Add(kind + "\0" + full.TrimEnd('\\', '/')))
                    result.Add(new ScanPath { Path = full, Kind = kind, Enabled = entry.Enabled });
            }
            return result;
        }

        public static List<ScanPath> Read()
        {
            try
            {
                if (File.Exists(SettingsFile))
                {
                    var data = new JavaScriptSerializer().Deserialize<PathSettings>(File.ReadAllText(SettingsFile, Encoding.UTF8));
                    if (data == null || data.Version != 1 || data.Paths == null) throw new FormatException("扫描路径配置格式无效");
                    return Normalize(data.Paths);
                }
            }
            catch (Exception e)
            {
                if (!(e is IOException) && !(e is UnauthorizedAccessException) && !(e is ArgumentException) &&
                    !(e is FormatException) && !(e is InvalidOperationException) && !(e is System.Security.SecurityException)) throw;
                RunLog.Error("读取歌曲扫描路径失败", e);
            }
            string old = LastSongFolder.Read();
            return old == null ? new List<ScanPath>() : Normalize(new[] { new ScanPath { Path = old, Kind = GuessKind(old) } });
        }

        public static bool TrySave(IEnumerable<ScanPath> paths)
        {
            string temporary = SettingsFile + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                var data = new PathSettings { Version = 1, Paths = Normalize(paths) };
                File.WriteAllText(temporary, new JavaScriptSerializer().Serialize(data), new UTF8Encoding(false));
                if (File.Exists(SettingsFile)) File.Replace(temporary, SettingsFile, null);
                else File.Move(temporary, SettingsFile);
                return true;
            }
            catch (Exception e)
            {
                if (!(e is IOException) && !(e is UnauthorizedAccessException) && !(e is System.Security.SecurityException)) throw;
                RunLog.Error("保存歌曲扫描路径失败", e);
                return false;
            }
            finally
            {
                try { if (File.Exists(temporary)) File.Delete(temporary); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }

        public static string GuessKind(string folder)
        {
            if (IsModFolder(folder)) return "mod";
            try
            {
                if (Directory.GetFiles(folder, "*.vox").Length > 0) return "mod";
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            return "ksm";
        }

        public static bool IsModFolder(string folder)
        {
            return new[] { "music_db.xml", "music_db.merged.xml", "others/music_db.xml", "others/music_db.merged.xml" }
                .Any(name => File.Exists(System.IO.Path.Combine(folder, name.Replace('/', System.IO.Path.DirectorySeparatorChar))));
        }

        public static string VoxCollection(DirectoryInfo songDirectory, DirectoryInfo root)
        {
            for (var folder = songDirectory; folder != null; folder = folder.Parent)
            {
                if (IsModFolder(folder.FullName)) return folder.FullName;
                if (folder.Name.Equals("music", StringComparison.OrdinalIgnoreCase) && folder.Parent != null)
                    return folder.Parent.FullName;
            }
            return root.FullName;
        }
    }

    internal sealed class LibraryNode : INotifyPropertyChanged
    {
        public string Name { get; set; }
        public string Key { get; set; }
        public string Folder { get; set; }
        public Song Song { get; set; }
        public List<LibraryNode> Children { get; set; }
        public int Count { get; set; }
        public string CountText { get { return Count + " 首"; } }
        public bool IsSong { get { return Song != null; } }
        public bool CanBatchSelect
        {
            get { return !IsSong && Children != null && Children.Any(child =>
                child.IsSong ? child.Song.CanConvert : child.CanBatchSelect); }
        }
        private bool selected;
        public bool IsSelected
        {
            get { return selected; }
            set
            {
                if (selected == value) return;
                selected = value;
                var handler = PropertyChanged;
                if (handler != null) handler(this, new PropertyChangedEventArgs("IsSelected"));
            }
        }
        private bool expanded;
        public bool IsExpanded
        {
            get { return expanded; }
            set
            {
                if (expanded == value) return;
                expanded = value;
                var handler = PropertyChanged;
                if (handler != null) handler(this, new PropertyChangedEventArgs("IsExpanded"));
            }
        }
        public event PropertyChangedEventHandler PropertyChanged;
    }

    internal static class LibraryTree
    {
        public static List<LibraryNode> Build(ScanResult scan)
        {
            var roots = new List<LibraryNode>();
            foreach (bool vox in new[] { true, false })
            {
                var songs = scan.Songs.Where(song => song.Charts[0].IsVox == vox).ToArray();
                string key = vox ? "vox" : "ksm";
                var root = new LibraryNode { Name = vox ? "VOX 铺面" : "KSM 铺面", Key = key, Count = songs.Length,
                    IsExpanded = true, Children = new List<LibraryNode>() };
                foreach (var group in songs.GroupBy(song => song.CollectionPath, StringComparer.OrdinalIgnoreCase)
                    .OrderBy(group => new DirectoryInfo(group.Key).Name, StringComparer.CurrentCultureIgnoreCase)
                    .ThenBy(group => group.Key, StringComparer.OrdinalIgnoreCase))
                {
                    var collection = new LibraryNode { Name = new DirectoryInfo(group.Key).Name, Folder = group.Key,
                        Key = key + "\0" + group.Key, Count = group.Count(), Children = new List<LibraryNode>() };
                    foreach (var song in group.OrderBy(song => song.Title, StringComparer.CurrentCultureIgnoreCase)
                        .ThenBy(song => song.Artist, StringComparer.CurrentCultureIgnoreCase))
                        collection.Children.Add(new LibraryNode { Name = song.Title, Key = song.Key,
                            Folder = song.SourceRoot, Song = song, Children = new List<LibraryNode>() });
                    root.Children.Add(collection);
                }
                roots.Add(root);
            }
            return roots;
        }

        public static IEnumerable<LibraryNode> Flatten(IEnumerable<LibraryNode> nodes)
        {
            foreach (var node in nodes)
            {
                yield return node;
                foreach (var child in Flatten(node.Children)) yield return child;
            }
        }
    }

    internal sealed class ScanPathsWindow
    {
        public readonly Window Window;
        public List<ScanPath> Paths { get; private set; }
        private readonly ObservableCollection<ScanPath> mods;
        private readonly ObservableCollection<ScanPath> ksm;
        public ScanPathsWindow(Window owner, IEnumerable<ScanPath> paths)
        {
            mods = new ObservableCollection<ScanPath>(paths.Where(p => p.Kind == "mod").Select(p => p.Copy()));
            ksm = new ObservableCollection<ScanPath>(paths.Where(p => p.Kind != "mod").Select(p => p.Copy()));
            foreach (var entry in ksm) entry.Kind = "ksm";
            Window = new Window { Owner = owner, Title = "歌曲扫描路径", Width = 780, Height = 590, MinWidth = 580, MinHeight = 440,
                WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false, Background = owner.Background,
                Foreground = owner.Foreground, FontFamily = owner.FontFamily, FontSize = 13, Resources = owner.Resources };
            Window.UseLayoutRounding = true;
            TextOptions.SetTextFormattingMode(Window, TextFormattingMode.Display);
            var layout = new DockPanel { Margin = new Thickness(20), Background = owner.Background };
            var note = new TextBlock { Text = "可添加多个文件夹，勾选需要扫描的路径。每次启动自动扫描启用的路径。",
                TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0,0,0,14), Foreground = Brushes.LightSlateGray };
            DockPanel.SetDock(note, Dock.Top); layout.Children.Add(note);
            var actions = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0,14,0,0) };
            var save = new Button { Content = "保存并扫描", IsDefault = true, Padding = new Thickness(16,7,16,7) };
            var cancel = new Button { Content = "取消", IsCancel = true, Margin = new Thickness(8,0,0,0), Padding = save.Padding };
            save.Click += (s,e) => { Paths = LibraryPaths.Normalize(mods.Concat(ksm)); Window.DialogResult = true; };
            actions.Children.Add(save); actions.Children.Add(cancel);
            DockPanel.SetDock(actions, Dock.Bottom); layout.Children.Add(actions);
            var grid = new Grid(); grid.RowDefinitions.Add(new RowDefinition()); grid.RowDefinitions.Add(new RowDefinition());
            var modSection = Section("歌曲 Mod 扫描 · VOX", "可选择单个 Mod，也可选择包含多个 Mod 的上层文件夹。", mods, "mod");
            var ksmSection = Section("KSM 铺面扫描 · KSH / KSON", "选择歌曲包或曲库文件夹，按添加的文件夹分组。", ksm, "ksm");
            modSection.Margin = new Thickness(0,0,0,14); Grid.SetRow(ksmSection,1);
            grid.Children.Add(modSection); grid.Children.Add(ksmSection); layout.Children.Add(grid); Window.Content = layout;
        }

        private FrameworkElement Section(string title, string hint, ObservableCollection<ScanPath> entries, string kind)
        {
            var panel = new DockPanel();
            var heading = new StackPanel { Margin = new Thickness(0,0,0,8) };
            heading.Children.Add(new TextBlock { Text = title, FontWeight = FontWeights.SemiBold, FontSize = 15 });
            heading.Children.Add(new TextBlock { Text = hint, Foreground = Brushes.LightSlateGray, FontSize = 12, Margin = new Thickness(0,4,0,0) });
            DockPanel.SetDock(heading,Dock.Top); panel.Children.Add(heading);
            var buttons = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0,7,0,0) };
            var add = new Button { Content = "添加文件夹…", Padding = new Thickness(10,4,10,4) };
            var change = new Button { Content = "修改路径…", Padding = add.Padding, Margin = new Thickness(7,0,0,0) };
            var remove = new Button { Content = "移除", Padding = add.Padding, Margin = change.Margin };
            buttons.Children.Add(add); buttons.Children.Add(change); buttons.Children.Add(remove);
            DockPanel.SetDock(buttons,Dock.Bottom); panel.Children.Add(buttons);
            var list = new ListBox { ItemsSource = entries, Background = new SolidColorBrush(Color.FromRgb(20,31,44)),
                Foreground = Window.Foreground, BorderBrush = new SolidColorBrush(Color.FromRgb(49,68,88)), Padding = new Thickness(4) };
            ScrollViewer.SetHorizontalScrollBarVisibility(list,ScrollBarVisibility.Disabled);
            list.ItemTemplate = (DataTemplate)XamlReader.Parse(
                "<DataTemplate xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation'><Grid Margin='2,5'><Grid.ColumnDefinitions><ColumnDefinition Width='Auto'/><ColumnDefinition Width='*'/></Grid.ColumnDefinitions>" +
                "<CheckBox IsChecked='{Binding Enabled,Mode=TwoWay}' VerticalAlignment='Center' Margin='0,0,8,0' ToolTip='启动时扫描此路径'/>" +
                "<TextBlock Grid.Column='1' Text='{Binding Path}' ToolTip='{Binding Path}' TextTrimming='CharacterEllipsis' VerticalAlignment='Center'/></Grid></DataTemplate>");
            var itemStyle = new Style(typeof(ListBoxItem)); itemStyle.Setters.Add(new Setter(Control.HorizontalContentAlignmentProperty,HorizontalAlignment.Stretch)); list.ItemContainerStyle = itemStyle;
            change.IsEnabled = remove.IsEnabled = false;
            list.SelectionChanged += (s,e) => change.IsEnabled = remove.IsEnabled = list.SelectedItem is ScanPath;
            add.Click += (s,e) => PickPath(entries,kind,list,false);
            change.Click += (s,e) => PickPath(entries,kind,list,true);
            remove.Click += (s,e) => { var entry = list.SelectedItem as ScanPath; if (entry != null) entries.Remove(entry); };
            panel.Children.Add(list); return panel;
        }

        private void PickPath(ObservableCollection<ScanPath> entries, string kind, ListBox list, bool replace)
        {
            var selected = list.SelectedItem as ScanPath;
            using (var dialog = new Forms.FolderBrowserDialog())
            {
                dialog.Description = kind == "mod" ? "选择 Mod 文件夹或多个 Mod 的上层目录" : "选择 KSH / KSON 歌曲包或曲库文件夹";
                dialog.ShowNewFolderButton = false;
                if (selected != null && Directory.Exists(selected.Path)) dialog.SelectedPath = selected.Path;
                if (dialog.ShowDialog(new NativeOwner(new WindowInteropHelper(Window).Handle)) != Forms.DialogResult.OK) return;
                string full = System.IO.Path.GetFullPath(dialog.SelectedPath);
                var existing = entries.FirstOrDefault(p => p.Path.TrimEnd('\\').Equals(full.TrimEnd('\\'),StringComparison.OrdinalIgnoreCase));
                if (existing != null)
                {
                    existing.Enabled = true;
                    if (replace && selected != null && !Object.ReferenceEquals(existing, selected)) entries.Remove(selected);
                    list.Items.Refresh(); list.SelectedItem = existing; return;
                }
                var entry = new ScanPath { Path = full, Kind = kind };
                if (replace && selected != null) entries[entries.IndexOf(selected)] = entry;
                else entries.Add(entry);
                list.SelectedItem = entry;
            }
        }

        private sealed class NativeOwner : Forms.IWin32Window
        {
            public IntPtr Handle { get; private set; }
            public NativeOwner(IntPtr handle) { Handle = handle; }
        }
    }
}
