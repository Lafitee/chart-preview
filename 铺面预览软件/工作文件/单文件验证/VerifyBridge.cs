using System;
using System.Collections;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

internal static class VerifyBridge
{
    const BindingFlags Flags=BindingFlags.Instance|BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic;
    static Assembly assembly;
    static JavaScriptSerializer json=new JavaScriptSerializer {MaxJsonLength=Int32.MaxValue};
    static void Check(bool value,string message) {if(!value)throw new Exception(message);}
    static object Get(object target,string name) {
        var field=target.GetType().GetField(name,Flags);
        return field!=null?field.GetValue(target):target.GetType().GetProperty(name,Flags).GetValue(target,null);
    }
    static object[] Items(object value) {return ((IEnumerable)value).Cast<object>().ToArray();}
    static bool Equivalent(object first,object second) {
        if(first==null||second==null)return first==second;
        var a=first as IDictionary;var b=second as IDictionary;
        if(a!=null||b!=null) {
            if(a==null||b==null||a.Count!=b.Count)return false;
            foreach(var key in a.Keys)if(!b.Contains(key)||!Equivalent(a[key],b[key]))return false;
            return true;
        }
        if(first is object[]||second is object[]) {
            var x=first as object[];var y=second as object[];
            return x!=null&&y!=null&&x.Length==y.Length&&x.Zip(y,Equivalent).All(v=>v);
        }
        if(first is string||first is bool)return first.Equals(second);
        return Convert.ToDecimal(first)==Convert.ToDecimal(second);
    }
    static object Export(object payload,string directory) {
        var type=assembly.GetType("ChartPreview.SongExport");
        var task=(Task)type.GetMethod("RunCore",Flags).Invoke(null,new object[]{directory,payload,null});
        task.GetAwaiter().GetResult();return task.GetType().GetProperty("Result").GetValue(task,null);
    }
    [STAThread] static int Main(string[] args) {
        try {
            string home=AppDomain.CurrentDomain.BaseDirectory,root=args[0],target=Path.Combine(root,"bridge_mod");
            string managed=Path.Combine(home,"KSM to SDVX.dll");
            assembly=Assembly.LoadFrom(File.Exists(managed)?managed:Path.Combine(home,"KSM to SDVX.exe"));
            var scanner=assembly.GetType("ChartPreview.Library");
            var scan=scanner.GetMethod("Scan",new[]{typeof(string)}).Invoke(null,new object[]{root});
            var songs=Items(Get(scan,"Songs"));Check(songs.Length==1,"KSH/KSON scanner merged song");
            Check(Items(Get(songs[0],"Charts")).Length==2,"all difficulties scanned");
            Check(Items(Get(songs[0],"Charts")).Max(c=>(double)Get(c,"Level"))==18.7,"fractional KSH level preview");
            var source=Items(Get(songs[0],"Charts")).Select(c=>new{path=(string)Get(c,"Path"),root=(string)Get(c,"SourceRoot")}).ToArray();
            var requested=new[]{new{title="Bridge Song",artist="Test",root=root,charts=source}};
            var plan=Export(new{action="plan",root=root,target=target,songs=requested},root);
            var converted=Export(new{root=root,target=target,songs=requested,start_id=2400,token=(string)Get(plan,"token"),
                id_token=(string)Get(plan,"id_token"),merge_token=(string)Get(plan,"merge_token")},root);
            Check((int)Get(converted,"charts")==2,"C# bridge converted both charts using embedded Python");
            var native=scanner.GetMethod("Scan",new[]{typeof(string)}).Invoke(null,new object[]{target});
            var nativeSongs=Items(Get(native,"Songs"));Check(nativeSongs.Length==1,"VOX collection scanned");
            Check(Items(Get(nativeSongs[0],"Charts")).All(c=>(bool)Get(c,"IsVox")),"VOX previews marked correctly");
            Check(Items(Get(nativeSongs[0],"Charts")).Max(c=>(double)Get(c,"Level"))==18.7,"VII VOX preview");
            string six=Path.Combine(root,"bridge_vi");
            Export(new{root=root,target=six,songs=requested,start_id=2450,difficulty_generation=6},root);
            var vi=Items(Get(scanner.GetMethod("Scan",new[]{typeof(string)}).Invoke(null,new object[]{six}),"Songs"));
            Check(Items(Get(vi.Single(),"Charts")).Select(c=>(double)Get(c,"Level")).OrderBy(n=>n).SequenceEqual(new[]{7.0,18.0}),"VI VOX preview");
            var parsed=(System.Collections.Generic.Dictionary<string,object>)json.DeserializeObject("{\"points\":[[0,[1,2]],240],\"level\":18.5,\"large\":2147483648}");
            Check(parsed["points"] is object[] && ((object[])parsed["points"])[0] is object[],"untyped nested graph arrays preserved");
            if(args.Length>1) {
                foreach(var pair in new[]{new[]{"转铺设置.json","CameraPreferences"},new[]{"编号设置.json","SongNumberPreferences"},new[]{"歌曲扫描路径.json","PathSettings"}}) {
                    string text=File.ReadAllText(Path.Combine(args[1],pair[0]));
                    var before=(IDictionary)json.DeserializeObject(text);
                    var value=json.Deserialize(text,assembly.GetType("ChartPreview."+pair[1]));
                    var after=(IDictionary)json.DeserializeObject(json.Serialize(value));
                    foreach(var key in before.Keys)Check(after.Contains(key)&&Equivalent(before[key],after[key]),"existing setting preserved: "+pair[0]);
                }
            }
            var application=new Application {ShutdownMode=ShutdownMode.OnExplicitShutdown};
            var controller=Activator.CreateInstance(assembly.GetType("ChartPreview.PreviewWindow"),true);
            var window=(Window)Get(controller,"Window");
            var surface=(FrameworkElement)window.Content;window.Content=null;
            var host=new Border {Child=surface,Resources=window.Resources,Background=window.Background};
            System.Windows.Documents.TextElement.SetForeground(host,window.Foreground);
            System.Windows.Documents.TextElement.SetFontFamily(host,window.FontFamily);
            System.Windows.Documents.TextElement.SetFontSize(host,window.FontSize);
            host.Measure(new Size(1440,900));host.Arrange(new Rect(0,0,1440,900));host.UpdateLayout();
            var bitmap=new RenderTargetBitmap(1440,900,96,96,PixelFormats.Pbgra32);bitmap.Render(host);
            var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bitmap));
            using(var stream=File.Create(Path.Combine(home,"自包含界面.png")))encoder.Save(stream);
            var view=(FrameworkElement)Activator.CreateInstance(assembly.GetType("ChartPreview.ChartView"),true);
            view.GetType().GetMethod("Show").Invoke(view,new[]{Items(Get(nativeSongs[0],"Charts"))[0],(object)6});
            view.GetType().GetMethod("SetViewport").Invoke(view,new object[]{1200.0,0.0});
            view.Measure(new Size(1200,700));view.Arrange(new Rect(0,0,1200,700));view.UpdateLayout();
            var chartBitmap=new RenderTargetBitmap(1200,700,96,96,PixelFormats.Pbgra32);chartBitmap.Render(view);
            var chartEncoder=new PngBitmapEncoder();chartEncoder.Frames.Add(BitmapFrame.Create(chartBitmap));
            using(var stream=File.Create(Path.Combine(home,"自包含VOX预览.png")))chartEncoder.Save(stream);
            host.Child=null;window.Content=surface;window.Close();application.Shutdown();
            File.WriteAllText(Path.Combine(home,"桥接验证结果.json"),json.Serialize(new {passed=true,ksh_kson_scan=true,
                embedded_python_csharp_bridge=true,vox_preview=true,untyped_json_compatible=true,wpf_layout_and_chart_render=true,
                runtime=Environment.Version.ToString(),existing_settings_schema_compatible=args.Length>1,visible_window_or_game_started=false}));
            Console.WriteLine("Embedded runtime C# export bridge and KSH/KSON/VOX scanner passed");return 0;
        }catch(Exception error){Console.Error.WriteLine(error);return 1;}
    }
}
