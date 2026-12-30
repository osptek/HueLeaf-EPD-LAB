using System.Globalization;
using System.Windows.Automation;
using System.Windows.Controls.Primitives;
using System.Windows.Data;
using System.Windows.Threading;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    WaveSession? waveDraft;
    double waveMagnification=1;
    bool waveProcessing;
    long waveGeneration;
    string candidatesText="2, 4, 6, 8, 10";
    int balancePhase=-1;
    JsonNode? candidateSet, candidateBase;
    int candidateGroup, candidatePhase;
    public bool WaveDirty=>waveDraft?.Dirty==true;
    public void ResetWaveDraft()
    {
        waveDraft=null;waveMagnification=1;balancePhase=-1;
        candidateSet=null;candidateBase=null;
        candidatesText="2, 4, 6, 8, 10";
    }
    WaveSession WaveState()
    {
        if(waveDraft==null || !waveDraft.Dirty &&
            (gen!=waveGeneration||!JsonNode.DeepEquals(waveDraft.Baseline,Doc["project"]))){
            ResetWaveDraft();
            waveDraft=new WaveSession(Doc);waveGeneration=gen;
        }
        if(gen==waveGeneration && JsonNode.DeepEquals(waveDraft.Baseline,Doc["project"]))
            waveDraft.Saved(Doc["rev"]!.GetValue<int>(),waveDraft.Baseline);
        return waveDraft;
    }
    static string WName(TextBox box)
    {
        string t=box.Text.Trim();
        if(t.Length<1||t.Length>70||t.Any(char.IsControl))throw new ArgumentException("名称需要 1–70 个可见字符");
        return t;
    }
    static int WNum(TextBox t,int low,int high,string name)
    {
        if(int.TryParse(t.Text.Trim(),out int x)&&x>=low&&x<=high)return x;
        t.Focus();t.SelectAll();
        throw new ArgumentException($"{name}需为 {low}–{high} 的整数");
    }
    static T WNamed<T>(T element, string name) where T:FrameworkElement
    {
        AutomationProperties.SetName(element,name);
        return element;
    }
    StackPanel WField(string label,FrameworkElement el)
    {
        WNamed(el,label);
        var col=new StackPanel();
        var caption=Txt(label,12,Muted);caption.Margin=new Thickness(0,0,0,5);
        col.Children.Add(caption);col.Children.Add(el);
        return col;
    }
    Button WButton(string text,Action action,bool primary=false,bool enable=true)
    {
        var b=Btn(text,()=>_ =Guard(()=>{action();return Task.CompletedTask;}),primary);
        b.IsEnabled=enable;
        return b;
    }
    Button WJob(string text,Func<Task> action,bool primary=false,bool enable=true)
    {
        Button? b=null;
        b=Btn(text,()=>_ =Guard(async()=>{
            if(waveProcessing)return;
            waveProcessing=true;b!.IsEnabled=false;
            try{await action();}finally{waveProcessing=false;b.IsEnabled=enable;}
        }),primary);
        b.IsEnabled=enable;return b;
    }
    DataGrid WTable(string label,params (string label,string property,double weight)[] cols)
    {
        var grid=WNamed(new DataGrid{IsReadOnly=true,CanUserAddRows=false,CanUserDeleteRows=false,CanUserSortColumns=false,
            AutoGenerateColumns=false,CanUserReorderColumns=false,SelectionMode=DataGridSelectionMode.Single,
            SelectionUnit=DataGridSelectionUnit.FullRow,EnableRowVirtualization=true,
            HorizontalScrollBarVisibility=ScrollBarVisibility.Auto,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
            FontFamily=new FontFamily("Cascadia Mono, Consolas, Microsoft YaHei UI"),FontSize=13},label);
        var cell=new Style(typeof(DataGridCell),TryFindResource(typeof(DataGridCell)) as Style);
        var active=new Trigger{Property=DataGridCell.IsSelectedProperty,Value=true};
        active.Setters.Add(new Setter(Control.BackgroundProperty,BrushOf(Tint)));
        active.Setters.Add(new Setter(Control.ForegroundProperty,BrushOf(Accent)));
        cell.Triggers.Add(active);grid.CellStyle=cell;
        foreach(var c in cols)
            grid.Columns.Add(new DataGridTextColumn{Header=c.label,Binding=new Binding(c.property),MinWidth=45,Width=new DataGridLength(c.weight,DataGridLengthUnitType.Star)});
        // WPF's initial off-screen measure may leave star columns at MinWidth.
        // Recompute only on actual viewport changes so column resizing remains available.
        grid.SizeChanged+=(_,e)=>{
            if(!e.WidthChanged||e.NewSize.Width<120)return;
            double budget=Math.Max(1,e.NewSize.Width-SystemParameters.VerticalScrollBarWidth-3);
            double weight=cols.Sum(x=>x.weight);
            for(int i=0;i<cols.Length;i++)grid.Columns[i].Width=new DataGridLength(Math.Max(46,Math.Floor(budget*cols[i].weight/weight)));
        };
        return grid;
    }

    async Task WSave(WaveSession d)
    {
        if(d!=waveDraft||waveGeneration!=gen||!JsonNode.DeepEquals(d.Baseline,Doc["project"]))
            throw new InvalidOperationException("波形版本已更新。请先导出草稿，再按 F5 同步。");
        if(d.Dirty){
            var saved=d.Project.DeepClone();
            await SaveDoc("project",saved);
            if(waveDraft!=d||waveGeneration!=gen||!JsonNode.DeepEquals(saved,Doc["project"]))
                throw new InvalidOperationException("工作区已变化，请核对保存结果");
            d.Saved(Doc["rev"]!.GetValue<int>(),saved);
            if(d.Dirty)throw new InvalidOperationException("保存期间有新改动，请再次保存");
        }else{
            var status=await Api("status");
            if(status["rev"]?.ToString()!=Doc["rev"]?.ToString()||status["storageGeneration"]?.GetValue<long>()!=gen)
                throw new InvalidOperationException("工作区有更新，按 F5 同步");
        }
    }
    async Task WReady(WaveSession d,Func<Task> next)
    {
        if(d.Dirty&&!Confirm("先保存波形修改，再继续？","波形草稿"))return;
        await WSave(d);
        if(waveDraft!=d||d.Dirty)return;
        await next();
    }
    void WDialog(string title,UIElement form,Action ok,string accept="应用",double width=455)
    {
        var error=Txt("",12,"#A04123");error.Visibility=Visibility.Collapsed;
        var apply=Btn(accept,()=>{},true);
        var cancel=Btn("取消",()=>{});cancel.IsCancel=true;
        var buttons=Row(cancel,apply);buttons.HorizontalAlignment=HorizontalAlignment.Right;
        var win=Dialog(title,Stack(form,error,buttons),width);
        apply.IsDefault=true;
        apply.Click+=(_,_)=>{
            try{ok();win.DialogResult=true;}
            catch(ArgumentException ex){error.Text=ex.Message;error.Visibility=Visibility.Visible;}
        };
        win.ShowDialog();
    }
    void WTransform(WaveSession d,Action refresh)
    {
        var w=d.Wave;
        var a=Choice(d.PhaseNames,d.Phase,175);var b=Choice(d.PhaseNames,w.Length-1,175);
        var op=Choice(["重复选区","反转时序","缩放宽度","仅保留选区"],0,175);
        var count=Input("2",175);
        op.SelectionChanged+=(_,_)=>count.IsEnabled=op.SelectedIndex is 0 or 2;
        WDialog("脉冲块",Stack(Row(WField("起始相位",a),WField("结束相位",b)),Row(WField("操作",op),WField("次数 / 倍率",count))),()=>{
            if(!double.TryParse(count.Text,NumberStyles.Float,CultureInfo.InvariantCulture,out var n)&&op.SelectedIndex is 0 or 2)
                throw new ArgumentException("请输入有效数值");
            var result=Pulse.Transform(w,a.SelectedIndex,b.SelectedIndex,op.SelectedIndex,n);
            d.ChangeWave(result,op.SelectedIndex==3?0:a.SelectedIndex);refresh();
        });
    }
    void WExpression(WaveSession d,Action refresh)
    {
        var box=Input(Pulse.Summary(d.Wave),double.NaN);
        box.AcceptsReturn=true;box.MaxLength=5000;box.TextWrapping=TextWrapping.Wrap;box.Height=174;box.VerticalContentAlignment=VerticalAlignment.Top;
        box.FontFamily=new FontFamily("Cascadia Mono, Consolas");box.VerticalScrollBarVisibility=ScrollBarVisibility.Auto;
        WDialog("编辑表达式",Stack(WField("电平 : 宽度",box),Mono("(SW:2 W:4)×3 0:2 K:1",13,Muted)),()=>{
            d.ChangeWave(Pulse.Parse(box.Text),0);refresh();
        },"写入",610);
    }
    void WSettings(WaveSession d,Action refresh)
    {
        var mode=Choice(["同屏并行","逐组串行","正反序"],Array.IndexOf(new[]{"parallel","serial","abba"},d.Mode),175);
        var ticks=Input(d.Ticks.ToString(),175);var cycles=Input(d.Cycles.ToString(),175);var pll=Choice(["04","07"],d.Pll==7?1:0,175);
        var name=Input(d.Project["name"]!.ToString(),double.NaN);name.MaxLength=70;
        WDialog("工程参数",Stack(WField("工程名",name),Row(WField("编排方式",mode),WField("PLL",pll)),Row(WField("每扫单位",ticks),WField("循环次数",cycles))),()=>{
            d.Edit(q=>{q["name"]=WName(name);q["mode"]=new[]{"parallel","serial","abba"}[mode.SelectedIndex];
                q["ticks"]=WNum(ticks,1,83,"每扫单位");q["cycles"]=WNum(cycles,1,210,"循环次数");q["pll"]=pll.SelectedIndex==1?7:4;});
            refresh();
        });
    }
    async Task WMulti(WaveSession d)
    {
        var batch=d.Batch;int revision=d.Revision;
        var p=await Api("plan",new{rev=revision,kind="groups"});
        if(d.Dirty||d.Revision!=revision||d.Batch!=batch||d!=waveDraft)return;
        var advanced=Pulse.MultiTrack(d.Project,p["batches"]![batch]!);
        if(MediaDirty){Note("多轨页有未保存的修改");return;}
        if(!Confirm($"将第 {batch+1} 批转入多轨？原多轨保留在历史版本。"))return;
        if(Doc["rev"]?.GetValue<int>()!=revision)throw new InvalidOperationException("工程已变化，请重试");
        await SaveDoc("advanced",advanced);ResetMedia();Navigate("multi");
    }
    async Task WPoint(WaveSession d,int x,int y)
    {
        var p=await Api("point",new{batch=d.Batch,x,y});
        if(d.Dirty||d!=waveDraft||Doc["rev"]?.ToString()!=(await Api("status"))["rev"]?.ToString())
            throw new InvalidOperationException("波形已变化，请重试");
        var grid=WTable("逐扫电平",("扫号","N",1),("表","Bank",1),("槽","Code",1),("电平 · 宽度 t","Seq",4));
        grid.MaxHeight=370;
        grid.ItemsSource=p["path"]!.AsArray().Select((z,i)=>new{N=i+1,Bank=z!["bank"]!.GetValue<int>()+1,
            Code=z["code"]!.GetValue<int>(),Seq=Pulse.Summary(Pulse.Read(z["wave"]!))}).ToArray();
        Dialog($"像素 ({x}, {y})",Stack(Txt($"{p["group"]?.ToString()??"白参照"}　·　{p["cycles"]} 轮",15,Ink,true),grid),610).ShowDialog();
    }
    void WInspect(WaveSession d)
    {
        var (rx,ry,rw,rh)=Pulse.Rect(d.Mode=="parallel"?d.Groups.Count:1,d.Mode=="parallel"?d.Group:0);
        var x=Input((rx+rw/2).ToString(),122);var y=Input((ry+rh/2).ToString(),122);
        var go=Btn("查看",()=>{},true);var win=Dialog("像素查询",Stack(Row(WField("X",x),WField("Y",y)),go),330);
        go.IsDefault=true;go.Click+=(_,_)=>win.DialogResult=true;
        if(win.ShowDialog()==true)_=Guard(()=>WReady(d,()=>WPoint(d,WNum(x,0,239,"X"),WNum(y,0,239,"Y"))));
    }
    UIElement WGroupMap(WaveSession d,Action<int> choose)
    {
        int count=d.Groups.Count,cols=(int)Math.Ceiling(Math.Sqrt(count+1)),rows=(count+cols)/cols;
        var cells=new UniformGrid{Columns=cols,Rows=rows,MaxWidth=232};
        for(int i=0;i<count;i++){
            var j=i;var b=Btn(Pulse.GroupLabel(i),()=>choose(j),j==d.Group);
            b.Padding=new Thickness(0);b.Margin=new Thickness(3);b.MinHeight=26;b.Height=Math.Min(44,210/rows);
            b.ToolTip=d.Names[i];b.HorizontalContentAlignment=HorizontalAlignment.Center;
            AutomationProperties.SetName(b,d.Names[i]);cells.Children.Add(b);
        }
        var white=Txt("白",12,Muted);white.HorizontalAlignment=HorizontalAlignment.Center;cells.Children.Add(white);
        return new Border{Background=BrushOf("#F2F6F6"),CornerRadius=new CornerRadius(5),Padding=new Thickness(7),Child=cells};
    }
}
