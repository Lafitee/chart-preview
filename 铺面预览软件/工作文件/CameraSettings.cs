using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace ChartPreview
{
    internal sealed class CameraPreferences
    {
        public int Version { get; set; }
        public bool RebuildAutoTilt { get; set; }
        public double AutoTiltGain { get; set; }
        public double ManualTiltGain { get; set; }
        public double PitchGain { get; set; }
        public double ZoomGain { get; set; }
        public double AutoSmoothingMs { get; set; }
        public bool ScrollEffects { get; set; }
        public double SideGain { get; set; }
        public double SplitGain { get; set; }
        public double RotationGain { get; set; }
        public bool LimitPitchZoom { get; set; }

        public CameraPreferences()
        {
            Version = 2; RebuildAutoTilt = true;
            AutoTiltGain = ManualTiltGain = .6;
            PitchGain = ZoomGain = .25;
            AutoSmoothingMs = 100;
            ScrollEffects = true;
            SideGain = SplitGain = RotationGain = 1;
            LimitPitchZoom = true;
        }

        internal static string SettingsFile
        { get { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "转铺设置.json"); } }

        private static bool ValidGain(double value)
        { return !Double.IsNaN(value) && !Double.IsInfinity(value) && value >= 0 && value <= 1.5; }

        public bool IsValid()
        {
            return Version == 2 && ValidGain(AutoTiltGain) && ValidGain(ManualTiltGain) &&
                ValidGain(PitchGain) && ValidGain(ZoomGain) && ValidGain(SideGain) && ValidGain(SplitGain) &&
                ValidGain(RotationGain) && !Double.IsNaN(AutoSmoothingMs) &&
                !Double.IsInfinity(AutoSmoothingMs) && AutoSmoothingMs >= 0 && AutoSmoothingMs <= 300;
        }

        public static CameraPreferences Read()
        {
            try
            {
                if (File.Exists(SettingsFile))
                {
                    var value = new JavaScriptSerializer().Deserialize<CameraPreferences>(File.ReadAllText(SettingsFile, Encoding.UTF8));
                    if (value != null && value.Version == 1)
                    {
                        value.Version = 2;
                        if (value.IsValid())
                        {
                            value.PitchGain = Math.Min(value.PitchGain, .25);
                            value.ZoomGain = Math.Min(value.ZoomGain, .25);
                            value.LimitPitchZoom = true;
                            RunLog.Info("升级镜头设置：俯仰和缩放最多 25%，启用极端幅度保护；其他设置保留");
                        }
                    }
                    if (value == null || !value.IsValid()) throw new FormatException("转铺镜头设置格式或范围无效");
                    return value;
                }
            }
            catch (Exception e)
            {
                if (!(e is IOException) && !(e is UnauthorizedAccessException) && !(e is ArgumentException) &&
                    !(e is FormatException) && !(e is InvalidOperationException) && !(e is System.Security.SecurityException)) throw;
                RunLog.Error("读取转铺镜头设置失败，使用默认值", e);
            }
            return new CameraPreferences();
        }

        public void Save()
        {
            if (!IsValid()) throw new FormatException("转铺镜头设置超出范围");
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

        public Dictionary<string, object> ToRequest()
        {
            return new Dictionary<string, object> {
                {"rebuild_auto_tilt", RebuildAutoTilt}, {"auto_tilt_gain", AutoTiltGain},
                {"manual_tilt_gain", ManualTiltGain}, {"pitch_gain", PitchGain},
                {"zoom_gain", ZoomGain}, {"auto_smoothing_ms", AutoSmoothingMs}, {"scroll_effects", ScrollEffects},
                {"side_gain", SideGain}, {"split_gain", SplitGain}, {"rotation_gain", RotationGain},
                {"camera_comfort_limits", LimitPitchZoom}
            };
        }
    }

    internal sealed class CameraSettingsWindow
    {
        public readonly Window Window;
        private readonly CheckBox rebuild;
        private readonly CheckBox scrolling;
        private readonly CheckBox comfort;
        private readonly Slider autoGain, manualGain, pitchGain, zoomGain, smoothing;
        private readonly Slider sideGain, splitGain, rotationGain;

        public CameraSettingsWindow(Window owner, CameraPreferences value)
        {
            Window = new Window { Owner = owner, Title = "转铺镜头与演出设置", Width = 610,
                Height = Math.Min(740, Math.Max(500, SystemParameters.WorkArea.Height - 28)),
                MinWidth = 520, MinHeight = 500, WindowStartupLocation = WindowStartupLocation.CenterOwner,
                Background = new SolidColorBrush(Color.FromRgb(19, 28, 41)), Foreground = Brushes.White,
                FontFamily = new FontFamily("Microsoft YaHei UI"), FontSize = 13, ShowInTaskbar = false };
            Window.Resources.MergedDictionaries.Add(owner.Resources);
            var root = new DockPanel { Margin = new Thickness(24) };
            Window.Content = root;
            var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right,
                Margin = new Thickness(0, 18, 0, 0) };
            DockPanel.SetDock(buttons, Dock.Bottom); root.Children.Add(buttons);
            var defaults = new Button { Content = "恢复默认", Margin = new Thickness(0, 0, 9, 0), Padding = new Thickness(12, 7, 12, 7) };
            var cancel = new Button { Content = "取消", IsCancel = true, Margin = new Thickness(0, 0, 9, 0), Padding = new Thickness(12, 7, 12, 7) };
            var save = new Button { Content = "保存", IsDefault = true, Padding = new Thickness(18, 7, 18, 7) };
            buttons.Children.Add(defaults); buttons.Children.Add(cancel); buttons.Children.Add(save);
            var content = new StackPanel();
            root.Children.Add(new ScrollViewer { Content = content, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled });
            content.Children.Add(new TextBlock { Text = "转铺后的镜头与轨道演出", FontSize = 22, FontWeight = FontWeights.SemiBold });
            content.Children.Add(Note("侧倾默认 60%；俯仰和缩放默认 25%，并限制极端幅度。设置用于下一次单曲或批量转铺。"));
            rebuild = new CheckBox { Content = "按源铺面重建自动侧倾（可调整强度）", Margin = new Thickness(0, 15, 0, 4), Foreground = Brushes.White };
            content.Children.Add(rebuild);
            content.Children.Add(Note("重建会保留普通 / 放大 / 保持模式的强度区别，镜头跟随铺面轨迹。取消后使用原版自动预设，自动强度和平滑不生效。"));
            autoGain = AddSlider(content, "自动侧倾强度", 150, "%", 100);
            manualGain = AddSlider(content, "手动侧倾强度", 150, "%", 100);
            smoothing = AddSlider(content, "自动侧倾平滑", 300, " ms", 1);
            pitchGain = AddSlider(content, "上沿俯仰（zoom_top）", 150, "%", 100);
            zoomGain = AddSlider(content, "远近缩放（zoom_bottom）", 150, "%", 100);
            comfort = new CheckBox { Content = "限制极端俯仰与缩放（保持轨道可读）", Foreground = Brushes.White,
                Margin = new Thickness(0, 14, 0, 4), ToolTip = "平滑压缩过大的俯仰和缩放，避免轨道过扁、过窄或镜头过近。关闭后按所选强度完整输出；侧倾及特殊旋转不受此限制。" };
            content.Children.Add(comfort);
            sideGain = AddSlider(content, "横移（实验性）", 150, "%", 100);
            splitGain = AddSlider(content, "中央分裂", 150, "%", 100);
            rotationGain = AddSlider(content, "独立角度旋转", 150, "%", 100);
            content.Children.Add(Note("新增三项默认 100%，0% 可分别关闭。横移需确认目标游戏是否支持；分裂与旋转使用原版演出近似，幅度仍需按实际画面校准。"));
            scrolling = new CheckBox { Content = "保留铺面滚速演出（停顿 / 倒流 / 突现）", Foreground = Brushes.White,
                Margin = new Thickness(0, 16, 0, 4), ToolTip = "独立于镜头强度，保留音乐与判定时序；关闭后使用常规滚动。" };
            content.Children.Add(scrolling);
            content.Children.Add(Note("0% 关闭对应变化。100% 使用原映射幅度，开启保护时俯仰和缩放的峰值仍受限制。平滑只影响自动侧倾；手动瞬切、旋转与摇摆事件不作平滑。"));
            rebuild.Checked += (s, e) => EnableAutomatic();
            rebuild.Unchecked += (s, e) => EnableAutomatic();
            defaults.Click += (s, e) => Load(new CameraPreferences());
            save.Click += (s, e) => {
                try
                {
                    Selected.Save();
                    RunLog.Info("保存转铺镜头设置 · " + new JavaScriptSerializer().Serialize(Selected.ToRequest()));
                    Window.DialogResult = true;
                }
                catch (Exception error)
                {
                    if (!(error is IOException) && !(error is UnauthorizedAccessException) && !(error is System.Security.SecurityException)) throw;
                    RunLog.Error("保存转铺镜头设置失败", error);
                    MessageBox.Show(Window, error.Message, "无法保存镜头设置", MessageBoxButton.OK, MessageBoxImage.Error);
                }
            };
            Load(value);
        }

        private static TextBlock Note(string text)
        {
            return new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap, Foreground = new SolidColorBrush(Color.FromRgb(163, 181, 199)),
                Margin = new Thickness(0, 7, 8, 3), FontSize = 12, LineHeight = 20 };
        }

        private static Slider AddSlider(Panel panel, string label, double maximum, string unit, double multiplier)
        {
            var grid = new Grid { Margin = new Thickness(0, 13, 8, 0) };
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(175) });
            grid.ColumnDefinitions.Add(new ColumnDefinition());
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(64) });
            var title = new TextBlock { Text = label, VerticalAlignment = VerticalAlignment.Center };
            var slider = new Slider { Minimum = 0, Maximum = maximum, TickFrequency = 1, IsSnapToTickEnabled = true,
                IsMoveToPointEnabled = true, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 12, 0), Tag = multiplier };
            var display = new TextBlock { HorizontalAlignment = HorizontalAlignment.Right, VerticalAlignment = VerticalAlignment.Center };
            slider.ValueChanged += (s, e) => display.Text = Math.Round(slider.Value) + unit;
            display.Text = "0" + unit;
            Grid.SetColumn(slider, 1); Grid.SetColumn(display, 2);
            grid.Children.Add(title); grid.Children.Add(slider); grid.Children.Add(display); panel.Children.Add(grid);
            return slider;
        }

        private void EnableAutomatic()
        { autoGain.IsEnabled = smoothing.IsEnabled = rebuild.IsChecked == true; }

        private void Load(CameraPreferences value)
        {
            autoGain.Value = value.AutoTiltGain * 100; manualGain.Value = value.ManualTiltGain * 100;
            pitchGain.Value = value.PitchGain * 100; zoomGain.Value = value.ZoomGain * 100;
            sideGain.Value = value.SideGain * 100; splitGain.Value = value.SplitGain * 100;
            rotationGain.Value = value.RotationGain * 100;
            smoothing.Value = value.AutoSmoothingMs; rebuild.IsChecked = value.RebuildAutoTilt;
            scrolling.IsChecked = value.ScrollEffects;
            comfort.IsChecked = value.LimitPitchZoom;
            EnableAutomatic();
        }

        public CameraPreferences Selected
        {
            get { return new CameraPreferences { RebuildAutoTilt = rebuild.IsChecked == true,
                AutoTiltGain = autoGain.Value / 100, ManualTiltGain = manualGain.Value / 100,
                PitchGain = pitchGain.Value / 100, ZoomGain = zoomGain.Value / 100, AutoSmoothingMs = smoothing.Value,
                SideGain = sideGain.Value / 100, SplitGain = splitGain.Value / 100, RotationGain = rotationGain.Value / 100,
                ScrollEffects = scrolling.IsChecked == true, LimitPitchZoom = comfort.IsChecked == true }; }
        }
    }

    internal sealed partial class PreviewWindow
    {
        private Button cameraSettingsButton;
        private void InitializeCameraSettings()
        {
            cameraSettingsButton = Find<Button>("CameraSettings");
            cameraSettingsButton.Click += (s, e) => new CameraSettingsWindow(Window, CameraPreferences.Read()).Window.ShowDialog();
        }
    }
}
