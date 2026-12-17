using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Collections;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

class VerifyTabs
{
    const BindingFlags Flags=BindingFlags.Instance|BindingFlags.NonPublic|BindingFlags.Public;
    static void Check(bool ok,string description) {if(!ok) throw new Exception(description);}
    static IEnumerable<T> Find<T>(DependencyObject o) where T:DependencyObject {
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(o);i++){
            var v=VisualTreeHelper.GetChild(o,i);
            if(v is T t)yield return t;
            foreach(var child in Find<T>(v))yield return child;
        }
    }
    [STAThread] static void Main(string[] args){
        var app=new Application{ShutdownMode=ShutdownMode.OnExplicitShutdown};
        var asm=Assembly.LoadFrom(Path.Combine(AppContext.BaseDirectory,"KSM to SDVX.dll"));
        var type=asm.GetType("ChartPreview.PreviewWindow");
        var controller=Activator.CreateInstance(type,true);
        var window=(Window)type.GetField("Window",Flags).GetValue(controller);
        var list=(ListBox)window.FindName("Difficulties");
        var surface=(FrameworkElement)window.Content;window.Content=null;
        var host=new Border{Child=surface,Resources=window.Resources,Background=window.Background,UseLayoutRounding=true};
        TextOptions.SetTextFormattingMode(host,TextFormattingMode.Display);
        System.Windows.Documents.TextElement.SetForeground(host,window.Foreground);
        System.Windows.Documents.TextElement.SetFontSize(host,window.FontSize);
        System.Windows.Documents.TextElement.SetFontFamily(host,window.FontFamily);
        var chartType=asm.GetType("ChartPreview.Chart");
        var songType=asm.GetType("ChartPreview.Song");
        string[] names={"NOVICE","ADVANCED","EXHAUST","INFINITE","MAXIMUM"};
        string[] authors={"Mio","星の海と空をつなぐとても長い名前のチーム","CyanLD vs. NoraKz (feat. KSHRAM)","Another extremely long author name for the test","铺师联合制作组 / This name must not wrap\r\nsecond line"};
        foreach(int count in new[]{5,1,4}){
            var song=Activator.CreateInstance(songType);
            var charts=(IList)Activator.CreateInstance(songType.GetField("Charts").FieldType);
            for(int i=count-1;i>=0;i--){
                object c=Activator.CreateInstance(chartType);
                void Set(string key,object val)=>chartType.GetField(key).SetValue(c,val);
                Set("Difficulty",count==1?names[2]:names[i]);Set("Level",count==1?18d:6d+i*3);
                Set("Author",count==1?authors[2]:authors[i]);Set("Title","JUSTITIA");Set("Artist","Preview");Set("BpmText","80–290");
                Set("Path",i+(count==5?".vox":".ksh"));charts.Add(c);
            }
            songType.GetField("Charts").SetValue(song,charts);
            type.GetMethod("ShowSong",Flags).Invoke(controller,new[]{song});
            foreach(int width in new[]{1463,870,1190,1750}){
                for(int pass=0;pass<3;pass++){
                    host.Measure(new Size(width,810));host.Arrange(new Rect(0,0,width,810));host.UpdateLayout();
                    Dispatcher.CurrentDispatcher.Invoke(()=>{},DispatcherPriority.ApplicationIdle);
                }
                var buttons=Find<ListBoxItem>(list).ToArray();
                var scroll=Find<ScrollViewer>(list).First();
                Check(buttons.Length==count,"button count");
                Check(buttons.Select(b=>b.TranslatePoint(new Point(),list).Y).Distinct().Count()==1,"single row");
                Check(buttons.All(b=>b.ActualHeight<40),"no multi-line chip");
                Check(buttons.All(b=>b.ToolTip?.ToString().Contains("Lv.")==true),"tooltip");
                Check(buttons.All(b=>Find<TextBlock>(b).First().Text.Contains("Lv.")),"level visible");
                Check(count!=5 || buttons.All(b=>Find<TextBlock>(b).Last().Text.Contains("VOX")),"VOX markers");
                Console.WriteLine($"count={count} width={width} cap={list.Tag} overflow={scroll.ScrollableWidth} height={list.ActualHeight}");
                if(width>=1190 || count==1)Check(scroll.ScrollableWidth<0.01,"unexpected overflow");
                var point=list.TranslatePoint(new Point(),host);
                var visual=new DrawingVisual();
                using(var dc=visual.RenderOpen()){
                    dc.DrawRectangle(new VisualBrush(host){Stretch=Stretch.Fill},null,new Rect(-point.X+12,-point.Y+90,width,810));
                }
                var image=new RenderTargetBitmap((int)list.ActualWidth+24,152,96,96,PixelFormats.Pbgra32);image.Render(visual);
                var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(image));
                using var file=File.Create(Path.Combine(args[0],$"tabs-{count}-{width}.png"));encoder.Save(file);
            }
        }
        window.Close();app.Shutdown();
    }
}
