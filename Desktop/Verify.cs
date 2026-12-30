using System.Windows.Media.Imaging;
using System.Windows.Threading;
using System.Text.Json;
using System.Windows.Automation;

namespace HueLeaf.Desktop;
public partial class MainWindow
{
    internal async Task Verify(string output){
        verifying=true;Directory.CreateDirectory(output);var report=new List<object>();
        await Initialize();
        var icon=new DrawingVisual();
        using(var d=icon.RenderOpen()) d.DrawImage(Logo(),new Rect(0,0,256,256));
        var iconImage=new RenderTargetBitmap(256,256,96,96,PixelFormats.Pbgra32);iconImage.Render(icon);
        var png=new PngBitmapEncoder();png.Frames.Add(BitmapFrame.Create(iconImage));
        using(var temp=new MemoryStream()){
            png.Save(temp);using var dest=new BinaryWriter(File.Create(Path.Combine(output,"leaf.ico")));
            dest.Write(new byte[]{0,0,1,0,1,0,0,0,0,0,1,0,32,0});dest.Write((int)temp.Length);dest.Write(22);dest.Write(temp.ToArray());
        }
        var root=(FrameworkElement)Content;
        void Shot(string name,int width,int height){
            root.Width=width;root.Height=height;
            root.Measure(new Size(width,height));root.Arrange(new Rect(0,0,width,height));root.UpdateLayout();
            var bitmap=new RenderTargetBitmap(width,height,96,96,PixelFormats.Pbgra32);
            bitmap.Render(root);
            var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bitmap));
            using var f=File.Create(Path.Combine(output,name+".png"));encoder.Save(f);
            report.Add(new{name,width,height,extent=viewport.ExtentWidth,scrollHeight=viewport.ExtentHeight});
        }
        foreach(var item in routes.Keys){
            Navigate(item);root.Measure(new Size(1440,915));root.Arrange(new Rect(0,0,1440,915));root.UpdateLayout();
            await Dispatcher.InvokeAsync(()=>{},DispatcherPriority.ApplicationIdle);
            await Task.Delay(item is "palette" or "exchange"?700:100);
            Shot(item,1440,915);Shot(item+"-compact",1090,690);
        }
        await File.WriteAllTextAsync(Path.Combine(output,"windows.json"),JsonSerializer.Serialize(report));
        session.Dispose();
    }
}
