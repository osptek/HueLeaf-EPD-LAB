using System.Windows.Automation;
using System.Windows.Controls.Primitives;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Microsoft.Win32;
using System.Diagnostics;
using System.Globalization;

namespace HueLeaf.Desktop;
public partial class MainWindow : Window
{
    readonly Session session=new();
    JsonNode Doc=new JsonObject();
    JsonNode Status=new JsonObject();
    Locations storage=Locations.Read();
    string current="home";
    long gen;
    bool checking,ready,leaving,verifying;
    const string Ink="#18262D",Muted="#586973",Accent="#007861",Line="#DAE2E4",Tint="#DCF1EA";
    readonly Dictionary<string,Button> navigation=new();
    readonly ScrollViewer viewport=new(){VerticalScrollBarVisibility=ScrollBarVisibility.Auto,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled};
    readonly TextBlock statusText=new(),projectName=new(),where=new(),endpoint=new(),revLabel=new();
    readonly DispatcherTimer clock=new(){Interval=TimeSpan.FromSeconds(2)};
    readonly Dictionary<string,(string name,string icon)> routes=new(){
        ["home"]=("工作台","E80F"),["wave"]=("波形编辑","E9F9"),["multi"]=("多轨编排","E8FD"),["compare"]=("参数扫描","E9E9"),["movie"]=("动画编排","E714"),
        ["palette"]=("图像色表","E790"),
        ["models"]=("模型管理","E8F1"),["train"]=("训练模型","E9D9"),["predict"]=("显色预测","E9D2"),["exchange"]=("外部求解","E8AB"),
        ["opt"]=("光学采集","E722"),["time"]=("运行记录","E81C"),["results"]=("成果展示","E91B"),["library"]=("历史归档","E8B7"),["settings"]=("设置","E713")
    };
    static readonly Dictionary<string,SolidColorBrush> colors=new();
    public Brush BrushOf(string hex){
        if(!colors.TryGetValue(hex,out var b)){b=new((Color)ColorConverter.ConvertFromString(hex));b.Freeze();colors[hex]=b;}
        return b;
    }
    public TextBlock Txt(string text,double size=14,string? ink=null,bool bold=false)=>new(){
        Text=text,FontSize=size,Foreground=BrushOf(ink??Ink),FontWeight=bold?FontWeights.SemiBold:FontWeights.Normal,
        VerticalAlignment=VerticalAlignment.Center,TextWrapping=TextWrapping.Wrap};
    TextBlock Mono(string text,double size=14,string? ink=null,bool bold=false){
        var t=Txt(text,size,ink,bold);t.FontFamily=new FontFamily("Cascadia Mono, Consolas, Microsoft YaHei UI");return t;
    }
    TextBlock IconText(string icon,string color=Muted,double size=16)=>new(){
        Text=char.ConvertFromUtf32(Convert.ToInt32(icon,16)),FontFamily=new FontFamily("Segoe Fluent Icons, Segoe MDL2 Assets"),FontSize=size,Foreground=BrushOf(color),VerticalAlignment=VerticalAlignment.Center};
    public Button Btn(string text,Action click,bool primary=false){
        var b=new Button{Content=text,VerticalAlignment=VerticalAlignment.Center};
        if(primary){b.Background=b.BorderBrush=BrushOf(Accent);b.Foreground=Brushes.White;b.FontWeight=FontWeights.SemiBold;}
        b.Click+=(_,_)=>click();AutomationProperties.SetName(b,text);return b;
    }
    Button IconButton(string glyph,string hint,Action onClick,bool dark=false){
        var b=Btn(hint,onClick);b.Content=IconText(glyph,dark?"#C2D8DF":Muted);b.ToolTip=hint;
        b.Background=b.BorderBrush=Brushes.Transparent;b.Padding=new Thickness(5);b.MinWidth=31;return b;
    }
    public Border Card(UIElement child,double pad=16)=>new(){Child=child,CornerRadius=new CornerRadius(8),Padding=new Thickness(pad),
        Background=Brushes.White,BorderThickness=new Thickness(1),BorderBrush=BrushOf(Line),SnapsToDevicePixels=true};
    public StackPanel Stack(params UIElement[] items){
        var st=new StackPanel();
        foreach(var x in items)st.Children.Add(new Border{Child=x,Margin=new Thickness(0,st.Children.Count==0?0:12,0,0)});
        return st;
    }
    public WrapPanel Row(params UIElement[] items){
        var row=new WrapPanel{VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(0,-3,-8,-3)};
        foreach(var c in items)row.Children.Add(new Border{Child=c,Margin=new Thickness(0,3,8,3),VerticalAlignment=VerticalAlignment.Center});
        return row;
    }
    public Grid Two(UIElement left,UIElement right,double rightWidth=320){
        var g=new Grid();
        g.ColumnDefinitions.Add(new(){Width=new GridLength(1,GridUnitType.Star)});
        g.ColumnDefinitions.Add(new(){Width=new GridLength(14)});
        g.ColumnDefinitions.Add(new(){Width=new GridLength(rightWidth)});
        g.Children.Add(left);Grid.SetColumn(right,2);g.Children.Add(right);return g;
    }
    Grid Split(UIElement left,UIElement right){
        var g=new Grid();g.ColumnDefinitions.Add(new());g.ColumnDefinitions.Add(new(){Width=GridLength.Auto});
        g.Children.Add(left);Grid.SetColumn(right,1);g.Children.Add(right);return g;
    }
    public UIElement Page(string title,UIElement content,params UIElement[] tools){
        var label=Txt(title,23,Ink,true);label.MinHeight=38;
        var commands=Row(tools);commands.MaxWidth=Math.Max(500,(ActualWidth>0?ActualWidth:Width)-450);
        return Stack(Split(label,commands),content);
    }
    public TextBox Input(string text,double width=140)=>new(){Text=text,Width=width,VerticalAlignment=VerticalAlignment.Center,FontSize=13};
    public ComboBox Choice(string[] items,int selected=0,double width=150)=>new(){ItemsSource=items,SelectedIndex=selected,Width=width,VerticalAlignment=VerticalAlignment.Center,FontSize=13};
    public void Note(string text){statusText.Text=text;statusText.ToolTip=text;}
    public async Task Guard(Func<Task> action){
        try{await action();}
        catch(Exception e){Note(e.Message);App.Log(e);if(verifying)throw;MessageBox.Show(this,e.Message,"HueLeaf EPD Lab Community",MessageBoxButton.OK,MessageBoxImage.Information);}
    }
    static string Str(JsonNode? n,string fallback="—")=>n?.ToString()??fallback;
    bool Confirm(string message,string title="确认")=>MessageBox.Show(this,message,title,MessageBoxButton.OKCancel,MessageBoxImage.Question,MessageBoxResult.Cancel)==MessageBoxResult.OK;
    public Task<JsonNode> Api(string op,object? args=null)=>session.Call(op,args);
    public async Task ReloadDoc(){Doc=await Api("document");UpdateTitle();}
    public async Task SaveDoc(string key,JsonNode value){
        if(gen!=(await Api("status"))["storageGeneration"]!.GetValue<long>())throw new InvalidOperationException("存储目录已更换，请重载工作区");
        int previous=Doc["rev"]!.GetValue<int>();
        var saved=await Api("save",new{key,value,rev=previous});
        var fresh=await Api("document");
        if(fresh["rev"]!.ToString()!=saved["rev"]!.ToString())throw new InvalidOperationException("保存后工程已有新修订，请重新载入");
        Doc=fresh;UpdateTitle();Note("已保存 · r"+saved["rev"]);
    }
    public async Task<string> Upload(string filePath){
        if(new FileInfo(filePath).Length>128*1024*1024)throw new IOException("单个素材上限 128 MiB");
        var data=Convert.ToBase64String(await File.ReadAllBytesAsync(filePath));
        return (await Api("upload",new{ext=Path.GetExtension(filePath).TrimStart('.'),data}))["file"]!.ToString();
    }
    public async Task Export(string key,string fileName){
        var picker=new SaveFileDialog{FileName=Path.GetFileName(fileName),InitialDirectory=storage.Results,OverwritePrompt=true,DefaultExt=Path.GetExtension(fileName)};
        if(picker.ShowDialog(this)!=true)return;
        var z=await Api("download",new{kind=key});
        await File.WriteAllBytesAsync(picker.FileName,Convert.FromBase64String(z["data"]!.ToString()));
        Note("已导出 · "+Path.GetFileName(picker.FileName));
    }
    void UpdateTitle(){
        if(Doc["project"]==null)return;
        projectName.Text=Str(Doc["project"]?["name"]);revLabel.Text="r"+Doc["rev"];
        Title="HueLeaf EPD Lab Community   ·   "+projectName.Text;
    }
    public void Navigate(string id){
        if(!routes.ContainsKey(id))return;
        playbackTimer.Stop();

        current=id;where.Text=routes[id].name;
        foreach(var (key,b) in navigation){
            bool on=id==key;
            b.Background=on?BrushOf(Tint):Brushes.Transparent;
            b.Foreground=BrushOf(on?Accent:Ink);b.FontWeight=on?FontWeights.SemiBold:FontWeights.Normal;
            ((TextBlock)((StackPanel)b.Content).Children[0]).Foreground=BrushOf(on?Accent:Muted);
        }
        viewport.Content=id switch{
            "wave"=>WavePage(),"compare"=>ComparePage(),"exchange"=>ExchangePage(),"opt"=>OptPage(),
            "movie"=>MoviePage(),"multi"=>MultiPage(),"palette"=>PalettePage(),
            "models"=>ModelPage(),"train"=>TrainPage(),"predict"=>PredictPage(),
            "time"=>RecordsPage(),"results"=>ResultsPage(),
            "library"=>LibraryPage(),"settings"=>SettingsPage(),_=>Workbench()
        };
        viewport.ScrollToHome();
    }
    public MainWindow(){
        Width=1440;Height=960;MinWidth=1090;MinHeight=670;
        var screen=SystemParameters.WorkArea;
        Width=Math.Min(Width,screen.Width*.97);Height=Math.Min(Height,screen.Height*.96);
        WindowStartupLocation=WindowStartupLocation.CenterScreen;Title="HueLeaf EPD Lab Community";
        FontFamily=new FontFamily("Segoe UI, Microsoft YaHei UI");FontSize=13;UseLayoutRounding=true;Foreground=BrushOf(Ink);
        TextOptions.SetTextFormattingMode(this,TextFormattingMode.Display);
        Background=BrushOf("#F3F5F6");
        var grid=new Grid{Background=Background};
        grid.ColumnDefinitions.Add(new(){Width=new(191)});grid.ColumnDefinitions.Add(new());
        grid.RowDefinitions.Add(new(){Height=new(55)});grid.RowDefinitions.Add(new());grid.RowDefinitions.Add(new(){Height=new(30)});
        void Put(UIElement u,int r,int c,int span=1){Grid.SetRow(u,r);Grid.SetColumn(u,c);Grid.SetColumnSpan(u,span);grid.Children.Add(u);}
        Border surface(UIElement content,Thickness edge,Thickness pad,string bg="#FFFFFF")=>new(){Child=content,Background=BrushOf(bg),BorderThickness=edge,BorderBrush=BrushOf(Line),Padding=pad};
        var logo=new Image{Source=Logo(),Width=30,Height=30};Icon=logo.Source;
        var brand=new StackPanel{Orientation=Orientation.Horizontal,VerticalAlignment=VerticalAlignment.Center};
        brand.Children.Add(logo);brand.Children.Add(Txt("  HueLeaf",18,Ink,true));brand.Children.Add(Txt(" EPD Lab",15,Accent));
        Put(surface(brand,new(0,0,1,1),new(17,0,0,0)),0,0);
        projectName.MaxWidth=225;projectName.TextTrimming=TextTrimming.CharacterEllipsis;projectName.VerticalAlignment=where.VerticalAlignment=revLabel.VerticalAlignment=VerticalAlignment.Center;
        where.FontWeight=FontWeights.SemiBold;revLabel.Foreground=BrushOf(Muted);
        var toolbar=Row(IconButton("E710","新建工程",()=>NewProject()),IconButton("E838","打开工程",()=>_=Guard(OpenProject)),projectName,revLabel,Txt(" / ",14,Muted),where);
        var connect=Btn("设备",()=>_=Guard(Devices));connect.ToolTip="连接设备";endpoint.Foreground=BrushOf(Muted);endpoint.VerticalAlignment=VerticalAlignment.Center;
        Put(surface(Split(toolbar,Row(IconButton("E721","查找页面 · Ctrl+K",GoToPage),IconButton("E897","帮助",Help),endpoint,connect,IconButton("E71A","停止实验",()=>_=Guard(StopRun)))),
            new(0,0,0,1),new(17,0,23,0)),0,1);
        var left=new DockPanel();
        var nav=new StackPanel();
        foreach(var (key,v) in routes){
            if(key is "wave" or "models" or "opt"){
                var heading=Txt(key=="wave"?"编排":key=="models"?"模型":"实验",12,Muted);
                heading.Margin=new(13,13,0,5);nav.Children.Add(heading);
            }
            var b=Btn(v.name,()=>{if(ready)Navigate(key);});
            b.HorizontalContentAlignment=HorizontalAlignment.Left;b.Padding=new(12,0,0,0);
            b.Height=35;b.Margin=new(0,1,0,1);b.BorderBrush=b.Background=Brushes.Transparent;
            var strip=new StackPanel{Orientation=Orientation.Horizontal};strip.Children.Add(IconText(v.icon));
            strip.Children.Add(new TextBlock{Text=v.name,FontSize=14,Margin=new(12,0,0,0),VerticalAlignment=VerticalAlignment.Center});
            b.Content=strip;navigation[key]=b;
            if(key=="settings"){DockPanel.SetDock(b,Dock.Bottom);left.Children.Add(b);}else nav.Children.Add(b);
        }
        left.Children.Add(new ScrollViewer{VerticalScrollBarVisibility=ScrollBarVisibility.Auto,Content=nav});
        Put(surface(left,new(0,0,1,0),new(11,13,11,10),"#FAFBFB"),1,0);
        viewport.Padding=new(24,18,24,22);
        Put(viewport,1,1);
        statusText.TextTrimming=TextTrimming.CharacterEllipsis;statusText.Foreground=BrushOf(Muted);statusText.VerticalAlignment=VerticalAlignment.Center;statusText.FontSize=12;
        Put(surface(Split(statusText,Row(Txt("社区版   ·   E6   240 × 240",12,Muted),Txt("·   HLUT/1   ·   2.0.0",12,Muted))),
            new(0,1,0,0),new(18,0,22,0),"#FAFBFB"),2,0,2);
        Content=grid;
        Loaded+=async(_,_)=>{if(!verifying&&!ready)await Guard(Initialize);};
        Closing+=(_,e)=>{if(!verifying&&!leaving&&(WaveDirty||MediaDirty)&&!Confirm("放弃未保存的修改？","退出")){e.Cancel=true;return;}leaving=true;clock.Stop();playbackTimer.Stop();};
        Closed+=(_,_)=>session.Dispose();
        clock.Tick+=async(_,_)=>await Poll();
        PreviewKeyDown+=(_,e)=>{
            if(!ready)return;
            if(Keyboard.Modifiers==ModifierKeys.Control){
                switch(e.Key){case Key.K:GoToPage();break;case Key.N:NewProject();break;case Key.O:_=Guard(OpenProject);break;default:return;}e.Handled=true;
            }else if(e.Key==Key.F5){_=Guard(ReloadWorkspace);e.Handled=true;}
        };
    }
    static DrawingImage Logo(){
        var d=new DrawingGroup();
        using(var c=d.Open()){
            c.DrawRoundedRectangle(new SolidColorBrush(Color.FromRgb(8,126,105)),null,new Rect(0,0,40,40),11,11);
            c.DrawGeometry(new SolidColorBrush(Color.FromRgb(157,237,209)),null,Geometry.Parse("M8 26V15C8 9 16 7 31 7v12c0 10-7 14-18 14l4-6z"));
            c.DrawGeometry(null,new Pen(Brushes.White,2.6){LineJoin=PenLineJoin.Round},Geometry.Parse("M5 23h8v-8h6v10h6v-7h10"));
            c.DrawGeometry(null,new Pen(new SolidColorBrush(Color.FromRgb(8,126,105)),2.2),Geometry.Parse("M8 26h6v-8h2v10h12"));
        }
        d.Freeze();return new DrawingImage(d);
    }
}
