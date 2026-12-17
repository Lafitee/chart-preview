using System;
using System.Collections;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;

internal static class VerifyCategorySelection
{
    const BindingFlags Flags = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
    static Assembly assembly;
    static object Make(string name) { return Activator.CreateInstance(assembly.GetType("ChartPreview."+name), true); }
    static object Get(object target,string name) {
        var f=target.GetType().GetField(name,Flags);
        return f!=null ? f.GetValue(target) : target.GetType().GetProperty(name,Flags).GetValue(target,null);
    }
    static void Set(object target,string name,object value) {
        var f=target.GetType().GetField(name,Flags);
        if(f!=null) f.SetValue(target,value); else target.GetType().GetProperty(name,Flags).SetValue(target,value,null);
    }
    static object Call(object target,string name,params object[] values) { return target.GetType().GetMethod(name,Flags).Invoke(target,values); }
    static object[] Items(object target) { return ((IEnumerable)target).Cast<object>().ToArray(); }
    static void Check(bool ok,string message) { if(!ok) throw new Exception(message); }
    static System.Collections.Generic.IEnumerable<T> Descendants<T>(DependencyObject root) where T:DependencyObject {
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(root);i++) {
            var child=VisualTreeHelper.GetChild(root,i);
            if(child is T) yield return (T)child;
            foreach(var item in Descendants<T>(child)) yield return item;
        }
    }
    static Button Action(TreeView tree,object node,bool include) {
        return Descendants<Button>(tree).Single(button=>Object.ReferenceEquals(button.DataContext,node) &&
            (string)button.Tag==(include?"CategoryBatchAll":"CategoryBatchClear"));
    }
    static object Song(string title,string collection,string extension) {
        var song=Make("Song");Set(song,"Title",title);Set(song,"Artist","Test");Set(song,"LevelText","10");
        Set(song,"SourceRoot",collection);Set(song,"CollectionPath",collection);
        var chart=Make("Chart");Set(chart,"Path",Path.Combine(collection,title+extension));
        var charts=(IList)Activator.CreateInstance(GetTypeField("Song","Charts"));charts.Add(chart);Set(song,"Charts",charts);
        Set(song,"IncludeInBatch",extension!=".vox");return song;
    }
    static Type GetTypeField(string type,string name) { return assembly.GetType("ChartPreview."+type).GetField(name).FieldType; }
    static bool Selected(object song) { return (bool)Get(song,"IncludeInBatch"); }
    static void Click(Button button) { button.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent,button)); }

    [STAThread]
    public static int Main() {
        try { Verify(); return 0; }
        catch(Exception e) { Console.Error.WriteLine(e);return 1; }
    }
    static void Verify() {
        string folder=AppDomain.CurrentDomain.BaseDirectory;
        string library=Path.Combine(folder,"KSM to SDVX.dll");
        assembly=Assembly.LoadFrom(File.Exists(library)?library:Path.Combine(folder,"KSM to SDVX.exe"));
        var app=new Application { ShutdownMode=ShutdownMode.OnExplicitShutdown };
        var controller=Make("PreviewWindow");var window=(Window)Get(controller,"Window");
        var scan=Make("ScanResult");var songs=(IList)Get(scan,"Songs");
        var a=Song("KSH Song",Path.Combine(folder,"A","同名分类"),".ksh");
        var b=Song("KSON Song",Path.Combine(folder,"A","同名分类"),".kson");
        var c=Song("Other Song",Path.Combine(folder,"B","同名分类"),".kson");
        var vox=Song("VOX Song",Path.Combine(folder,"Mod"),".vox");
        foreach(var item in new[]{a,b,c,vox}) {
            songs.Add(item);
            item.GetType().GetEvent("PropertyChanged").AddEventHandler(item,
                Delegate.CreateDelegate(typeof(PropertyChangedEventHandler),controller,"OnBatchSelectionChanged"));
        }
        Set(scan,"ChartCount",4);Set(controller,"scan",scan);Set(controller,"loadedDirectory",folder);
        var roots=assembly.GetType("ChartPreview.LibraryTree").GetMethod("Build").Invoke(null,new[]{scan});
        Set(controller,"libraryNodes",roots);
        var tree=(TreeView)window.FindName("Songs");tree.ItemsSource=(IEnumerable)roots;
        ((TextBlock)window.FindName("SongCount")).Text="4 首";
        var ksm=Items(roots).Single(n=>(string)Get(n,"Key")=="ksm");
        var native=Items(roots).Single(n=>(string)Get(n,"Key")=="vox");
        var groups=Items(Get(ksm,"Children"));var groupA=groups.Single(n=>Items(Get(n,"Children")).Length==2);
        var groupB=groups.Single(n=>Items(Get(n,"Children")).Length==1);
        Check((bool)Get(ksm,"CanBatchSelect") && !(bool)Get(native,"CanBatchSelect"),"KSM-only eligibility");
        var surface=(FrameworkElement)window.Content;window.Content=null;
        var host=new Border { Child=surface,Resources=window.Resources,Background=window.Background };
        System.Windows.Documents.TextElement.SetFontFamily(host,window.FontFamily);
        System.Windows.Documents.TextElement.SetFontSize(host,window.FontSize);
        System.Windows.Documents.TextElement.SetForeground(host,window.Foreground);
        Action layout=()=>{host.Measure(new Size(1450,900));host.Arrange(new Rect(0,0,1450,900));host.UpdateLayout();};
        Call(controller,"SetBatchVisible",true);layout();
        var count=(TextBlock)window.FindName("BatchCount");
        Check(count.Text=="已选 3 / 3","initial count excludes VOX");
        Check(((StackPanel)Action(tree,groupA,true).Parent).Visibility==Visibility.Visible,"category buttons visible in batch mode");
        Check(((StackPanel)Action(tree,native,true).Parent).Visibility==Visibility.Collapsed,"VOX header buttons hidden");
        Set(groupA,"IsExpanded",false);
        var clear=Action(tree,groupA,false);
        tree.RaiseEvent(new MouseButtonEventArgs(Mouse.PrimaryDevice,0,MouseButton.Left) {
            RoutedEvent=UIElement.PreviewMouseLeftButtonDownEvent,Source=clear });
        Check(!(bool)Get(groupA,"IsExpanded"),"button press must not expand category");
        Click(clear);
        Check(!Selected(a)&&!Selected(b)&&Selected(c)&&!Selected(vox)&&count.Text=="已选 1 / 3","category clear affects only its descendants");
        Click(Action(tree,groupA,true));
        Check(Selected(a)&&Selected(b)&&Selected(c)&&count.Text=="已选 3 / 3","collapsed category selects KSH and KSON");
        Click(Action(tree,groupB,false));
        Check(Selected(a)&&Selected(b)&&!Selected(c)&&count.Text=="已选 2 / 3","same folder name under another path remains isolated");
        Click(Action(tree,ksm,false));
        Check(!Selected(a)&&!Selected(b)&&!Selected(c)&&!Selected(vox)&&count.Text=="已选 0 / 3","KSM root clears all KSM");
        Click(Action(tree,ksm,true));Set(a,"IncludeInBatch",false);
        Check(count.Text=="已选 2 / 3","individual selection count still updates");
        Click(Action(tree,groupA,true));
        Check(count.Text=="已选 3 / 3" && Get(controller,"selectedSong")==null,"category action preserves preview selection");
        Call(controller,"SetCategoryBatchSelection",native,true);Check(!Selected(vox),"forced VOX action ignored");
        Set(controller,"exporting",true);Click(Action(tree,ksm,false));
        Check(Selected(a)&&Selected(b)&&Selected(c),"in-progress export blocks selection changes");Set(controller,"exporting",false);
        Call(controller,"SetBatchVisible",false);layout();
        Check(((StackPanel)Action(tree,groupA,true).Parent).Visibility==Visibility.Collapsed,"category actions hidden outside batch mode");
        Click(Action(tree,ksm,false));Check(Selected(a)&&Selected(b)&&Selected(c),"hidden action ignored outside batch mode");
        Call(controller,"SetBatchVisible",true);layout();
        var bitmap=new RenderTargetBitmap(1450,900,96,96,PixelFormats.Pbgra32);bitmap.Render(host);
        var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(new CroppedBitmap(bitmap,new Int32Rect(0,0,390,800))));
        using(var stream=File.Create(Path.Combine(folder,"分类批量选择.png")))encoder.Save(stream);
        File.WriteAllText(Path.Combine(folder,"分类全选验证结果.json"),new JavaScriptSerializer().Serialize(new {
            passed=true,collapsed_category=true,ksm_ksh_kson=true,vox_excluded=true,same_name_paths_isolated=true,
            root_selection=true,individual_selection=true,preview_and_expansion_preserved=true,busy_and_normal_mode_guard=true,
            full_conversion_or_game_started=false }));
        host.Child=null;window.Content=surface;window.Close();app.Shutdown();
        Console.WriteLine("Category selection, routed UI actions and boundaries passed");
    }
}
