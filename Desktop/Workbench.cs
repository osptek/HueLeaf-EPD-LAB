using System.Globalization;
using System.Windows.Automation;
using System.Windows.Controls.Primitives;

namespace HueLeaf.Desktop;

/// <summary>Compare logical levels. Horizontal distance is in LUT time units, not milliseconds.</summary>
internal sealed class TrackPreview : FrameworkElement
{
    readonly Pulse[][] lanes;
    readonly int begin,selected;
    readonly double step;
    readonly int units;
    readonly Action<int> pick;
    static readonly string[] colors=["#69DECB","#FFCC69","#82B4F5","#FA8589","#C2A1FA","#E694CE"];
    static readonly Typeface font=new("Consolas, Microsoft YaHei UI");
    public TrackPreview(WaveSession session,Action<int> choose){
        pick=choose;selected=session.Group;
        begin=selected/5*5;
        lanes=session.Groups.Skip(begin).Take(5).Select(x=>Pulse.Read(x!["wave"]!)).ToArray();
        units=Math.Max(1,session.Widths.Max());step=Math.Min(116,345.0/lanes.Length);
        Height=step*lanes.Length+45;Cursor=Cursors.Hand;ClipToBounds=true;
        AutomationProperties.SetName(this,"各组逻辑电平。横轴为时间单位 t。");
        MouseLeftButtonUp+=(_,e)=>{
            int j=(int)Math.Floor((e.GetPosition(this).Y-7)/step);
            if(j>=0&&j<lanes.Length)pick(j+begin);
        };
    }
    static SolidColorBrush ColorOf(string hex){
        var color=new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex));color.Freeze();return color;
    }
    protected override void OnRender(DrawingContext dc){
        base.OnRender(dc);
        double a=44,b=ActualWidth-18;
        if(b<a+18)return;
        double bottom=7+step*lanes.Length;
        dc.DrawRectangle(Brushes.Transparent,null,new Rect(RenderSize));
        dc.DrawRoundedRectangle(ColorOf("#20333A"),null,new Rect(0,7+(selected-begin)*step,ActualWidth,step),4,4);
        var grid=new Pen(ColorOf("#34464F"),1);
        var baseLine=new Pen(ColorOf("#41565E"),1);
        var fg=ColorOf("#B5C8D0");
        double X(int n)=>a+(b-a)*n/units;
        void Label(string text,double x,double y,Brush ink,double size=12){
            var ft=new FormattedText(text,CultureInfo.InvariantCulture,FlowDirection.LeftToRight,font,size,ink,VisualTreeHelper.GetDpi(this).PixelsPerDip);
            dc.DrawText(ft,new Point(x-ft.Width/2,y-ft.Height/2));
        }
        int tick=new[]{1,2,4,5,8,10,16,20,32,40,50,64,100,120,200,250,500,1000,2000,5000}.FirstOrDefault(t=>t*(b-a)/units>=38,5000);
        for(int t=0;t<=units;t+=tick){
            if(X(t)>b-34)break;
            dc.DrawLine(grid,new(X(t),7),new(X(t),bottom));
            Label(t.ToString(),X(t),bottom+18,fg);
        }
        dc.DrawLine(grid,new(b,7),new(b,bottom));Label(units+" t",b-6,bottom+18,fg);
        for(int j=0;j<lanes.Length;j++){
            int index=begin+j;
            double center=step*j+7+step/2;
            var color=ColorOf(colors[index%colors.Length]);int at=0;
            double Y(string level)=>center+(Array.IndexOf(Pulse.Axis,level)-4)*step/11;
            Label(Pulse.GroupLabel(index),17,center,color,15);
            foreach(int k in new[]{-1,0,1}){
                var yy=center+k*step*.25;dc.DrawLine(k==0?baseLine:grid,new(a,yy),new(b,yy));
            }
            var pen=new Pen(color,1.95){LineJoin=PenLineJoin.Round};
            var geo=new StreamGeometry();
            using(var gr=geo.Open()){
                bool started=false;
                foreach(var phase in lanes[j]){
                    var x=X(at);var y=Y(phase.Code);at+=phase.Width;
                    if(!started){gr.BeginFigure(new(x,y),false,false);started=true;}else gr.LineTo(new(x,y),true,false);
                    gr.LineTo(new(X(at),y),true,false);
                    if(X(at)-x>68)Label(phase.Label+" × "+phase.Width,(x+X(at))/2,y-14,color);
                    else if(X(at)-x>27)Label(phase.Label,(x+X(at))/2,y-14,color);
                    if(x>44)dc.DrawEllipse(color,new Pen(ColorOf("#142127"),1),new(x,y),3.5,3.5);
                }
            }
            dc.DrawGeometry(null,pen,geo);
        }
    }
}

public partial class MainWindow
{
    UIElement Workbench(){
        var d=WaveState();
        void Choose(int n){d.Group=n;d.Phase=0;balancePhase=-1;waveMagnification=1;Navigate("home");}
        string mode=d.Mode switch{"serial"=>"串行","abba"=>"正反序",_=>"同屏并行"};
        var p=d.Project;
        var label=Str(p["name"]);
        var pick=Choice(d.Names,d.Group,214);
        pick.SelectionChanged+=(_,_)=>{if(pick.SelectedIndex>=0)Choose(pick.SelectedIndex);};
        var chart=new TrackPreview(d,Choose);
        int first=d.Group/5*5,last=Math.Min(first+5,d.Groups.Count);
        var plot=new Border{Background=BrushOf("#142127"),CornerRadius=new(8),Padding=new Thickness(13,16,13,9),Child=Stack(
            Split(Txt("分组波形",16,"#E9F4F5",true),Mono($"{first+1}–{last} / {d.Groups.Count}    {mode}    PLL {d.Pll:D2}",13,"#BFD2DA")),chart)};
        var grid=new Canvas{Width=240,Height=240,Background=BrushOf("#F0F5F4")};
        bool parallel=d.Mode=="parallel";int count=parallel?d.Groups.Count:1;
        for(int i=0;i<=count;i++){
            int id=parallel?i:d.Group;
            var (x,y,w,h)=Pulse.Rect(count,i);
            var b=Btn(i==count?"白":Pulse.GroupLabel(id),()=>Choose(id),i!=count&&id==d.Group);
            b.Width=w;b.Height=h;b.MinHeight=0;b.Padding=new Thickness(0);
            if(i==count){b.IsEnabled=false;b.ToolTip="未驱动白参照";}
            else b.ToolTip=d.Names[id];
            grid.Children.Add(b);Canvas.SetLeft(b,x);Canvas.SetTop(b,y);
        }
        var side=Card(Stack(Split(Txt("屏幕分区",15,Ink,true),Mono("240 × 240",13,Muted)),
             new Viewbox{Child=grid,Height=225,Stretch=Stretch.Uniform},
             Split(Mono($"每扫 {d.Ticks} t  ×  {d.Cycles} 轮",13,Muted),Btn("查像素",()=>WInspect(d)))));
        var list=new StackPanel();
        double[] widths=[.55,2.4,3.5,1,1.1,1.15];
        list.Children.Add(Head(widths,"组","名称","逻辑电平","相位","总宽度","保持"));
        for(int i=0;i<d.Groups.Count;i++){
            int j=i;var g=d.Groups[i]!;var phases=Pulse.Read(g["wave"]!);
            var title=Txt(Str(g["name"]),13);title.TextWrapping=TextWrapping.NoWrap;title.TextTrimming=TextTrimming.CharacterEllipsis;title.ToolTip=title.Text;
            var display=Columns(widths,Mono(Pulse.GroupLabel(j),14,Accent,true),title,new WavePlot(phases,-1,true){Height=24},Mono(phases.Length.ToString()),Mono(d.Widths[i]+" t"),Mono(phases.Where(q=>q.Code=="0").Sum(q=>q.Width)+" t"));
            var button=LineButton(display,()=>Choose(j),j==d.Group);AutomationProperties.SetName(button,"选择 "+d.Names[i]);list.Children.Add(button);
        }
        var summary=Card(Stack(Split(Row(Txt("实验组",15,Ink,true),pick,Txt(d.Dirty?"未保存":"r"+d.Revision,13,Muted)),
            Row(Btn("参数扫描",()=>Navigate("compare")),Btn("导出 JSON",()=>_=Guard(()=>WriteResult("wave.json",p.ToJsonString(Printed)))))),list),14);
        return Page(label,Stack(Two(plot,side,300),summary),
            Btn("新建",NewProject),Btn("打开",()=>_=Guard(OpenProject)),Btn("编辑波形",()=>Navigate("wave")),
            WJob("编译检查",()=>WReady(d,()=>PlanRun("groups")),true));
    }
}
