using System;
using System.Linq;
using System.IO;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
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
    TrackSession? _mTracks;
    public bool MediaDirty => _mTracks?.Dirty==true;
    public void ResetMedia()
    {
        _mTracks=null;
        _moFile="";_moImage=null;_moSix=null;_moHistory.Clear();_moSelected=0;
        _moImported=false;_moLocalPoints.Clear();_moLocalWhite="";
        _mPaletteFile="";_mPaletteFileName="";_mBuilt=null;_mTable=null;
        _mvAssets=Array.Empty<string>();_mvLabels=Array.Empty<string>();_mvCompiled=null;_mvProfile=null;_mvCatalog=null;_mvPattern=0;_mvIndex=0;
    }

    public UIElement MultiPage()
    {
        var initial=Doc["advanced"]??throw new InvalidDataException("缺少多轨编排");
        if(_mTracks==null||(!_mTracks.Dirty&&!JsonNode.DeepEquals(_mTracks.Baseline,initial)))
        {
            _mTracks=new TrackSession();_mTracks.Use(initial);
            int visible=Array.FindIndex(_mTracks.Frames.ToArray(),f=>f?["pixels"]!=null||f?["rects"] is JsonArray {Count:>0});
            if(visible>=0)_mTracks.Select(visible);
        }
        TrackSession model=_mTracks;
        ContentControl table=new ContentControl {HorizontalContentAlignment=HorizontalAlignment.Stretch};
        ContentControl steps=new ContentControl {HorizontalContentAlignment=HorizontalAlignment.Stretch};
        ContentControl map=new ContentControl {HorizontalContentAlignment=HorizontalAlignment.Stretch};
        ContentControl editing=new ContentControl {HorizontalContentAlignment=HorizontalAlignment.Stretch};
        TextBlock summary=MSub("");
        ContentControl detail=new ContentControl {HorizontalContentAlignment=HorizontalAlignment.Stretch};
        TextBox px=Input("120",61);
        TextBox py=Input("70",61);
        string? checkpoint=null;
        bool expanded=false;
        string[] BankNames()=>model.Banks.Select((b,n)=>$"{n+1:D2}  {Ms(b!["name"],"波形表")}").ToArray();
        void ReadPixel()
        {
            int x=MInt(px,"X",0,239), y=MInt(py,"Y",0,239);
            model.PixelInfo(x,y,out string total,out string logs);
            detail.Content=Stack(MMono(total,MediaGreen,12),MScroll(MMono(logs,null,12),177));
        }
        void PixelAt(int x,int y)
        {
            px.Text=x.ToString();py.Text=y.ToString();ReadPixel();
        }
        async Task Save()
        {
            if(!JsonNode.DeepEquals(model.Baseline,Doc["advanced"]))throw new InvalidOperationException("多轨工程已有其他修订，请先导出当前草稿，再重新载入");
            if(model.Dirty){
                var snapshot=model.Draft.DeepClone();
                await SaveDoc("advanced",snapshot);
                model.Baseline=snapshot;
                if(model.Dirty)throw new InvalidOperationException("保存期间有改动，请重新保存");
            }
            summary.Text="已保存";
        }
        async Task Prepare()
        {
            await Save();
            var result=await Api("plan",new{kind="advanced",rev=Mi(Doc["rev"])});
            var first=result["batches"]![0]!;
            checkpoint=$"{Ms(result["scans"])} 扫　·　{Ms(result["bytes"])} B　·　≤ {Ms(first["upperMs"])} ms　·　FNV {Ms(first["fnv"])}";
            summary.Text=checkpoint;Note(checkpoint);
        }
        void Update()
        {
            model.Normalize();
            summary.Text=model.Dirty?"草稿未保存":checkpoint??$"{model.Frames.Count} 步　·　{model.ScanCount} 扫";
            table.Content=TrackEditor();
            editing.Content=PhaseEdit();
            steps.Content=StepEditor();
            map.Content=MBankMap(model,Update,PixelAt);
            detail.Content=null;
        }
        void Change(Action action)
        {
            model.Apply(action);checkpoint=null;Update();
        }
        void SelectBank(int index)
        {
            model.Bank=index;model.Phase=model.PhaseEnd=0;Update();
        }
        void LoadFile()
        {
            var open=new OpenFileDialog{Filter="DW 工程|*.json"};
            if(open.ShowDialog(this)!=true)return;
            var project=MReadJson(open.FileName,35000000);
            project=project["advanced"]?.DeepClone()??project;
            TrackSession.Validate(project);
            Change(()=>{model.Draft=project;model.Select(0);});
        }
        void Matrix()
        {
            Change(()=>{
                var rows=new JsonArray();var cols=new JsonArray();
                for(int i=0;i<8;i++){rows.Add(new JsonArray(16,16+i*26,208,26,i));cols.Add(new JsonArray(16+i*26,16,26,208,i));}
                model.Draft=new JsonObject{["name"]="8 × 8 动作矩阵",["pll"]=Mi(model.Draft["pll"],7),
                    ["banks"]=new JsonArray(model.Table.DeepClone()),
                    ["frames"]=new JsonArray(new JsonObject{["bank"]=0,["repeat"]=1,["rects"]=rows},new JsonObject{["bank"]=0,["repeat"]=1,["rects"]=cols})};
                model.Select(0);
            });
        }
        void JsonEdit()
        {
            var box=MCodeBox(model.Draft.ToJsonString(MediaPrint),430);
            var window=new Window{Owner=this,Title="多轨工程 · JSON",Width=715,Height=565,
                WindowStartupLocation=WindowStartupLocation.CenterOwner,Background=BrushOf("#F4F6F7"),ResizeMode=ResizeMode.NoResize};
            window.Content=new Border{Padding=new Thickness(16),Child=Stack(box,Row(MClick("取消",window.Close),MClick("应用",()=>{
                var edited=JsonNode.Parse(box.Text)??throw new InvalidDataException("工程为空");TrackSession.Validate(edited);
                Change(()=>{model.Draft=edited;model.Select(0);});window.Close();
            },true)))};
            window.ShowDialog();
        }
        UIElement TrackEditor()
        {
            var store=Choice(BankNames(),model.Bank,144);
            var align=Choice(new[]{"尾部补零","头部补零"},Ms(model.Table["align"])=="start"?0:1,104);
            store.SelectionChanged+=(_,_)=>{if(store.SelectedIndex>=0)SelectBank(store.SelectedIndex);};
            align.SelectionChanged+=async(_,_)=>await Guard(()=>{Change(()=>model.Table["align"]=align.SelectedIndex==0?"start":"end");return Task.CompletedTask;});
            var lines=new StackPanel();
            for(int i=0;i<8;i++)
            {
                int slot=i;var phases=model.Table["slots"]![i]!;
                var label=Btn(i.ToString(),()=>{model.Slot=slot;model.Phase=model.PhaseEnd=0;Update();},model.Slot==i);
                label.Padding=new Thickness(2,0,2,0);label.MinHeight=26;
                label.ToolTip=i==3?"固定保持":$"动作槽 {i}";
                var text=MMono(TrackSession.Notation(phases),"#D6E6ED",12);
                text.TextWrapping=TextWrapping.NoWrap;text.TextTrimming=TextTrimming.CharacterEllipsis;text.ToolTip=text.Text;
                var line= MTrace(model,slot,Update);
                var length=MMono(TrackSession.Units(phases)+" t","#BECDCF",12);
                lines.Children.Add(MLine((42,label),(-3,line),(-2,text),(39,length)));
            }
            var graph=new Border { Background=BrushOf("#142127"), CornerRadius=new CornerRadius(7),
                Padding=new Thickness(10,7,9,7), Child=lines };
            var duplicate=MClick("复制表",()=>Change(()=>{
                if(model.Banks.Count>=8)throw new InvalidOperationException("最多 8 张表");
                var next=model.Table.DeepClone();next["name"]=Ms(model.Table["name"],"表")+" 副本";model.Banks.Add(next);model.Bank=model.Banks.Count-1;
            }));
            var remove=MClick("删表",()=>Change(()=>{
                if(model.Banks.Count==1)throw new InvalidOperationException("请保留至少一张表");
                if(model.Frames.Any(f=>Mi(f!["bank"])==model.Bank))throw new InvalidOperationException("有步骤引用此表，请先更改步骤绑定");
                foreach(var frame in model.Frames)if(Mi(frame!["bank"])>model.Bank)frame["bank"]=Mi(frame["bank"])-1;
                model.Banks.RemoveAt(model.Bank);
            }));
            return Stack(Row(MHeading("波形表"),store,align,duplicate,remove),graph);
        }
        void PhaseOperation(int times, bool reverse, int width)
        {
            if(model.Slot==3)return;
            var seq=model.Track;
            if(seq.Count==0)throw new InvalidOperationException("当前为空轨");
            int lo=Math.Min(model.Phase,model.PhaseEnd),hi=Math.Max(model.Phase,model.PhaseEnd);
            var slice=seq.Skip(lo).Take(hi-lo+1).Select(t=>t!.DeepClone()).ToList();
            if(reverse)slice.Reverse();
            if(width>0)
            {
                if(width<slice.Count)throw new InvalidOperationException("目标宽度小于相位数");
                int total=slice.Sum(v=>Mi(v[1])),source=0,dest=0;
                for(int j=0;j<slice.Count;j++){
                    source+=Mi(slice[j][1]);
                    int end=Math.Clamp((int)Math.Round(source*(double)width/total),dest+1,width-(slice.Count-1-j));
                    slice[j][1]=end-dest;dest=end;
                }
            }
            for(int j=lo;j<=hi;j++)seq.RemoveAt(lo);
            for(int j=0;j<times*slice.Count;j++)seq.Insert(lo+j,slice[j%slice.Count].DeepClone());
            model.Phase=lo;model.PhaseEnd=lo+times*slice.Count-1;
        }
        UIElement PhaseEdit()
        {
            var seq=model.Track;
            int lo=Math.Min(model.Phase,model.PhaseEnd),hi=Math.Max(model.Phase,model.PhaseEnd);
            var text=Input(TrackSession.Notation(seq),214);
            text.FontFamily=new FontFamily("Consolas");
            text.ToolTip="电平:宽度，例如 0:2。多个相位用空格分隔。";
            var set= MClick("写入",()=>Change(()=>{model.Table["slots"]![model.Slot]=TrackSession.ParseTrack(text.Text);model.Phase=model.PhaseEnd=0;}),true);
            text.KeyDown+=(_,e)=>{if(e.Key==Key.Enter){set.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));e.Handled=true;}};
            var list=new WrapPanel();
            for(int i=0;i<seq.Count;i++)
            {
                int ix=i;
                var p=seq[i]!;
                var b=Btn($"{Ms(p[0])} × {Mi(p[1])}",()=>{
                    model.PhaseEnd=ix;
                    if(!Keyboard.Modifiers.HasFlag(ModifierKeys.Shift))model.Phase=ix;
                    Update();
                },i>=lo&&i<=hi);
                b.Margin=new Thickness(0,2,5,2);b.Padding=new Thickness(8,3,8,3);
                list.Children.Add(b);
            }
            var phase=seq.Count>0?seq[model.Phase]:null;
            var level=Choice(MediaLevels,phase!=null?Array.IndexOf(MediaLevels,Ms(phase[0])):0,74);
            var len=Input(phase!=null?Ms(phase[1]):"1",47);
            var times=Input("2",52);
            var width=Input(seq.Count==0?"1":seq.Skip(lo).Take(hi-lo+1).Sum(v=>Mi(v![1])).ToString(),55);
            JsonNode NewPhase()=>new JsonArray(MediaLevels[level.SelectedIndex],MInt(len,"段宽",1,83));
            var edit = Stack(Row(MHeading("动作槽 "+model.Slot),text,set,MClick("复制",()=>{model.Copied=seq.ToJsonString();Note("已复制整轨");}),
                MClick("粘贴",()=>Change(()=>model.Table["slots"]![model.Slot]=JsonNode.Parse(model.Copied??throw new InvalidOperationException("未复制轨道"))))),
                list,Row(level,len,MSub("t"),MClick("应用",()=>Change(()=>{
                    var newItem=NewPhase();if(seq.Count==0)seq.Add(newItem);else for(int j=lo;j<=hi;j++)seq[j]=newItem.DeepClone();
                })),MClick("插入",()=>Change(()=>{int at=seq.Count==0?0:hi+1;seq.Insert(at,NewPhase());model.Phase=model.PhaseEnd=at;})),
                MClick("删除",()=>Change(()=>{if(seq.Count>0)for(int j=hi;j>=lo;j--)seq.RemoveAt(j);})),
                MClick("倒序",()=>Change(()=>PhaseOperation(1,true,0)))),
                Row(MSub("所选区间"),times,MClick("重复",()=>Change(()=>PhaseOperation(MInt(times,"总次数",1,83),false,0))),
                    width,MClick("伸缩",()=>Change(()=>PhaseOperation(1,false,MInt(width,"目标宽度",1,83))))));
            return model.Slot==3?MSub("动作槽 3 · 固定保持"):edit;
        }
        UIElement StepEditor()
        {
            int lo=Math.Min(model.Start,model.End),hi=Math.Max(model.Start,model.End);
            var list=new WrapPanel();
            for(int i=0;i<model.Frames.Count;i++){
                int index=i;var f=model.Frames[i]!;
                var button=Btn($"{i+1:D2}　表 {Mi(f["bank"])+1} × {Mi(f["repeat"],1)}",()=>{
                    model.Select(index,Keyboard.Modifiers.HasFlag(ModifierKeys.Shift));Update();
                },i>=lo&&i<=hi);button.Margin=new Thickness(0,2,6,2);list.Children.Add(button);
            }
            var linked=Choice(BankNames(),Mi(model.Active["bank"]),132);
            var count=Input(Mi(model.Active["repeat"],1).ToString(),53);
            void Move(int direction)
            {
                if(lo+direction<0||hi+direction>=model.Frames.Count)return;
                Change(()=>{
                    int i=direction<0?lo-1:hi+1;
                    var other=model.Frames[i];model.Frames.RemoveAt(i);model.Frames.Insert(direction<0?hi:lo,other);
                    model.Frame+=direction;model.Start+=direction;model.End+=direction;
                });
            }
            var count2=Input("2",56);var dx=Input("0",56);var dy=Input("0",56);
            var pll=Choice(new[]{"PLL 04","PLL 07"},Mi(model.Draft["pll"],7)==4?0:1,91);
            var ram=Choice(new[]{"12 MHz","24 MHz"},Mi(model.Draft["ram_mhz"],24)==12?0:1,102);
            var name=Input(Ms(model.Draft["name"],"多轨工程"),190);
            var commands=Stack(Row(MField("总次数",count2),MField("ΔX",dx),MField("ΔY",dy),MClick("区间展开",()=>Change(()=>model.ShiftFrames(MInt(dx,"ΔX",-239,239),MInt(dy,"ΔY",-239,239),MInt(count2,"总次数",2,210))))),
                Row(MClick("同步图案",()=>Change(()=>{
                    var active=model.Active;
                    for(int i=lo;i<=hi;i++)if(i!=model.Frame){
                        var f=model.Frames[i]!.AsObject();f.Remove("pixels");f.Remove("rects");
                        string key=model.Rects==null?"pixels":"rects";f[key]=active[key]!.DeepClone();
                    }
                })),MClick("步骤倒序",()=>Change(()=>{
                    var part=model.Frames.Skip(lo).Take(hi-lo+1).Select(x=>x!.DeepClone()).Reverse().ToArray();
                    for(int i=lo;i<=hi;i++)model.Frames[i]=part[i-lo];
                    model.Select(lo);
                })),MClick("生成 8 × 8 矩阵",Matrix)),
                Row(name,pll,ram,MClick("应用设置",()=>Change(()=>{
                    model.Draft["name"]=name.Text;model.Draft["pll"]=pll.SelectedIndex==0?4:7;model.Draft["ram_mhz"]=ram.SelectedIndex==0?12:24;
                }))));
            var options=MExpand("区间及工程设置",commands,expanded);
            options.Expanded+=(_,_)=>expanded=true;options.Collapsed+=(_,_)=>expanded=false;
            return Stack(Row(MHeading($"步骤　{model.Frame+1} / {model.Frames.Count}"),MSub($"{model.ScanCount} 扫　·　Shift 连选")),
                MScroll(list,168),Row(linked,count,MSub("扫"),MClick("应用",()=>Change(()=>{
                    int repeat=MInt(count,"重复",1,210);
                    for(int i=lo;i<=hi;i++){model.Frames[i]!["bank"]=linked.SelectedIndex;model.Frames[i]!["repeat"]=repeat;}
                    model.Bank=linked.SelectedIndex;
                })),MClick("前移",()=>Move(-1)),MClick("后移",()=>Move(1))),
                Row(MClick("复制",()=>Change(()=>model.ShiftFrames(0,0,2))),
                    MClick("新增",()=>Change(()=>{model.Frames.Insert(hi+1,new JsonObject{["bank"]=model.Bank,["repeat"]=1,["rects"]=new JsonArray()});model.Select(hi+1);})),
                    MClick("删除",()=>Change(()=>{
                        if(hi-lo+1>=model.Frames.Count)throw new InvalidOperationException("请保留至少一个步骤");
                        for(int i=hi;i>=lo;i--)model.Frames.RemoveAt(i);
                        model.Select(Math.Min(model.Frames.Count-1,lo));
                    }))),options);
        }

        Update();
        var left=Stack(Card(Stack(table,editing)),Card(steps));
        var right=Stack(Card(map),Card(Stack(MHeading("像素履历"),Row(px,py,MClick("读取",ReadPixel)),detail)));
        var flags=Row(MClick("撤销",()=>{model.Undo();checkpoint=null;Update();}),MClick("重做",()=>{model.Undo(true);checkpoint=null;Update();}),
            MClick("工程 JSON",JsonEdit),MClick("导入",LoadFile),MClick("导出工程",()=>MWriteJson("HueLeaf-DW.json",model.Draft)),
            MClick("重新载入",()=>{if(!model.Dirty||Confirm("放弃当前多轨草稿？")){model.Use(Doc["advanced"]!);checkpoint=null;Update();}}),summary);
        return Page("多轨编排",Stack(flags,Two(left,right,308)), MButton("保存",Save),MButton("编译检查",Prepare),
            MButton("导出执行包",async()=>{await Prepare();await Export("advanced","HueLeaf-DW.zip");}),
            MButton("运行",async()=>{await Save();await PlanRun("advanced");},true));
    }
}
