using System;
using System.IO;
using System.Collections;
using System.Linq;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

class MeasurePreview
{
    const BindingFlags Flags = BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance|BindingFlags.Static;
    static object Field(object obj,string name) => obj.GetType().GetField(name,Flags).GetValue(obj);
    static object Call(object obj,string name,params object[] args) => obj.GetType().GetMethod(name,Flags).Invoke(obj,args);
    static void Check(bool ok,string message) { if(!ok)throw new Exception(message); }
    [STAThread] static void Main(string[] args)
    {
        var app=new Application{ShutdownMode=ShutdownMode.OnExplicitShutdown};
        var assembly=Assembly.LoadFrom(Path.Combine(AppContext.BaseDirectory,"KSM to SDVX.dll"));
        var chart=assembly.GetType("ChartPreview.Library").GetMethod("Read",Flags).Invoke(null,new object[]{new FileInfo(args[0])});
        var measures=(IList)Field(chart,"Measures");
        var controller=Activator.CreateInstance(assembly.GetType("ChartPreview.PreviewWindow"),true);
        var window=(Window)Field(controller,"Window");
        var view=(FrameworkElement)Field(controller,"chartView");
        var toggle=(CheckBox)window.FindName("EqualMeasures");
        Check(toggle.IsChecked==true,"default mode");
        ((ScrollViewer)window.FindName("ChartScroll")).Content=null;
        int w=1106,h=516;
        Action<int,int> layout=(n,first)=>{
            Call(view,"Show",chart,n);
            Call(view,"SetViewport",0d,(double)w);
            double offset=(double)Call(view,"OffsetForMeasure",first);
            Call(view,"SetViewport",offset,(double)w);
            view.Measure(new Size(view.Width,h));view.Arrange(new Rect(0,0,view.Width,h));view.UpdateLayout();
        };
        foreach(int count in new[]{2,3,4,6,8,12})
        {
            for(int start=0;start<measures.Count;start+=count*9)
            {
                layout(count,start);
                for(int m=start;m<Math.Min(start+9*count,measures.Count);m++){
                    double a=(double)Field(measures[m],"Start"),b=(double)Field(measures[m],"End");
                    int first=m/count*count,last=Math.Min(first+count,measures.Count);
                    foreach(double f in new[]{0.0,.25,.5,.75,1.0})
                        Check(Math.Abs((double)Call(view,"MeasurePosition",a+(b-a)*f,first,last)-(m-first+f))<1e-7,"bad position "+m);
                }
            }
        }
        foreach(bool equal in new[]{true,false})
        {
            toggle.IsChecked=equal;toggle.RaiseEvent(new RoutedEventArgs(CheckBox.ClickEvent));
            Check((bool)view.GetType().GetProperty("EqualMeasures").GetValue(view)==equal,"toggle event");
            layout(2,16);
            var visual=new DrawingVisual();
            using(var dc=visual.RenderOpen()){
                dc.DrawRectangle(Brushes.Black,null,new Rect(0,0,w,h));
                dc.PushTransform(new TranslateTransform(-(double)Call(view,"OffsetForMeasure",16),0));
                dc.DrawDrawing(VisualTreeHelper.GetDrawing(view));dc.Pop();
            }
            var bmp=new RenderTargetBitmap(w,h,96,96,PixelFormats.Pbgra32);bmp.Render(visual);
            var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bmp));
            using(var file=File.Create(Path.Combine(args[1],equal?"小节等高.png":"按拍数显示.png")))encoder.Save(file);
            var pixels=new byte[w*h*4];bmp.CopyPixels(pixels,w*4,0);
            var tops=Enumerable.Range(0,9).Select(i=>Enumerable.Range(0,h).First(y=>pixels[(y*w+49+120*i)*4]>5)).ToArray();
            Check(equal ? tops.Distinct().Count()==1 && tops[0]<=18 : tops.Distinct().Count()>=3,"column heights");
            Console.WriteLine("Equal="+equal+" top rows="+String.Join(",",tops));
        }
        Console.WriteLine("Passed: "+measures.Count+" measures at all six densities.");
        window.Close();app.Shutdown();
    }
}
