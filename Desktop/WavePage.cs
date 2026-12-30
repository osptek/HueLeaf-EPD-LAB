using System.Windows.Automation;
using System.Windows.Threading;
namespace HueLeaf.Desktop;

public partial class MainWindow
{
    public UIElement WavePage()
    {
        var host=new Border();
        WaveSession d=WaveState();
        Border? canvas=null;
        ScrollViewer? pane=null;
        WavePlot? plot=null;
        DataGrid? phases=null;
        TextBlock? cursor=null;
        ContentControl inspection=new(){HorizontalContentAlignment=HorizontalAlignment.Stretch};
        ContentControl editor=new(){HorizontalContentAlignment=HorizontalAlignment.Stretch};
        ContentControl controls=new(){HorizontalContentAlignment=HorizontalAlignment.Stretch};
        ContentControl gridSide=new(){HorizontalContentAlignment=HorizontalAlignment.Stretch};
        bool updating=false;

        void SetPhase(int index,bool scroll=true){
            d.Phase=Math.Clamp(index,0,d.Wave.Length-1);
            RedrawInspector();
            if(plot!=null){
                plot.Select(d.Phase);
                if(scroll&&pane!=null&&waveMagnification>1){
                    var pulses=d.Wave;
                    double cx=52+(plot.ActualWidth-74)*(pulses.Take(d.Phase).Sum(x=>x.Width)+pulses[d.Phase].Width/2.0)/pulses.Sum(x=>x.Width);
                    if(cx<pane.HorizontalOffset+15||cx>pane.HorizontalOffset+pane.ViewportWidth-15)
                        pane.ScrollToHorizontalOffset(Math.Max(0,cx-pane.ViewportWidth*.5));
                }
            }
            if(phases!=null&&phases.SelectedIndex!=d.Phase){
                updating=true;phases.SelectedIndex=d.Phase;
                if(phases.SelectedItem!=null)phases.ScrollIntoView(phases.SelectedItem);
                updating=false;
            }
        }
        void Pick(int i){d.Group=i;d.Phase=0;waveMagnification=1;balancePhase=-1;Rebuild();}
        void Jump(int delta)=>SetPhase(d.Phase+delta);
        void Change(int index,Pulse[] w,bool focusPlot=false){
            d.ChangeWave(w,index);Rebuild();
            if(focusPlot)plot?.Focus();
        }
        void Shift(int by){
            var v=d.Wave;int i=d.Phase,j=i+by;
            if(j<0||j>=v.Length)return;
            (v[i],v[j])=(v[j],v[i]);Change(j,v);
        }
        void Insert(bool duplicate){
            var values=d.Wave.ToList();
            values.Insert(d.Phase+1,duplicate?values[d.Phase]:new Pulse("0",2));Change(d.Phase+1,values.ToArray());
        }
        void Delete(){
            if(d.Wave.Length==1){Note("至少保留一段");return;}
            var w=d.Wave.ToList();w.RemoveAt(d.Phase);Change(Math.Min(w.Count-1,d.Phase),w.ToArray());
        }
        void Rewind(bool forward){d.Travel(forward);Rebuild();}
        void Rename(){
            var t=Input(d.GroupName,double.NaN);t.MaxLength=70;
            WDialog("重命名",WField("实验组",t),()=>{d.Edit(p=>p["groups"]![d.Group]!["name"]=WName(t));Rebuild();});
        }
        void EditWidth(){
            var w=d.Wave;
            var p=w[d.Phase];
            var level=Choice(Pulse.Names,Array.IndexOf(Pulse.Axis,p.Code),135);
            var width=Input(p.Width.ToString(),115);
            width.Loaded+=(_,_)=>{width.Focus();width.SelectAll();};
            WDialog($"相位 {d.Phase+1:00}",Row(WField("电平",level),WField("宽度 / t",width)),()=>{
                w[d.Phase]=new(Pulse.Axis[level.SelectedIndex],WNum(width,1,83,"宽度"));Change(d.Phase,w);
            },"应用",345);
        }
        void RedrawInspector(){
            var w=d.Wave;int j=d.Phase;
            var phase=w[j];int pos=w.Take(j).Sum(v=>v.Width);
            if(cursor!=null)cursor.Text=$"P{j+1:00}    {pos} – {pos+phase.Width} t     {phase.Label} × {phase.Width} t";
            var change=Choice(Pulse.Names,Array.IndexOf(Pulse.Axis,phase.Code),100);
            WNamed(change,"相位电平");
            change.SelectionChanged+=(_,_)=>{
                if(change.SelectedIndex<0)return;
                w[j]=new(Pulse.Axis[change.SelectedIndex],w[j].Width);
                Change(j,w);
            };
            void WidthBy(int k){
                var copy=d.Wave;
                copy[j]=new(copy[j].Code,Math.Clamp(copy[j].Width+k,1,83));Change(j,copy);
            }
            var wider=Btn("+",()=>WidthBy(1));var narrower=Btn("−",()=>WidthBy(-1));
            wider.IsEnabled=phase.Width<83;narrower.IsEnabled=phase.Width>1;
            WNamed(wider,"增加宽度");WNamed(narrower,"减小宽度");
            foreach(var b in new[]{wider,narrower}){b.Padding=new Thickness(4);b.Width=31;b.FontSize=17;}
            var widthBtn=Btn(phase.Width+" t",EditWidth);WNamed(widthBtn,"编辑相位宽度");widthBtn.MinWidth=64;widthBtn.Padding=new Thickness(6);
            var delete=WButton("删除",Delete,false,w.Length>1);
            inspection.Content=Card(Stack(
                Split(Txt($"相位 {j+1:00}",15,Ink,true),Row(
                    WButton("上一段",()=>Jump(-1),false,j!=0),
                    WButton("下一段",()=>Jump(1),false,j+1<w.Length))),
                Split(Txt("电平",13,Muted),change),
                Split(Txt("宽度",13,Muted),Row(narrower,widthBtn,wider)),
                Row(WButton("前移",()=>Shift(-1),false,j!=0),WButton("后移",()=>Shift(1),false,j+1<w.Length),delete)
            ));
        }
        void Zoom(double k){
            waveMagnification=Math.Clamp(k,1,32);
            Rebuild();
        }
        void DrawEditor(){
            var w=d.Wave;
            var total=w.Sum(p=>p.Width);var aligned=d.Mode=="parallel"?d.Widths.Max():total;
            var per=(aligned+d.Ticks-1)/d.Ticks;int times=per*d.Cycles;
            var list=WNamed(Choice(d.Names,d.Group,double.NaN),"实验组");
            list.ToolTip=d.GroupName;
            list.SelectionChanged+=(_,_)=>{if(list.SelectedIndex>=0)Pick(list.SelectedIndex);};
            var toolbar=Split(list,Row(IconButton("E70F","组名",Rename),IconButton("E71F","缩小",()=>Zoom(waveMagnification/1.5)),
                Btn($"{waveMagnification*100:0}%",()=>Zoom(1)),IconButton("E8A3","放大",()=>Zoom(waveMagnification*1.5))));
            var scroll=new ScrollViewer{HorizontalScrollBarVisibility=ScrollBarVisibility.Auto,VerticalScrollBarVisibility=ScrollBarVisibility.Disabled,
                Focusable=false,Padding=new Thickness(0),PanningMode=PanningMode.HorizontalOnly};
            pane=scroll;
            var graph=new WavePlot(w,d.Phase);
            plot=graph;
            cursor=Mono("",13,"#D7E7EB");
            graph.Feedback=m=>cursor.Text=m;
            graph.Selected=index=>SetPhase(index,false);
            graph.Committed=(index,values)=>Change(index,values,true);
            scroll.Content=graph;
            scroll.SizeChanged+=(_,_)=>{
                graph.Width=Math.Max(100,Math.Floor(scroll.ActualWidth*waveMagnification));
            };
            if(waveMagnification>1)scroll.Loaded+=(_,_)=>{
                if(plot==graph)SetPhase(d.Phase);
            };
            var meter=Mono($"{total} t　 {per} 扫 × {d.Cycles}　 {times} 扫",13,times>210?"#FFBB92":"#91E6D5",true);
            meter.ToolTip=d.Mode=="parallel"?"按最长组补齐后的同屏扫描数":"本组扫描数";
            var status=new Border{BorderThickness=new Thickness(0,1,0,0),BorderBrush=BrushOf("#32434A"),
                Padding=new Thickness(15,11,15,12),Child=Split(cursor,meter)};
            var panel=new StackPanel();panel.Children.Add(scroll);panel.Children.Add(status);
            canvas=new Border{Background=BrushOf("#142127"),CornerRadius=new CornerRadius(8),Padding=new Thickness(5,6,5,0),Child=panel};
            int elapsed=0;
            var table=WTable("相位明细",("相位","Index",.8),("电平","Level",.9),("宽度 / t","Duration",1.1),("起点","Start",1),("终点","End",1),("占比","Weight",1));
            table.MaxHeight=320;table.MinHeight=72;
            table.ItemsSource=w.Select((v,j)=>{int start=elapsed;elapsed+=v.Width;return new{Index=(j+1).ToString("00"),Level=v.Label,
                Duration=v.Width,Start=start,End=elapsed,Weight=(100d*v.Width/total).ToString("0.0")+"%"};}).ToList();
            phases=table;
            table.SelectionChanged+=(_,_)=>{if(!updating&&table.SelectedIndex>=0)SetPhase(table.SelectedIndex);};
            table.MouseDoubleClick+=(_,_)=>EditWidth();
            table.PreviewKeyDown+=(_,e)=>{
                if(e.Key==Key.Enter){e.Handled=true;EditWidth();}
                if(e.Key==Key.Delete){e.Handled=true;Delete();}
            };
            var modify=Row(WButton("插入保持",()=>Insert(false),false,w.Length<128),WButton("复制相位",()=>Insert(true),false,w.Length<128),
                Btn("表达式",()=>WExpression(d,Rebuild)),Btn("脉冲块",()=>WTransform(d,Rebuild)));
            var header=Split(Txt($"相位明细 · {w.Length}",15,Ink,true),modify);
            var guide=Txt("拖平台改电平，拖边沿调宽度。Shift 单独调宽。",12,Muted);
            var stats=Row(guide,Btn("参数扫描",()=>Navigate("compare")),WJob("转多轨",()=>WReady(d,()=>WMulti(d))));
            editor.Content=Stack(toolbar,canvas,Card(Stack(header,table,stats),13));
            SetPhase(d.Phase);
        }
        void Rebuild(){
            d.Clamp();
            DrawEditor();
            var p=d.Wave;
            var mode=d.Mode switch{"parallel"=>"同屏并行","abba"=>"正反序",_=>"逐组串行"};
            var settings=Card(Stack(Split(Txt("执行参数",15,Ink,true),Btn("设置",()=>WSettings(d,Rebuild))),
                Split(Txt(mode+"  ·  PLL "+d.Pll.ToString("00"),13,Muted),Txt($"每扫 {d.Ticks} t   ·   {d.Cycles} 轮",13,Muted)),
                Row(WJob("本组预检",()=>WReady(d,()=>PlanRun("groups",new{only=d.Group}))),WJob("显色预测",()=>WReady(d,()=>{OpenWavePrediction(d);return Task.CompletedTask;})))));
            var addGroup=WButton("新增",()=>{d.InsertGroup(false);Rebuild();},false,d.Groups.Count<28);
            var copyGroup=WButton("复制",()=>{d.InsertGroup(true);Rebuild();},false,d.Groups.Count<28);
            var removeGroup=WButton("删除",()=>{d.RemoveGroup();Rebuild();},false,d.Groups.Count>1);
            var groups=Card(Stack(Split(Txt($"实验组 · {d.Groups.Count}",15,Ink,true),Btn("查像素",()=>WInspect(d))),
                WGroupMap(d,Pick),Row(addGroup,copyGroup,removeGroup)));
            var usage=new StackPanel();
            foreach(var row in p.GroupBy(t=>t.Label).OrderByDescending(g=>g.Sum(v=>v.Width))){
                var sum=row.Sum(q=>q.Width);
                var bar=new Grid{Background=BrushOf("#EEF2F3"),Height=6,VerticalAlignment=VerticalAlignment.Center};
                bar.ColumnDefinitions.Add(new(){Width=new GridLength(sum,GridUnitType.Star)});
                bar.ColumnDefinitions.Add(new(){Width=new GridLength(p.Sum(t=>t.Width)-sum,GridUnitType.Star)});
                bar.Children.Add(new Border{Background=BrushOf("#15967D")});
                var unit=Split(Mono(row.Key,12),Two(bar,Mono(sum+" t",12,Muted),47));unit.ColumnDefinitions[1].Width=new GridLength(177);
                unit.Margin=new Thickness(0,3,0,3);usage.Children.Add(unit);
            }
            gridSide.Content=Stack(groups,settings,Card(Stack(Txt("电平占用",15,Ink,true),usage)));
            var undo=WButton("撤销",()=>Rewind(false),false,d.CanUndo);
            var redo=WButton("重做",()=>Rewind(true),false,d.CanRedo);
            var save=WJob("保存",async()=>{await WSave(d);if(current=="wave")Rebuild();},false,d.Dirty);
            var export=WJob("导出",()=>WriteResult("HueLeaf-wave.json",d.Project.ToJsonString(Printed)));
            var bundle=WJob("执行包",()=>WReady(d,()=>Export("groups","HueLeaf-wave.zip")));
            var run=WJob("编译与运行",()=>WReady(d,()=>PlanRun("groups")),true);
            controls.Content=Row(undo,redo,save,export,bundle,run);
            WNamed(undo,"撤销");undo.ToolTip="Ctrl + Z";redo.ToolTip="Ctrl + Y";save.ToolTip="Ctrl + S";
        }
        host.Child=Page("波形编辑",Two(editor,Stack(inspection,gridSide),282),controls);
        host.PreviewKeyDown+=(_,e)=>{
            if(Keyboard.Modifiers!=ModifierKeys.Control||e.OriginalSource is TextBox)return;
            if(e.Key==Key.Z||e.Key==Key.Y){e.Handled=true;Rewind(e.Key==Key.Y);}
            if(e.Key==Key.S){e.Handled=true;_=Guard(async()=>{await WSave(d);if(current=="wave")Rebuild();});}
        };
        Rebuild();
        return host;
    }
}
