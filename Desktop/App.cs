global using System;
global using System.IO;
global using System.Linq;
global using System.Collections.Generic;
global using System.Text.Json.Nodes;
global using System.Threading.Tasks;
global using System.Windows;
global using System.Windows.Controls;
global using System.Windows.Input;
global using System.Windows.Media;
global using HueLeaf.Lab;
using System.Windows.Markup;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using System.Threading;
using System.Diagnostics;

namespace HueLeaf.Desktop;
public sealed class App:Application
{
    [STAThread] public static int Main(string[] args)
    {
        var test=args.Contains("--verify-ui");
        if(test&&(args.Length!=2||string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("HUELEAF_CE_HOME"))))return 3;
        using var single=new Mutex(true,@"Local\"+Session.Key+"-GUI",out var leader);
        if(!leader){
            foreach(var other in Process.GetProcessesByName("HueLeaf EPD Lab Community"))
                if(other.Id!=Environment.ProcessId && other.MainWindowHandle!=0){ShowWindow(other.MainWindowHandle,9);SetForegroundWindow(other.MainWindowHandle);break;}
            return 0;
        }
        try{
            var app=new App{ShutdownMode=ShutdownMode.OnExplicitShutdown};
            var uri=new Uri("/HueLeaf EPD Lab Community;component/Style.xaml",UriKind.Relative);
            app.Resources.MergedDictionaries.Add(new ResourceDictionary{Source=uri});
            app.DispatcherUnhandledException+=(o,e)=>{Log(e.Exception);e.Handled=true;if(test)app.Shutdown(2);
                else MessageBox.Show(e.Exception.Message,"HueLeaf EPD Lab Community",MessageBoxButton.OK,MessageBoxImage.Warning);};
            var window=new MainWindow();
            app.MainWindow=window;
            if(test){
                app.Startup+=async(_,_)=>{try{await window.Verify(args.Last());app.Shutdown(0);}catch(Exception e){Log(e);app.Shutdown(1);}};
            }else{
                window.Closed+=(_,_)=>app.Shutdown();
                window.Show();
            }
            return app.Run();
        }catch(Exception e){Log(e);if(!test)MessageBox.Show(e.Message,"HueLeaf EPD Lab Community");return 1;}
    }
    public static void Log(Exception e){
        try{Directory.CreateDirectory(Locations.Root);File.AppendAllText(Path.Combine(Locations.Root,"desktop.log"),DateTime.Now+"\n"+e+"\n");}catch(IOException){}
    }
    [System.Runtime.InteropServices.DllImport("user32")] static extern bool SetForegroundWindow(nint handle);
    [System.Runtime.InteropServices.DllImport("user32")] static extern bool ShowWindow(nint handle,int command);
}
