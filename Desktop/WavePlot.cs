using System.Globalization;
using System.Windows.Automation;

namespace HueLeaf.Desktop;

/// <summary>Vector rendering only. A gesture updates a temporary array and commits at mouse-up.</summary>
internal sealed class WavePlot : FrameworkElement
{
    static Brush Paint(string hex){var b=new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex)!);b.Freeze();return b;}
    static readonly Brush Back=Paint("#142127"), GridLine=Paint("#314047"), Zero=Paint("#586970"),
        Text=Paint("#ACBFC5"), Trace=Paint("#70E3C9"), Mark=Paint("#FFCF69"), Shade=Paint("#243F41"),
        LightTrace=Paint("#007965"), Paper=Paint("#FCFDFD"), PaperZero=Paint("#D9E7E5");
    static readonly Typeface Mono=new("Consolas");
    readonly bool miniature;
    Pulse[] values;
    readonly int units;
    int selected;
    const double Left=52, Top=24;
    double Right=>Math.Max(Left+1,ActualWidth-22);
    double Bottom=>Math.Max(Top+1,ActualHeight-34);
    double Factor=>(Right-Left)/Math.Max(units,1);
    double Step=>(Bottom-Top)/7;
    double X(int t)=>Left+t*Factor;
    double Y(string level)=>Top+Array.IndexOf(Pulse.Axis,level)*Step;
    Point origin;
    Pulse[]? start;
    bool resize,dragged;
    internal Action<int>? Selected;
    internal Action<int,Pulse[]>? Committed;
    internal Action<string>? Feedback;
    internal WavePlot(Pulse[] initial,int active=-1,bool small=false)
    {
        values=initial;units=initial.Sum(p=>p.Width);selected=active;miniature=small;
        SnapsToDevicePixels=true;ClipToBounds=true;
        Height=small?30:258;Focusable=!small;IsHitTestVisible=!small;
        AutomationProperties.SetName(this,small?"电平缩略图":"波形，左右选择，上下调整电平，按住 Ctrl 和左右调整宽度");
        ToolTip=small?null:"拖动平台调整电平，拖动边沿等宽调整。Shift 单独改变宽度。";
    }
    internal void Select(int k){selected=k;InvalidateVisual();}
    void Label(DrawingContext c,string text,double x,double y,Brush color,double align=.5)
    {
        var t=new FormattedText(text,CultureInfo.InvariantCulture,FlowDirection.LeftToRight,Mono,12,color,VisualTreeHelper.GetDpi(this).PixelsPerDip);
        c.DrawText(t,new Point(x-t.Width*align,y-t.Height*.5));
    }
    protected override void OnRender(DrawingContext c)
    {
        base.OnRender(c);
        if(ActualWidth<6||ActualHeight<6||values.Length==0)return;
        double xx(int t)=>miniature?2+(ActualWidth-4)*t/units:X(t);
        double yy(string code)=>miniature?2+Array.IndexOf(Pulse.Axis,code)*(ActualHeight-4)/7:Y(code);
        if(miniature)c.DrawLine(new Pen(PaperZero,1),new Point(0,yy("0")),new Point(ActualWidth,yy("0")));
        else{
            c.DrawRectangle(Back,null,new Rect(RenderSize));
            int pos=0;
            for(int j=0;j<values.Length;j++){
                if(j==selected)c.DrawRectangle(Shade,null,new Rect(X(pos)-1,Top-9,values[j].Width*Factor+2,Bottom-Top+18));
                pos+=values[j].Width;
            }
            var grid=new Pen(GridLine,1);
            foreach(string lev in Pulse.Axis){
                double y=Y(lev);
                c.DrawLine(lev=="0"?new Pen(Zero,1):grid,new(Left,y),new(Right,y));
                Label(c,lev=="0"?"HOLD":lev,Left-11,y,selected>=0&&values[selected].Code==lev?Trace:Text,1);
            }
            var scale=new[]{1,2,4,5,8,10,16,20,25,32,40,50,64,80,100,128,160,200,256,320,400,500,640,800,1024,2048}.FirstOrDefault(k=>k*Factor>=48);
            if(scale==0)scale=4096;
            var vp=new Pen(GridLine,1){DashStyle=new DashStyle([2,4],0)};
            for(int t=0;t<=units;t+=scale){
                if(t>0 && X(units)-X(t)<43)break;
                c.DrawLine(vp,new(X(t),Top-6),new(X(t),Bottom+7));
                Label(c,t.ToString(),X(t),Bottom+22,Text);
            }
            Label(c,units+" t",Right+7,Bottom+22,Text,1);
            if(IsKeyboardFocused)c.DrawRoundedRectangle(null,new Pen(Trace,1),new(1,1,ActualWidth-2,ActualHeight-2),4,4);
        }
        var path=new StreamGeometry();
        using(var d=path.Open()){
            d.BeginFigure(new(xx(0),yy(values[0].Code)),false,false);
            int x=0;
            for(int j=0;j<values.Length;j++){
                double y=yy(values[j].Code);
                if(j>0)d.LineTo(new(xx(x),y),true,false);
                x+=values[j].Width;
                d.LineTo(new(xx(x),y),true,false);
            }
        }
        c.DrawGeometry(null,new Pen(miniature?LightTrace:Trace,miniature?1.4:2){LineJoin=PenLineJoin.Round},path);
        if(miniature)return;
        int cursor=0;
        for(int i=0;i<values.Length;i++){
            var p=values[i];var a=X(cursor);var b=X(cursor+=p.Width);var y=Y(p.Code);
            if(b-a>40)Label(c,p.Width+" t",(a+b)*.5,y-12,i==selected?Mark:Trace);
            if(i==selected){
                c.DrawEllipse(Mark,new Pen(Back,1),new Point((a+b)*.5,y),4.8,4.8);
                if(b-a>12)c.DrawRectangle(Back,new Pen(Mark,1.5),new Rect(b-3,y-3,6,6));
            }else if(b-a>30)c.DrawEllipse(Trace,new Pen(Back,1),new Point((a+b)*.5,y),2.7,2.7);
        }
    }
    (int i,bool edge) Hit(Point p)
    {
        int pos=0;
        for(int j=0;j<values.Length;j++){
            var q=values[j];pos+=q.Width;
            double px=X(pos),width=Math.Min(5,Factor*q.Width*.28);
            if(j+1<values.Length)width=Math.Min(width,Factor*values[j+1].Width*.28);
            var y=Y(q.Code);var y2=j+1<values.Length?Y(values[j+1].Code):y;
            if(Math.Abs(px-p.X)<=width&&p.Y>=Math.Min(y,y2)-7&&p.Y<=Math.Max(y,y2)+7)return(j,true);
            if(px>=p.X)return(j,false);
        }
        return(values.Length-1,false);
    }
    internal static Pulse[] Move(Pulse[] before,int index,int delta,bool edge,bool independent)
    {
        var v=(Pulse[])before.Clone();var p=before[index];
        if(!edge){v[index]=new(Pulse.Axis[Math.Clamp(Array.IndexOf(Pulse.Axis,p.Code)+delta,0,7)],p.Width);return v;}
        delta=Math.Clamp(delta,1-p.Width,83-p.Width);
        if(!independent&&index+1<v.Length){
            var n=before[index+1];delta=Math.Clamp(delta,n.Width-83,n.Width-1);
            v[index+1]=new(n.Code,n.Width-delta);
        }
        v[index]=new(p.Code,p.Width+delta);return v;
    }
    protected override void OnMouseLeftButtonDown(MouseButtonEventArgs e)
    {
        base.OnMouseLeftButtonDown(e);
        origin=e.GetPosition(this);
        if(origin.X<Left-5||origin.X>Right+5||origin.Y>Bottom+8||origin.Y<Top-9)return;
        Focus();(selected,resize)=Hit(origin);dragged=false;start=values;
        Selected?.Invoke(selected);CaptureMouse();InvalidateVisual();e.Handled=true;
    }
    protected override void OnMouseMove(MouseEventArgs e)
    {
        base.OnMouseMove(e);var p=e.GetPosition(this);
        if(!IsMouseCaptured||start==null){Cursor=Hit(p).edge?Cursors.SizeWE:Cursors.SizeNS;return;}
        var delta=resize?(p.X-origin.X)/Factor:(p.Y-origin.Y)/Step;
        if(!dragged&&Math.Abs(delta)<.5)return;
        dragged=true;
        values=Move(start,selected,(int)Math.Round(delta),resize,Keyboard.Modifiers.HasFlag(ModifierKeys.Shift));
        var phase=values[selected];
        Feedback?.Invoke($"P{selected+1:00}   {phase.Label} × {phase.Width} t     ∑ {values.Sum(v=>v.Width)} t");
        InvalidateVisual();
    }
    protected override void OnMouseLeftButtonUp(MouseButtonEventArgs e)
    {
        base.OnMouseLeftButtonUp(e);
        if(start==null)return;
        bool changed=!start.SequenceEqual(values);
        start=null;ReleaseMouseCapture();e.Handled=true;
        if(changed)Committed?.Invoke(selected,values);
        else Selected?.Invoke(selected);
    }
    protected override void OnLostMouseCapture(MouseEventArgs e)
    {
        base.OnLostMouseCapture(e);
        if(start!=null){values=start;start=null;InvalidateVisual();Selected?.Invoke(selected);}
    }
    protected override void OnGotKeyboardFocus(KeyboardFocusChangedEventArgs e){base.OnGotKeyboardFocus(e);InvalidateVisual();}
    protected override void OnLostKeyboardFocus(KeyboardFocusChangedEventArgs e){base.OnLostKeyboardFocus(e);InvalidateVisual();}
    protected override void OnKeyDown(KeyEventArgs e)
    {
        base.OnKeyDown(e);
        if(e.Key==Key.Escape&&IsMouseCaptured){ReleaseMouseCapture();e.Handled=true;return;}
        if(IsMouseCaptured||selected<0||e.Key is not (Key.Left or Key.Right or Key.Up or Key.Down))return;
        e.Handled=true;
        bool edge=e.Key is Key.Left or Key.Right;
        int delta=e.Key is Key.Left or Key.Up?-1:1;
        if(edge&&!Keyboard.Modifiers.HasFlag(ModifierKeys.Control)){
            Select(Math.Clamp(selected+delta,0,values.Length-1));Selected?.Invoke(selected);
        }else Committed?.Invoke(selected,Move(values,selected,delta,edge,true));
    }
}
