using System;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;
using Microsoft.Win32;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    UIElement MTrace(TrackSession state, int slot, Action update)
    {
        const double W=460,H=53;
        var canvas=new Canvas{ Width=W,Height=H,Background=BrushOf(state.Slot==slot?"#19343A":"#142127"),
            ClipToBounds=true,Cursor=slot==3?Cursors.Arrow:Cursors.Hand };
        var track=state.Table["slots"]![slot]!.AsArray();
        int n=state.TotalWidth;
        bool left=Ms(state.Table["align"])=="start";
        int start=left?0:n-TrackSession.Units(track);
        double X(double t)=>7+t*(W-14)/n;
        double Y(int level)=>H-5-6*level;
        double Unit(double x)=>(x-7)*n/(W-14);
        var line=new Polyline { Stroke=BrushOf(slot==3?"#93A7AF":"#77E1CC"), StrokeThickness=2.7 };
        for(int i=0;i<=n;i+=Math.Max(1,n/22))canvas.Children.Add(new Line {X1=X(i),X2=X(i),Y1=3,Y2=H-3,Stroke=BrushOf("#30474B"),StrokeThickness=1});
        int time=start;
        if(start>0){line.Points.Add(new Point(X(0),Y(0)));line.Points.Add(new Point(X(start),Y(0)));}
        var bounds=new int[track.Count+1];bounds[0]=start;
        for(int i=0;i<track.Count;i++)
        {
            var seg=track[i]!;
            double yy=Y(Array.IndexOf(MediaLevels,Ms(seg[0])));
            int length=Mi(seg[1]);
            line.Points.Add(new Point(X(time), yy));
            if(state.Slot==slot&&i>=Math.Min(state.Phase,state.PhaseEnd)&&i<=Math.Max(state.Phase,state.PhaseEnd)){
                var band=new Rectangle {Width=X(time+length)-X(time), Height=H,Fill=BrushOf("#245054")};
                Canvas.SetLeft(band,X(time));canvas.Children.Add(band);
            }
            time+=length;
            bounds[i+1]=time;
            line.Points.Add(new Point(X(time),yy));
        }
        if(time<n){line.Points.Add(new Point(X(time),Y(0)));line.Points.Add(new Point(X(n),Y(0)));}
        canvas.Children.Add(line);
        if(slot!=3&&track.Count>0){
            for(int i=0;i<bounds.Length;i++){
                if(i==0&&left||i==bounds.Length-1&&!left)continue;
                var anchor=new Rectangle{ Width=6,Height=6, Fill=BrushOf("#A4F7DF") };
                Canvas.SetLeft(anchor,X(bounds[i])-3);Canvas.SetTop(anchor,Y(Array.IndexOf(MediaLevels,Ms(track[Math.Max(0,i-1)]![0])))-3);
                canvas.Children.Add(anchor);
            }
        }
        var ghost=new Line{Stroke=BrushOf("#FFD88C"), StrokeThickness=2.5, Visibility=Visibility.Hidden};
        canvas.Children.Add(ghost);
        Point origin=default;int ix=0,boundary=-1;
        int Edge(double x)
        {
            for(int i=0;i<bounds.Length;i++)
                if(!(i==0&&left||i==bounds.Length-1&&!left)&&Math.Abs(X(bounds[i])-x)<=Math.Min(7,(W-14)/n*.3))return i;
            return -1;
        }
        canvas.MouseLeftButtonDown+=(_,e)=>{
            var p=e.GetPosition(canvas);
            if(slot==3||track.Count==0){state.Slot=slot;state.Phase=state.PhaseEnd=0;update();return;}
            ix=Math.Clamp(Array.FindIndex(bounds,t=>t>Unit(p.X))-1,0,track.Count-1);
            if(Unit(p.X)>=bounds[^1])ix=track.Count-1;
            origin=p;boundary=Edge(p.X);
            if(state.Slot!=slot||!Keyboard.Modifiers.HasFlag(ModifierKeys.Shift))state.Phase=ix;
            state.Slot=slot;state.PhaseEnd=ix;
            canvas.CaptureMouse();e.Handled=true;
        };
        canvas.MouseMove+=(_,e)=>{
            if(slot==3||track.Count==0)return;
            Point p=e.GetPosition(canvas);
            if(!canvas.IsMouseCaptured){canvas.Cursor=Edge(p.X)>=0?Cursors.SizeWE:Cursors.SizeNS;return;}
            if((p-origin).Length<4)return;
            ghost.Visibility=Visibility.Visible;
            if(boundary>=0){
                ghost.X1=ghost.X2=X(Math.Round(Unit(p.X)));ghost.Y1=0;ghost.Y2=H;
            } else {
                ghost.X1=X(bounds[ix]);ghost.X2=X(bounds[ix+1]);
                ghost.Y1=ghost.Y2=Y(Math.Clamp((int)Math.Round((H-5-p.Y)/6),0,7));
            }
        };
        canvas.MouseLeftButtonUp+=async(_,e)=>{
            if(!canvas.IsMouseCaptured)return;
            var p=e.GetPosition(canvas);
            canvas.ReleaseMouseCapture();ghost.Visibility=Visibility.Hidden;
            try{
                if((p-origin).Length>=4)await Guard(()=>{
                    state.Apply(()=>{
                        if(boundary>=0){
                            int delta=(int)Math.Round(Unit(p.X)-Unit(origin.X));
                            if(boundary>0)track[boundary-1]![1]=Mi(track[boundary-1]![1])+delta;
                            if(boundary<track.Count)track[boundary]![1]=Mi(track[boundary]![1])-delta;
                        }else{
                            int target=Math.Clamp((int)Math.Round((H-5-p.Y)/6),0,7);
                            track[ix]![0]=MediaLevels[target];
                        }
                    });
                    return Task.CompletedTask;
                });
            }finally{update();}
        };
        return new Viewbox {Stretch=Stretch.Fill,Child=canvas,Height=34};
    }

    UIElement MBankMap(TrackSession state,Action update,Action<int,int> pixelAt)
    {
        var box=new Canvas {Width=240,Height=240,Background=Brushes.White,ClipToBounds=true};
        var grid=new Viewbox { Child=box, Width=244,Height=244, Stretch=Stretch.Uniform };
        var palette=new BitmapPalette(MediaTints.Select(c=>(Color)ColorConverter.ConvertFromString(c)).ToList());
        var pixels=TrackSession.Render(state.Active);
        var raster=new WriteableBitmap(240,240,96,96,PixelFormats.Indexed8,palette);
        var pic=new Image{Source=raster, Width=240,Height=240};
        RenderOptions.SetBitmapScalingMode(pic,BitmapScalingMode.NearestNeighbor);box.Children.Add(pic);
        void Paint()=>raster.WritePixels(new Int32Rect(0,0,240,240),pixels,240,0);
        Paint();
        var mode=Choice(state.Rects==null?new[]{"像素画笔"}:new[]{"移动区域","绘制矩形"},state.Rects==null?0:Math.Min(state.Mode,1),114);
        var ink=Choice(Enumerable.Range(0,8).Select(i=>"槽 "+i).ToArray(),state.Slot,80);
        var radius=Choice(new[]{"1 px","3 px","5 px","9 px","15 px"},2,78);
        int color=state.Slot;
        ink.SelectionChanged+=(_,_)=>color=Math.Max(0,ink.SelectedIndex);
        mode.SelectionChanged+=(_,_)=>{if(state.Rects!=null)state.Mode=Math.Max(0,mode.SelectedIndex);};
        var rects=state.Rects;
        if(rects!=null)for(int i=0;i<rects.Count;i++)
        {
            var r=rects[i]!;
            int x=Mi(r[0]),y=Mi(r[1]),w=Mi(r[2]),h=Mi(r[3]);
            if(w>=24&&h>=16)
            {
                var text=Txt($"{i+1} · {Mi(r[4])}",11,Mi(r[4]) is 2 or 3?"#13232C":"#FFFFFF",true);
                text.Width=w;text.TextAlignment=TextAlignment.Center;
                Canvas.SetLeft(text,x);Canvas.SetTop(text,y+h*.5-8);text.IsHitTestVisible=false;box.Children.Add(text);
            }
            if(i==state.Region)
            {
                var ring=new Rectangle { Width=w,Height=h,Stroke=BrushOf("#12242A"),StrokeThickness=1.6 };
                Canvas.SetLeft(ring,x);Canvas.SetTop(ring,y);box.Children.Add(ring);
            }
        }
        var ghost=new Rectangle { Stroke=BrushOf("#082A39"),StrokeThickness=1.3,Fill=BrushOf("#33EEEEEE"),Visibility=Visibility.Hidden };
        box.Children.Add(ghost);
        var tip=MMono("240 × 240",MediaMuted,12);
        var anchor=new Point();
        int ix=-1;
        bool erase=false;
        void Change(Action task){state.Apply(task);update();}
        Point Position(MouseEventArgs e)
        {
            var p=e.GetPosition(box);return new Point(Math.Clamp((int)p.X,0,239),Math.Clamp((int)p.Y,0,239));
        }
        Rect RectangleAt(Point p)
        {
            if(ix<0||rects==null)return new Rect(Math.Min(anchor.X,p.X),Math.Min(anchor.Y,p.Y),Math.Abs(anchor.X-p.X)+1,Math.Abs(anchor.Y-p.Y)+1);
            var r=rects[ix]!;
            int w=Mi(r[2]),h=Mi(r[3]);
            return new Rect(Math.Clamp(Mi(r[0])+p.X-anchor.X,0,240-w),Math.Clamp(Mi(r[1])+p.Y-anchor.Y,0,240-h),w,h);
        }
        void Stamp(Point p)
        {
            int rad=new[]{0,1,2,4,7}[radius.SelectedIndex];
            for(int y=Math.Max(0,(int)p.Y-rad);y<=Math.Min(239,(int)p.Y+rad);y++)
            for(int x=Math.Max(0,(int)p.X-rad);x<=Math.Min(239,(int)p.X+rad);x++)
                pixels[y*240+x]=(byte)(erase?3:color);
        }
        Point last=default;
        box.MouseDown+=(_,e)=>{
            if(e.ChangedButton!=MouseButton.Left&&e.ChangedButton!=MouseButton.Right)return;
            anchor=last=Position(e);
            if(Keyboard.Modifiers.HasFlag(ModifierKeys.Alt)){pixelAt((int)anchor.X,(int)anchor.Y);return;}
            erase=e.ChangedButton==MouseButton.Right;
            if(rects==null){Stamp(anchor);Paint();}
            else{
                if(erase)return;
                ix=-1;
                if(state.Mode==0){
                    for(int n=rects.Count-1;n>=0;n--){
                        var t=rects[n]!;
                        if(anchor.X>=Mi(t[0])&&anchor.X<Mi(t[0])+Mi(t[2])&&anchor.Y>=Mi(t[1])&&anchor.Y<Mi(t[1])+Mi(t[3])){ix=n;break;}
                    }
                    state.Region=ix;if(ix<0){update();return;}
                }
            }
            box.CaptureMouse();e.Handled=true;
        };
        box.MouseMove+=(_,e)=>{
            var p=Position(e);
            tip.Text=$"X {p.X:000}  Y {p.Y:000}  槽 {pixels[(int)p.Y*240+(int)p.X]}";
            if(!box.IsMouseCaptured)return;
            if(rects==null){
                var d=p-last;
                int count=Math.Max(1,(int)Math.Ceiling(d.Length));
                for(int i=1;i<=count;i++)Stamp(last+d*(i/(double)count));
                last=p;Paint();return;
            }
            var r=RectangleAt(p);
            ghost.Width=r.Width;ghost.Height=r.Height;
            Canvas.SetLeft(ghost,r.X);Canvas.SetTop(ghost,r.Y);ghost.Visibility=Visibility.Visible;
        };
        box.MouseUp+=async(_,e)=>{
            if(!box.IsMouseCaptured)return;
            var r=RectangleAt(Position(e));
            box.ReleaseMouseCapture();ghost.Visibility=Visibility.Hidden;
            try{await Guard(()=>{
                state.Apply(()=>{
                    if(rects==null)TrackSession.AsRaster(state.Active,pixels);
                    else if(ix<0){rects.Add(new JsonArray((int)r.X,(int)r.Y,(int)r.Width,(int)r.Height,color));state.Region=rects.Count-1;}
                    else{rects[ix]![0]=(int)r.X;rects[ix]![1]=(int)r.Y;}
                });return Task.CompletedTask;
            });}finally{update();}
        };
        var editor=new StackPanel();
        if(rects!=null)
        {
            int i=state.Region;
            var sel=Choice(new[]{"新增区域"}.Concat(rects.Select((v,j)=>$"区域 {j+1} · 槽 {Mi(v![4])}")).ToArray(),i+1,130);
            sel.SelectionChanged+=(_,_)=>{if(sel.SelectedIndex<0)return;state.Region=sel.SelectedIndex-1;update();};
            var r=i>=0?rects[i]!:new JsonArray(15,15,30,30,state.Slot);
            ink.SelectedIndex=Mi(r[4]);
            var inputs=Enumerable.Range(0,4).Select(j=>Input(Ms(r[j]),57)).ToArray();
            JsonArray ReadRect()=>new JsonArray(MInt(inputs[0],"X",0,239),MInt(inputs[1],"Y",0,239),
                MInt(inputs[2],"宽",1,240),MInt(inputs[3],"高",1,240),color);
            var actions=Stack(Row(sel,ink),Row(MField("X",inputs[0]),MField("Y",inputs[1]),MField("宽",inputs[2]),MField("高",inputs[3])),
                Row(MClick(i<0?"添加":"应用",()=>Change(()=>{
                    if(i<0){rects.Add(ReadRect());state.Region=rects.Count-1;}else rects[i]=ReadRect();
                }),true),MClick("置顶",()=>Change(()=>{
                    if(i<0)return;var item=rects[i];rects.RemoveAt(i);rects.Add(item);state.Region=rects.Count-1;
                })),MClick("删除",()=>Change(()=>{if(i>=0)rects.RemoveAt(i);}))));
            editor.Children.Add(actions);
        }else editor.Children.Add(Row(ink,radius,MSub("右键擦除")));
        var convert=MClick(rects==null?"转矩形":"转像素",()=>Change(()=>{
            if(rects!=null){TrackSession.AsRaster(state.Active,pixels);state.Mode=2;}
            else {var a=TrackSession.ToRects(pixels);state.Active.AsObject().Remove("pixels");state.Active["rects"]=a;state.Mode=0;}
        }));
        var sourceMap=Choice(new[]{"灰度阈值","八级灰度","按槽色"},0,111);
        var cut=Input("128",51);
        void ImportMask()
        {
            var dialog=new OpenFileDialog{Filter="图案|*.png;*.jpg;*.jpeg;*.bmp"};
            if(dialog.ShowDialog(this)!=true)return;
            var src=new BitmapImage();
            src.BeginInit();src.CacheOption=BitmapCacheOption.OnLoad;src.UriSource=new Uri(dialog.FileName);src.EndInit();src.Freeze();
            var bytes=MMask(MOriented(src),sourceMap.SelectedIndex,MInt(cut,"阈值",0,255),color);
            Change(()=>{TrackSession.AsRaster(state.Active,bytes);state.Mode=2;});
        }
        return Stack(Row(MHeading("屏幕分区"),MSub("步骤 "+(state.Frame+1))),grid,tip,Row(mode,convert),editor,
            MExpand("导入像素位面",Row(sourceMap,cut,MClick("导入",ImportMask))));
    }
}
