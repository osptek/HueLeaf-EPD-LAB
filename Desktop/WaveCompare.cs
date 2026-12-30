using System.Windows.Automation;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    public UIElement ComparePage()
    {
        WaveSession d=WaveState();
        Border host=new();
        ContentControl target=new(){HorizontalContentAlignment=HorizontalAlignment.Stretch};
        TextBlock feedback=Txt("",13,Muted);
        void Clear(){
            candidateSet=null;candidateBase=null;
            target.Content=null;feedback.Text="";
        }
        void Redraw(){Clear();host.Child=Form();}

        UIElement GroupList(){
            int j=0;
            var rows=new StackPanel();
            foreach(var group in d.Groups){
                int k=j++;
                var curve=Pulse.Read(group!["wave"]!);
                var pick=Btn(Pulse.GroupLabel(k),()=>{d.Group=k;d.Phase=0;balancePhase=-1;Redraw();},d.Group==k);
                pick.Padding=new Thickness(4);pick.Width=34;
                var name=Txt(group["name"]!.ToString(),13,Ink,d.Group==k);
                name.TextWrapping=TextWrapping.NoWrap;name.TextTrimming=TextTrimming.CharacterEllipsis;
                name.ToolTip=Pulse.Summary(curve);
                var moveUp=IconButton("E74A","上移",()=>{d.Group=k;d.MoveGroup(-1);Redraw();});
                var moveDown=IconButton("E74B","下移",()=>{d.Group=k;d.MoveGroup(1);Redraw();});
                moveUp.IsEnabled=k>0;moveDown.IsEnabled=k<d.Groups.Count-1;
                var edit=IconButton("E70F","编辑",()=>{if(k!=d.Group)d.Phase=0;d.Group=k;Navigate("wave");});
                var copy=IconButton("E8C8","复制",()=>{d.Group=k;d.InsertGroup(true);Redraw();});
                copy.IsEnabled=d.Groups.Count<28;
                var detail=Split(name,Mono(curve.Sum(p=>p.Width)+" t",12,Muted));
                var info=Two(detail,new WavePlot(curve,-1,true),110);
                var selection=new Grid();
                selection.ColumnDefinitions.Add(new(){Width=new GridLength(47)});
                selection.ColumnDefinitions.Add(new());
                selection.Children.Add(pick);Grid.SetColumn(info,1);selection.Children.Add(info);
                var row=Split(selection,Row(edit,copy,moveUp,moveDown));
                rows.Children.Add(new Border{Child=row,Padding=new Thickness(0,5,0,5),BorderBrush=BrushOf(Line),BorderThickness=new Thickness(0,0,0,1)});
            }
            return new ScrollViewer{MaxHeight=370,Content=rows,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled};
        }

        async Task Plan()
        {
            int rev=d.Revision;
            var compiled=await Api("plan",new{kind="groups",rev});
            var batches=compiled["batches"]!.AsArray();
            var grid=WTable("批次",("批次","Index",1),("分组","Groups",4),("扫描","Scans",1),("字节","Bytes",1.2),("指纹","Hash",1.4));
            grid.MaxHeight=380;
            grid.ItemsSource=batches.Select((b,i)=>new{Index=i+1,Groups=string.Join(" + ",b!["groups"]!.AsArray().Select(v=>v!.ToString())),
                Scans=b["scans"],Bytes=b["bytes"],Hash=b["fnv"]}).ToArray();
            Dialog("执行顺序",Stack(Txt($"{batches.Count} 批  ·  {compiled["scans"]} 扫  ·  {compiled["bytes"]} B",16,Ink,true),grid,
                Btn("查看编译数据",()=>Detail("编译数据",compiled))),740).ShowDialog();
        }
        void ShowCandidates(){
            if(candidateSet==null||candidateBase==null||!JsonNode.DeepEquals(d.Project,candidateBase)||d.Group!=candidateGroup||d.Phase!=candidatePhase){Clear();return;}
            var p=candidateSet;
            var groups=p["groups"]!.AsArray();
            var list=new StackPanel();
            int maxLength=groups.Max(g=>Pulse.Read(g!["wave"]!).Sum(t=>t.Width));
            for(int i=0;i<groups.Count;i++){
                var wave=Pulse.Read(groups[i]!["wave"]!);
                int total=wave.Sum(v=>v.Width);
                int scans=((d.Mode=="parallel"?maxLength:total)+d.Ticks-1)/d.Ticks*d.Cycles;
                string balance=balancePhase>=0?$"   补偿 {wave[balancePhase].Width} t":"";
                var heading=Mono($"{Pulse.GroupLabel(i)}    {wave[d.Phase].Label} × {wave[d.Phase].Width} t"+balance,13);
                heading.ToolTip=Pulse.Summary(wave);
                var counts=Mono($"{total} t    {scans} 扫",13,scans>210?"#AF5015":Muted);
                var strip=new WavePlot(wave,-1,true);
                list.Children.Add(new Border{Child=Two(Split(heading,counts),strip,130),Padding=new Thickness(5,4,5,4),BorderThickness=new Thickness(0,0,0,1),BorderBrush=BrushOf(Line)});
            }
            var action=WButton("替换草稿组",()=>{
                if(!ReferenceEquals(candidateSet,p)||!JsonNode.DeepEquals(d.Project,candidateBase))throw new InvalidOperationException("输入已变化，请重新预览");
                if(!Confirm($"用 {groups.Count} 个候选替换草稿中的 {d.Groups.Count} 组？可撤销。","应用参数扫描"))return;
                d.Edit(q=>q["groups"]=groups.DeepClone(),0,d.Phase);
                Redraw();Note("已生成候选 · 未保存");
            },true);
            var header=Split(Txt($"候选 · {groups.Count}",15,Ink,true),Row(WJob("导出 JSON",()=>WriteResult("HueLeaf-sweep.json",p.ToJsonString(Printed))),action));
            target.Content=Card(Stack(header,new ScrollViewer{MaxHeight=350,Content=list,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled}));
        }
        async Task Preview()
        {
            int group=d.Group,phase=d.Phase,bal=balancePhase,rev=d.Revision;
            string input=candidatesText;
            int[] widths=Pulse.CandidateWidths(input);
            if(bal==phase)throw new ArgumentException("扫描与补偿应选择不同的相位");
            var expected=d.Project;
            var req=new JsonObject{["group"]=group,["phase"]=phase,["values"]=new JsonArray(widths.Select(n=>(JsonNode?)JsonValue.Create(n)).ToArray()),["rev"]=rev};
            if(bal>=0)req["balance"]=bal;
            var result=await Api("sweep",req);
            var live=await Api("status");
            if(d!=waveDraft||expected!=d.Project||group!=d.Group||phase!=d.Phase||bal!=balancePhase||input!=candidatesText)return;
            if(live["rev"]!.GetValue<int>()!=rev||gen!=live["storageGeneration"]!.GetValue<long>())throw new InvalidOperationException("工程有更新，按 F5 同步");
            candidateBase=expected;candidateSet=result;candidateGroup=group;candidatePhase=phase;
            feedback.Text=$"{widths.Length} 组　·　r{rev}";
            ShowCandidates();
        }
        UIElement Form()
        {
            target=new ContentControl{HorizontalContentAlignment=HorizontalAlignment.Stretch};
            feedback=Txt("",13,Muted);
            d.Clamp();
            if(balancePhase>=d.Wave.Length||balancePhase==d.Phase)balancePhase=-1;
            var source=WNamed(Choice(d.Names,d.Group,double.NaN),"来源组");
            source.SelectionChanged+=(_,_)=>{if(source.SelectedIndex<0)return;d.Group=source.SelectedIndex;d.Phase=0;balancePhase=-1;Redraw();};
            var phase=Choice(d.PhaseNames,d.Phase,double.NaN);
            var balance=Choice(["不补偿",..d.PhaseNames],balancePhase+1,double.NaN);
            phase.SelectionChanged+=(_,_)=>{if(phase.SelectedIndex<0)return;d.Phase=phase.SelectedIndex;Clear();if(d.Phase==balancePhase)balance.SelectedIndex=0;};
            balance.SelectionChanged+=(_,_)=>{balancePhase=balance.SelectedIndex-1;Clear();};
            var values=Input(candidatesText,double.NaN);
            values.MaxLength=240;
            values.TextChanged+=(_,_)=>{candidatesText=values.Text;Clear();};
            var interval=WButton("等差填充",()=>{
                var a=Input("2",90);var b=Input("10",90);var step=Input("2",90);
                WDialog("等差填充",Row(WField("起点 / t",a),WField("终点 / t",b),WField("步长 / t",step)),()=>{
                    var x=WNum(a,1,83,"起点");var y=WNum(b,1,83,"终点");int by=WNum(step,1,83,"步长");
                    if((Math.Abs(x-y)/by)+1>28)throw new ArgumentException("候选数超过 28，请增大步长");
                    values.Text=string.Join(", ",Enumerable.Range(0,Math.Abs(x-y)/by+1).Select(j=>x+j*by*(x>y?-1:1)));
                },"填充",370);
            });
            var run=WJob("预览候选",()=>WReady(d,Preview),true);
            values.KeyDown+=(_,e)=>{if(e.Key==Key.Enter&&run.IsEnabled){e.Handled=true;run.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));}};
            var right=Stack(Card(Stack(Txt("扫描范围",15,Ink,true),WField("来源组",source),WField("扫描相位",phase),
                WField("补偿相位",balance),WField("候选宽度 / t",values),Row(interval,run),feedback)),
                Card(Stack(Txt("当前编排",15,Ink,true),
                    Txt((d.Mode switch{"parallel"=>"同屏并行","serial"=>"逐组串行",_=>"正反序"})+$"    {d.Cycles} 轮    {d.Ticks} t / 扫",13,Muted),
                    Row(Btn("参数",()=>WSettings(d,Redraw)),WJob("执行顺序",()=>WReady(d,Plan))))));
            var left=Stack(target,Card(Stack(Split(Txt($"组间对照 · {d.Groups.Count}",15,Ink,true),Row(
                WButton("新增组",()=>{d.InsertGroup(false);Redraw();},false,d.Groups.Count<28),Btn("波形编辑",()=>Navigate("wave")))),GroupList())));
            ShowCandidates();
            return Page("参数扫描",Two(left,right,282),
                WButton("撤销",()=>{d.Travel(false);Redraw();},false,d.CanUndo),
                WButton("重做",()=>{d.Travel(true);Redraw();},false,d.CanRedo),
                WJob("保存",async()=>{await WSave(d);if(current=="compare")Redraw();},false,d.Dirty),
                WJob("编译与运行",()=>WReady(d,()=>PlanRun("groups")),true));
        }
        host.Child=Form();return host;
    }
}
