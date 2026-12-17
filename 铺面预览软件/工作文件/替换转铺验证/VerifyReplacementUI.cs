using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

internal static class VerifyReplacementUI
{
    const BindingFlags Flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    static Assembly assembly;
    static object refreshPlan;
    static Type Type(string name) { return assembly.GetType("ChartPreview."+name); }
    static object Get(object target,string name) {
        var field=target.GetType().GetField(name,Flags);
        return field!=null?field.GetValue(target):target.GetType().GetProperty(name,Flags).GetValue(target,null);
    }
    static void Check(bool ok,string message) { if(!ok)throw new Exception(message); }
    static IEnumerable<T> Children<T>(DependencyObject root) where T:DependencyObject {
        foreach(object value in LogicalTreeHelper.GetChildren(root)) {
            var child=value as DependencyObject;if(child==null)continue;
            if(child is T)yield return (T)child;
            foreach(var descendant in Children<T>(child))yield return descendant;
        }
    }
    static object Plan(bool mixed,bool blocked=false) {
        var json=new JavaScriptSerializer();
        return json.Deserialize(json.Serialize(new {path="fixture",token="target",merge_token="sources",replace_token="assets",
            max_id=3071,next_id=3072,planned_songs=mixed?3:2,replace_count=blocked?0:2,replace_ids=new[]{2200,2201},
            replace_error=blocked?"旧铺面未包含在本次选择中":"",duplicates=new[]{new{title="Test",artist="Artist",ids=new[]{2200}},new{title="Test 2",artist="Artist",ids=new[]{2201}}},
            occupied=new[]{new{id=2200,title="Test",source="fixture"},new{id=3071,title="Reserved",source="fixture"}}}),Type("ExportResult"));
    }
    static void Render(Window window,string file,int width,int height) {
        var surface=(FrameworkElement)window.Content;window.Content=null;
        var host=new Border {Child=surface,Background=window.Background,Resources=window.Resources};
        System.Windows.Documents.TextElement.SetFontFamily(host,window.FontFamily);
        System.Windows.Documents.TextElement.SetFontSize(host,window.FontSize);
        System.Windows.Documents.TextElement.SetForeground(host,window.Foreground);
        host.Measure(new Size(width,height));host.Arrange(new Rect(0,0,width,height));host.UpdateLayout();
        var bitmap=new RenderTargetBitmap(width,height,96,96,PixelFormats.Pbgra32);bitmap.Render(host);
        var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bitmap));
        using(var stream=File.Create(file))encoder.Save(stream);
        host.Child=null;window.Content=surface;
    }
    public static Task<T> Reload<T>(string reserved) { return Task.FromResult((T)refreshPlan); }
    static object Numbers(Window owner,object plan,bool skip,bool replace) {
        var resultType=Type("ExportResult");
        var taskType=typeof(Task<>).MakeGenericType(resultType);
        var delegateType=typeof(Func<,>).MakeGenericType(typeof(string),taskType);
        refreshPlan=plan;
        var reload=Delegate.CreateDelegate(delegateType,typeof(VerifyReplacementUI).GetMethod("Reload").MakeGenericMethod(resultType));
        return Activator.CreateInstance(Type("SongNumberWindow"),new object[]{owner,plan,3,skip,reload,replace});
    }
    static void AcceptWithoutDisplaying(object numbers,int first) {
        try { ((Task)numbers.GetType().GetMethod("Accept",Flags).Invoke(numbers,null)).GetAwaiter().GetResult(); }
        catch(InvalidOperationException) {
            // WPF cannot close a dialog that was never shown. Selection is set
            // only after the real refresh, range checks and preference save.
            Check(Get(numbers,"Selection")!=null,"accept reached confirmation without a visible dialog");
        }
        Check((int)Get(Get(numbers,"Selection"),"StartId")==first,"accepted new ID allocation");
    }
    [STAThread] public static int Main() {
        try {
            string folder=AppDomain.CurrentDomain.BaseDirectory;
            File.WriteAllText(Path.Combine(folder,"编号设置.json"),"{\"Version\":1,\"Automatic\":true,\"StartId\":2000,\"ManualReservedText\":\"\"}");
            string library=Path.Combine(folder,"KSM to SDVX.dll");
            assembly=Assembly.LoadFrom(File.Exists(library)?library:Path.Combine(folder,"KSM to SDVX.exe"));
            var application=new Application {ShutdownMode=ShutdownMode.OnExplicitShutdown};
            var controller=Activator.CreateInstance(Type("PreviewWindow"),true);
            var owner=(Window)Get(controller,"Window");
            Check(owner.Title=="KSM to SDVX","renamed application window");
            new System.Windows.Interop.WindowInteropHelper(owner).EnsureHandle();
            var create=controller.GetType().GetMethod("CreateDuplicateDialog",Flags);
            var dialog=(Window)create.Invoke(controller,new object[]{Plan(false),new Action<string>(value=>{})});
            var buttons=Children<Button>(dialog).ToArray();
            Check(buttons.Select(b=>b.Content.ToString()).SequenceEqual(new[]{"跳过重复","替换已有转铺","仍然追加副本","取消"}),"four duplicate choices");
            Check(buttons[1].IsEnabled,"replacement enabled for verified identities");
            Render(dialog,Path.Combine(folder,"重复歌曲选项.png"),660,360);
            var blocked=(Window)create.Invoke(controller,new object[]{Plan(false,true),new Action<string>(value=>{})});
            Check(!Children<Button>(blocked).Single(b=>b.Content.ToString()=="替换已有转铺").IsEnabled,"partial selection disables replacement");
            Check(Children<TextBlock>(blocked).Any(t=>t.Text.Contains("未包含")),"explain blocked replacement");
            var only=Numbers(owner,Plan(false),false,true);
            Check(((RadioButton)Get(only,"seventh")).IsChecked==true,"old settings default to VII");
            ((RadioButton)Get(only,"sixth")).IsChecked=true;
            Check((int)Get(only,"Count")==0,"replacement-only uses zero new IDs");
            Check(!((TextBox)Get(only,"startId")).IsEnabled && !((CheckBox)Get(only,"automatic")).IsEnabled,"replacement-only ID entry disabled at maximum");
            Check(((TextBlock)Get(only,"range")).Text.Contains("无需分配"),"maximum ID does not invalidate replacement-only plan");
            Check(((TextBlock)Get(only,"summary")).Text.Contains("2200, 2201"),"replacement IDs shown");
            Render((Window)Get(only,"Window"),Path.Combine(folder,"仅替换编号.png"),800,670);
            AcceptWithoutDisplaying(only,2000);
            Check((int)Get(Get(only,"Selection"),"DifficultyGeneration")==6,"VI saved in replacement-only mode");
            var mixed=Numbers(owner,Plan(true),false,true);
            Check(((RadioButton)Get(mixed,"sixth")).IsChecked==true,"VI survives reopening");
            ((RadioButton)Get(mixed,"seventh")).IsChecked=true;
            Check((int)Get(mixed,"Count")==1,"mixed plan allocates only new songs");
            ((CheckBox)Get(mixed,"automatic")).IsChecked=false;((TextBox)Get(mixed,"startId")).Text="2300";
            AcceptWithoutDisplaying(mixed,2300);
            Check((int)Get(Get(mixed,"Selection"),"DifficultyGeneration")==7,"VII restored in mixed mode");
            var skip=Numbers(owner,Plan(true),true,false);Check((int)Get(skip,"Count")==1,"skip count unchanged");
            var add=Numbers(owner,Plan(true),false,false);Check((int)Get(add,"Count")==3,"add count unchanged");
            File.WriteAllText(Path.Combine(folder,"替换界面验证结果.json"),new JavaScriptSerializer().Serialize(new {
                passed=true,four_duplicate_choices=true,incomplete_selection_disabled=true,reused_ids_shown=true,
                replacement_only_at_id_limit=true,mixed_new_count=true,confirmation_and_refresh=true,skip_and_add_preserved=true,visible_windows_or_game_opened=false}));
            foreach(var item in new[]{only,mixed,skip,add})((Window)Get(item,"Window")).Close();
            dialog.Close();blocked.Close();owner.Close();application.Shutdown();
            Console.WriteLine("Replacement options and new-ID allocation UI passed");return 0;
        } catch(Exception error) {Console.Error.WriteLine(error);return 1;}
    }
}
