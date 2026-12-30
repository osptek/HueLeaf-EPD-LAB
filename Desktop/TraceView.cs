using System.Globalization;
using System.Windows.Media;
using System.Windows.Controls.Primitives;
using System.Windows.Threading;
using System.Windows.Automation;
using Microsoft.Win32;

namespace HueLeaf.Desktop;

internal sealed class TraceView : FrameworkElement
{
    public double[][] Values=[];
    public int CursorIndex;
    public string Code="";
    public int Zoom=1;
    public Action<int>? OnSeek;
    double left=46,right;
    int first,take;
    static readonly string[] series=["#62DFCF","#FF818D","#FFD169","#98BBFF"];
    public TraceView(){
        Cursor=Cursors.Cross;Focusable=true;
        MouseLeftButtonDown+=(_,e)=>{Focus();CaptureMouse();Seek(e.GetPosition(this).X);};
        MouseMove+=(_,e)=>{if(IsMouseCaptured)Seek(e.GetPosition(this).X);};
        MouseLeftButtonUp+=(_,_)=>ReleaseMouseCapture();
        KeyDown+=(_,e)=>{
            if(e.Key is Key.Left or Key.Right or Key.Home or Key.End){
                OnSeek?.Invoke(e.Key switch{Key.Home=>0,Key.End=>Values.Length-1,Key.Left=>CursorIndex-1,_=>CursorIndex+1});e.Handled=true;
            }
        };
        AutomationProperties.SetName(this,"逐扫轨迹，按方向键定位");
    }
    void Seek(double x){if(right>left&&take>0)OnSeek?.Invoke(first+Math.Clamp((int)((x-left)/(right-left)*take),0,take-1));}
    static Brush ColorOf(string s){var c=new SolidColorBrush((Color)ColorConverter.ConvertFromString(s));c.Freeze();return c;}
    protected override void OnRender(DrawingContext d){
        int n=Values.Length;if(n==0||ActualWidth<200||ActualHeight<90)return;
        var ink=ColorOf("#A6B9C0");var grid=new Pen(ColorOf("#314149"),1);var zero=new Pen(ColorOf("#50636B"),1);
        var dots=new Pen(ColorOf("#425259"),1){DashStyle=DashStyles.Dot};
        double h=ActualHeight;right=ActualWidth-15;
        double top=10,bottom=h-(Code.Length==n?76:32);
        take=Math.Min(n,Math.Max(2,(n+Zoom-1)/Zoom));
        if(Zoom==1||CursorIndex<first||CursorIndex>=first+take||first+take>n)first=Math.Clamp(CursorIndex-take/2,0,n-take);
        double X(double j)=>left+(j-first+.5)*(right-left)/take;
        var vv=Values.Skip(first).Take(take).SelectMany(v=>v).Where(double.IsFinite).ToArray();
        var range=vv;
        double max=range.DefaultIfEmpty(20).Max(),min=range.DefaultIfEmpty(-20).Min();
        var step=new double[]{1,2,5,10,20,25,50,100,150,250,500,1000,5000,10000,50000}.First(v=>v>=Math.Max(1,(Math.Max(0,max)-Math.Min(0,min))/6));
        min=Math.Min(0,Math.Floor(min/step)*step);max=Math.Max(step,Math.Ceiling(max/step)*step);
        double Y(double v)=>top+(max-v)/(max-min)*(bottom-top);
        void Label(string s,double x,double y,double align=.5,Brush? brush=null){
            var ft=new FormattedText(s,CultureInfo.CurrentCulture,FlowDirection.LeftToRight,new Typeface("Consolas, Microsoft YaHei UI"),12.5,brush??ink,VisualTreeHelper.GetDpi(this).PixelsPerDip);
            d.DrawText(ft,new Point(x-align*ft.Width,y-ft.Height/2));
        }
        d.DrawRectangle(Brushes.Transparent,null,new Rect(0,0,ActualWidth,h));
        for(double v=min;v<=max;v+=step){d.DrawLine(v==0?zero:grid,new(left,Y(v)),new(right,Y(v)));Label(v.ToString("0"),left-9,Y(v),1);}
        var stride=new[]{1,2,5,10,15,20,30,50,100,200,300,500,1000,2000}.FirstOrDefault(v=>v*(right-left)/take>=52,2000);
        var cx=X(CursorIndex);var xlab=Math.Clamp(cx,left+13,right-15);
        for(int i=first;i<first+take;i++){
            if((i+1)%stride==0||i==first||i==first+take-1){
                if(i>first&&i<first+take-1&&(X(i)-left<35||right-X(i)<35))continue;
                d.DrawLine(dots,new(X(i),top),new(X(i),bottom));
                if(Math.Abs(xlab-X(i))>32)Label((i+1).ToString(),X(i),bottom+14);
            }
        }
        void Plot(Func<int,double> get,string color,bool dashed=false){
            var stroke=ColorOf(color);var pen=new Pen(stroke,dashed?1.45:1.85){LineJoin=PenLineJoin.Round};
            if(dashed)pen.DashStyle=DashStyles.Dash;
            var geo=new StreamGeometry();
            using(var c=geo.Open()){
                bool drawing=false;
                for(int j=first;j<first+take;j++){
                    var v=get(j);if(!double.IsFinite(v)){drawing=false;continue;}
                    var p=new Point(X(j),Y(v));if(!drawing)c.BeginFigure(p,false,false);else c.LineTo(p,true,true);drawing=true;
                }
            }
            geo.Freeze();d.DrawGeometry(null,pen,geo);
            if(!dashed&&double.IsFinite(get(CursorIndex)))d.DrawEllipse(stroke,new Pen(ColorOf("#142127"),1.3),new(cx,Y(get(CursorIndex))),4,4);
        }
        for(int j=0;j<3;j++)Plot(i=>Values[i][j],series[j]);
        if(Code.Length==n){
            double y=bottom+50;d.DrawLine(zero,new(left,y),new(right,y));Label("槽",left-10,y,1);
            var wave=new StreamGeometry();int[] rank=[-1,-2,1,0,-3,3,2,-2];
            using(var c=wave.Open()){
                for(int i=first;i<first+take;i++){
                    var k=Code[i]-'0';if(k is <0 or >7)continue;
                    var a=new Point(X(i-.5),y-5*rank[k]);
                    if(i==first)c.BeginFigure(a,false,false);else c.LineTo(a,true,true);
                    if(k==1){c.LineTo(new(X(i),a.Y),true,true);a.Y=y+15;c.LineTo(new(X(i),a.Y),true,true);}
                    c.LineTo(new(X(i+.5),a.Y),true,true);
                }
            }
            d.DrawGeometry(null,new Pen(ink,1.25),wave);
        }
        d.DrawLine(new Pen(Brushes.White,1){DashStyle=DashStyles.Dash},new(cx,top-4),new(cx,h-5));
        d.DrawRoundedRectangle(Brushes.White,null,new(xlab-17,bottom+4,34,20),3,3);Label((CursorIndex+1).ToString(),xlab,bottom+14,.5,ColorOf("#102126"));
    }
}

public partial class MainWindow
{
    readonly DispatcherTimer playbackTimer=new(){Interval=TimeSpan.FromMilliseconds(37)};
    EventHandler? tick;
    static string Pair(string code,int i)=>code[i]=='3'?"HOLD":string.Join("·",OrderedPairs[code[i]-'0']);
    static string Number(double value)=>double.IsFinite(value)?value.ToString("0.00",CultureInfo.InvariantCulture):"—";
    Border TracePanel(TraceView chart,string label,Action<int> refresh,int start){
        int n=chart.Values.Length;
        var legends=new[]{Mono("",14,"#65DFCE"),Mono("",14,"#FF8996"),Mono("",14,"#FFD064")};

        var caption=Mono("",14,"#DBEBEF");
        Button Dark(string title,Action cmd,bool active=false){
            var b=Btn(title,cmd);b.Padding=new(11,4,11,4);b.MinHeight=29;
            b.Foreground=BrushOf(active?"#FFFFFF":"#B1C5CD");b.Background=BrushOf(active?"#364850":"#15242B");b.BorderBrush=b.Background;return b;
        }

        var slide=new Slider{Template=(ControlTemplate)FindResource("TraceTrack"),Minimum=1,Maximum=n,IsSnapToTickEnabled=true,TickFrequency=1,IsMoveToPointEnabled=true,VerticalAlignment=VerticalAlignment.Center,Foreground=BrushOf("#83E4CB")};
        AutomationProperties.SetName(slide,"逐扫定位");
        var player=Dark("▶",()=>{if(playbackTimer.IsEnabled)playbackTimer.Stop();else playbackTimer.Start();},true);
        player.ToolTip="播放 / 暂停";player.Foreground=BrushOf("#112727");player.Background=BrushOf("#9BE6D4");
        bool changing=false;
        void Seek(int index){
            int i=chart.CursorIndex=Math.Clamp(index,0,n-1);
            changing=true;slide.Value=i+1;changing=false;
            for(int j=0;j<3;j++)legends[j].Text=new[]{"ΔL* ","Δa* ","Δb* "}[j]+Number(chart.Values[i][j]);
            caption.Text=$"{i+1:D3} / {n} 扫　{Pair(chart.Code,i)}";
            chart.InvalidateVisual();refresh(i);
        }
        var zoom=Dark("1×",()=>{});zoom.ToolTip="重置";
        void Zoom(int z){chart.Zoom=Math.Clamp(z,1,8);zoom.Content=chart.Zoom+"×";chart.InvalidateVisual();}
        zoom.Click+=(_,_)=>Zoom(1);
        var top=Split(Row(Txt(label,16,"#F0FAFD",true)),Row(IconButton("E738","缩小",()=>Zoom(chart.Zoom/2),true),zoom,IconButton("E710","放大",()=>Zoom(chart.Zoom*2),true)));
        var ctrl=new DockPanel();
        var play=Row(IconButton("E892","上一扫",()=>Seek(chart.CursorIndex-1),true),player,IconButton("E893","下一扫",()=>Seek(chart.CursorIndex+1),true),caption);
        DockPanel.SetDock(play,Dock.Left);ctrl.Children.Add(play);slide.Margin=new(22,0,0,0);ctrl.Children.Add(slide);
        chart.OnSeek=Seek;
        slide.ValueChanged+=(_,_)=>{if(!changing)Seek((int)slide.Value-1);};
        void Start(){
            if(tick!=null)playbackTimer.Tick-=tick;
            tick=(_,_)=>{
                if(chart.CursorIndex==n-1){playbackTimer.Stop();player.Content="▶";return;}
                Seek(chart.CursorIndex+1);
            };
            playbackTimer.Tick+=tick;
        }
        player.Click+=(_,_)=>{Start();if(playbackTimer.IsEnabled&&chart.CursorIndex==n-1)Seek(0);player.Content=playbackTimer.IsEnabled?"Ⅱ":"▶";};
        chart.Unloaded+=(_,_)=>playbackTimer.Stop();
        Seek(start);
        return new Border{Background=BrushOf("#142127"),CornerRadius=new(8),Padding=new(18,15,18,13),
            Child=Stack(top,Row(legends[0],Txt("  "),legends[1],Txt("  "),legends[2]),chart,ctrl)};
    }
}
