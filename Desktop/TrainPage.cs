using System.Globalization;
using System.Text;
using System.Windows.Automation;
using Microsoft.Win32;
using Microsoft.VisualBasic.FileIO;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    // A workspace change retires the old input, report and target model together.
    sealed class TrainSession(long generation)
    {
        internal readonly long Generation = generation;
        internal string Name = "时序模型", Seed = "2026", Ridge = "0.01";
        internal string FileLabel = "", ModelId = "", ModelName = "", Message = "";
        internal byte[]? Bytes;
        internal string[][] Rows = [];
        internal bool Busy, Generated, Error;
        internal JsonNode? FitReport, Result;
        internal Action? Refresh;
    }

    TrainSession? trainSession;
    const int TrainFileLimit = 16 * 1024 * 1024;

    static string LabelOrigin(JsonNode? report) => Str(report?["labelSource"]) switch
    {
        "synthetic" => "合成数据 · 仅供离线自检",
        "camera" => "来源标注 · 相机实拍",
        "mixed" => "来源标注 · 混合",
        "user" => "来源标注 · 用户数据",
        _ => "未标明来源"
    };

    static string[][] PreviewCsv(byte[] bytes)
    {
        if (bytes.Length is < 1 or > TrainFileLimit)
            throw new InvalidDataException("CSV 须为 1 字节至 16 MiB");
        var encoding = new UTF8Encoding(false,true);
        encoding.GetCharCount(bytes);
        using var stream = new MemoryStream(bytes,false);
        using var parser = new TextFieldParser(stream,encoding,false)
            { HasFieldsEnclosedInQuotes = true, TrimWhiteSpace = true };
        parser.SetDelimiters(",");
        string[] header = parser.ReadFields() ?? throw new InvalidDataException("CSV 缺少表头");
        header[0] = header[0].TrimStart('\uFEFF');
        string[] keys = [header.Contains("episode") ? "episode" : "sequence", "scan", "slot", "dL", "da", "db", "valid"];
        var cols = keys.Select(k => Array.IndexOf(header,k)).ToArray();
        if (cols.Take(6).Any(i=>i<0) || header.Distinct().Count()!=header.Length)
            throw new InvalidDataException("请核对 episode、scan、slot、dL、da、db 列名及重复列");
        var lines = new List<string[]>();
        while (!parser.EndOfData && lines.Count<6)
        {
            var fields = parser.ReadFields();
            if (fields==null) break;
            if (fields.Length!=header.Length)
                throw new InvalidDataException("字段数量与表头不一致");
            lines.Add(cols.Select(i=>i<0 ? "1" : fields[i].Length==0 ? "—" :
                         fields[i].Length<=100 ? fields[i] : fields[i][..99]+"…").ToArray());
        }
        if (lines.Count==0) throw new InvalidDataException("CSV 没有扫描记录");
        return lines.ToArray();
    }

    async Task<(string name,byte[] bytes)?> PickTrainingCsv(string title)
    {
        var dialog = new OpenFileDialog { Title=title, Filter="UTF-8 CSV|*.csv", CheckFileExists=true };
        if (dialog.ShowDialog(this)!=true) return null;
        await using var file = new FileStream(dialog.FileName,FileMode.Open,FileAccess.Read,FileShare.Read,
                                              65536,FileOptions.Asynchronous | FileOptions.SequentialScan);
        if (file.Length is <1 or > TrainFileLimit) throw new InvalidDataException("请选择 16 MiB 以内的非空 CSV");
        var bytes = new byte[(int)file.Length];
        await file.ReadExactlyAsync(bytes);
        return (dialog.SafeFileName,bytes);
    }

    UIElement TrainPreview(TrainSession state)
    {
        var grid = new StackPanel();
        double[] widths = [1.6,0.8,0.65,1,1,1,0.75];
        grid.Children.Add(Head(widths,"序列","扫号","槽","ΔL*","Δa*","Δb*","有效"));
        if (state.Bytes==null)
        {
            var help = Stack(Txt("每扫一行，保留保持槽和缺帧时刻。",14,Ink,true),
                Mono("episode,scan,slot,dL,da,db",14,Accent),
                Txt("可选列　valid、area、x、y、source",13,Muted),
                Txt("无效帧写 valid=0，颜色三列可留空。",13,Muted));
            help.Margin = new Thickness(14,18,10,14);
            grid.Children.Add(help);
            return grid;
        }
        foreach (var row in state.Rows)
        {
            var cells = row.Select((text,index) =>
            {
                string display=text;
                if(index is >=3 and <=5 && double.TryParse(text,NumberStyles.Float,CultureInfo.InvariantCulture,out var n) && double.IsFinite(n))
                    display=n.ToString("0.000",CultureInfo.InvariantCulture);
                var cell = Mono(display,13);
                cell.TextWrapping=TextWrapping.NoWrap;
                cell.TextTrimming=TextTrimming.CharacterEllipsis;
                cell.ToolTip=text;
                return cell;
            }).ToArray();
            grid.Children.Add(MRow(Columns(widths,cells)));
        }
        return grid;
    }

    UIElement TrainScores(JsonNode report,string modelName)
    {
        static string Count(JsonNode r,string k) => Mi(r[k]).ToString("N0",CultureInfo.InvariantCulture);
        bool external=Str(report["evaluation"])=="external";
        var metrics=new StackPanel();
        double[] w=[1.25,1,1,1,1.1];
        metrics.Children.Add(Head(w,"平均 ΔE76","中位数","P95","最大值","轨迹等权"));
        metrics.Children.Add(Columns(w,Mono(Mf(report["meanDE"],3),19,Accent,true),
            Mono(Mf(report["medianDE"],3),16),Mono(Mf(report["p95DE"],3),16),
            Mono(Mf(report["maxDE"],3),16),Mono(Mf(report["perTrajectoryMeanDE"],3),16)));
        double[] measures=[1.25,1,1,1.25];
        metrics.Children.Add(Head(measures,"数据","轨迹组","序列","有效点"));
        void Add(string name,string prefix)
        {
            metrics.Children.Add(Columns(measures,Txt(name,13),
                Mono(Count(report,prefix+"Trajectories")),Mono(Count(report,prefix+"Episodes")),
                Mono(Count(report,prefix+"Samples"))));
        }
        if(!external)Add("训练","train");
        Add(external?"外部复测":"留出","test");
        var heading=Split(Txt(external?"外部复测":"留出评估",16,Ink,true),
                          Txt(LabelOrigin(report),13,Str(report["labelSource"])=="camera"?Muted:"#985016",true));
        var detail=Txt($"{modelName}　·　{Count(report,"validSamples")} / {Count(report,"samples")} 扫有效",13,Muted);
        detail.TextTrimming=TextTrimming.CharacterEllipsis;
        detail.TextWrapping=TextWrapping.NoWrap;
        detail.ToolTip=detail.Text;
        var foot=Txt(external?"完整槽序列与训练组无重合。":"相同完整槽序列归入同一组。",12,Muted);
        return Stack(heading,detail,metrics,foot);
    }

    public UIElement TrainPage()
    {
        if (trainSession==null || trainSession.Generation!=gen) trainSession=new TrainSession(gen);
        TrainSession state=trainSession;
        TextBox name=Input(state.Name,double.NaN), seed=Input(state.Seed,110), ridge=Input(state.Ridge,110);
        name.MaxLength=72;
        name.TextChanged+=(_,_)=>state.Name=name.Text;
        seed.TextChanged+=(_,_)=>state.Seed=seed.Text;
        ridge.TextChanged+=(_,_)=>state.Ridge=ridge.Text;
        TextBlock file=Txt("",13,Muted),message=Txt("",13,Muted),target=Txt("",13,Ink,true);
        file.TextWrapping=TextWrapping.NoWrap;
        file.TextTrimming=TextTrimming.CharacterEllipsis;
        ProgressBar progress=new(){Height=4,Foreground=BrushOf(Accent),Background=BrushOf(Tint)};
        ContentControl preview=new(){HorizontalContentAlignment=HorizontalAlignment.Stretch};
        ContentControl scores=new(){HorizontalContentAlignment=HorizontalAlignment.Stretch};
        bool Valid()=>!leaving&&state.Generation==gen&&ReferenceEquals(state,trainSession);
        bool Visible()=>Valid()&&current=="train";
        async Task CheckWorkspace()
        {
            if (!Valid() || (await Api("status"))["storageGeneration"]?.GetValue<long>()!=state.Generation || !Valid())
                throw new InvalidOperationException("工作区已变化，请按 F5 重新载入");
        }
        async Task Work(string caption,Func<Task> action)
        {
            if (!Valid()||state.Busy) return;
            state.Busy=true;state.Message=caption;state.Error=false;
            state.Refresh?.Invoke();
            try
            {
                await CheckWorkspace();
                await action();
                if(state.Message==caption)state.Message="";
            }
            catch(Exception ex)
            {
                state.Error=true;state.Message=ex.Message;
                if(verifying)throw;
            }
            finally
            {
                state.Busy=false;
                if (Visible())
                {
                    state.Refresh?.Invoke();
                    if(state.Message.Length>0)Note(state.Message);
                }
            }
        }
        async Task LoadCsv(bool example,bool fromRun=false)
        {
            byte[] bytes;
            string label;
            if(example)
            {
                var data=await Api("training_sample");
                label=Str(data["name"],"synthetic.csv");
                bytes=Convert.FromBase64String(Str(data["data"],""));
            }
            else if(fromRun)
            {
                var selected=await PickDataset();
                if (selected==null)return;
                bytes=selected.Value.Data;
                string safe=new string(selected.Value.Title.Select(c=>Path.GetInvalidFileNameChars().Contains(c)?'_':c).ToArray());
                label=safe.EndsWith(".csv",StringComparison.OrdinalIgnoreCase)?safe:safe+".csv";
            }
            else
            {
                var selected=await PickTrainingCsv("导入逐扫数据");
                if (selected==null)return;
                (label,bytes)=selected.Value;
            }
            var rows=await Task.Run(()=>PreviewCsv(bytes));
            if (!Valid())return;
            state.FileLabel=label;state.Bytes=bytes;state.Rows=rows;state.Generated=example;
            if(example&&state.Name=="时序模型")state.Name="合成示例";
            if(!example&&state.Name=="合成示例")state.Name="时序模型";
            state.Result=null;state.FitReport=null;
            state.Message=example?"合成数据仅用于离线训练，不下发。":"CSV 已载入";
        }
        async Task SaveCsv()
        {
            if(state.Bytes==null)return;
            var dialog=new SaveFileDialog{Filter="CSV 文件|*.csv",FileName=state.FileLabel,InitialDirectory=storage.Results,
                DefaultExt=".csv",AddExtension=true,OverwritePrompt=true};
            if(dialog.ShowDialog(this)!=true || !Valid())return;
            await File.WriteAllBytesAsync(dialog.FileName,state.Bytes);
            state.Message="CSV 已保存";
        }
        async Task Fit()
        {
            if(state.Bytes==null)throw new InvalidOperationException("请先导入 CSV 或生成示例");
            if(string.IsNullOrWhiteSpace(state.Name)||state.Name.Trim()!=state.Name||state.Name.IndexOfAny(Path.GetInvalidFileNameChars())>=0)
                throw new InvalidOperationException("模型名不能包含文件名特殊符号或首尾空白");
            int splitSeed=MInt(seed,"划分种子",0,int.MaxValue);
            double factor=MNum(ridge,"正则系数",1e-6,1000);
            var data=await Task.Run(()=>Convert.ToBase64String(state.Bytes));
            await CheckWorkspace();
            var fit=await Api("model_train",new{data,name=state.Name,seed=splitSeed,ridge=factor});
            if(!Valid())return;
            state.ModelId=Str(fit["model"]?["id"],"");
            state.ModelName=Str(fit["model"]?["name"],state.Name);
            state.Result=state.FitReport=fit["report"]?.DeepClone();
            state.Message="训练完成，已启用 "+state.ModelName;
        }
        async Task Score()
        {
            var selected=await PickTrainingCsv("复测原文件或独立 CSV");
            if(selected==null)return;
            var data=await Task.Run(()=>Convert.ToBase64String(selected.Value.bytes));
            await CheckWorkspace();
            var result=await Api("model_evaluate",new{data,id=state.ModelId});
            if(!Valid())return;
            state.Result=result.DeepClone();
            state.Message="复测完成 · "+selected.Value.name;
        }
        async Task UseActive()
        {
            var list=await Api("model_list");
            if(!Valid())return;
            var active=Str(list["active"],"");
            var item=list["items"]!.AsArray().FirstOrDefault(v=>Str(v?["id"])==active);
            if(item==null||Str(item["kind"])!="temporal-v1")
                throw new InvalidOperationException("请先启用时序基线模型");
            if(active!=state.ModelId)state.FitReport=state.Result=null;
            state.ModelId=active;state.ModelName=Str(item["name"]);
            state.Message="已选复测模型";
        }
        Button Job(string text,string caption,Func<Task> action,bool primary=false)
            =>Btn(text,()=>_=Guard(()=>Work(caption,action)),primary);
        Button example=Job("生成示例","正在生成…",()=>LoadCsv(true));
        Button fromRun=Job("从运行记录","正在读取运行记录…",()=>LoadCsv(false,true));
        Button import=Job("导入 CSV","正在读取…",()=>LoadCsv(false));
        Button save=Job("保存 CSV","正在保存…",SaveCsv);
        Button train=Job("开始训练","正在训练…",Fit,true);
        Button use=Job("使用当前模型","正在读取…",UseActive);
        Button evaluate=Job("复测 CSV","正在复测…",Score);
        Button export=Job("导出模型","正在导出…",()=>ExportModel(state.ModelId,state.ModelName));
        Button exportReport=Job("导出报告","正在导出…",()=>WriteResult(state.ModelName+"-"+Str(state.Result?["evaluation"])+".json",
            state.Result!.ToJsonString(Printed)));
        Button restore=Btn("留出结果",()=>{state.Result=state.FitReport;state.Message="";state.Error=false;state.Refresh?.Invoke();});
        train.HorizontalAlignment=HorizontalAlignment.Stretch;
        message.TextWrapping=TextWrapping.Wrap;
        AutomationProperties.SetLiveSetting(message,AutomationLiveSetting.Polite);
        void Refresh()
        {
            if(!Valid())return;
            name.Text=state.Name;
            bool idle=!state.Busy,loaded=state.Bytes!=null,hasModel=state.ModelId.Length>0;
            file.Text=loaded?$"{state.FileLabel}　·　{state.Bytes!.Length/1024.0:0.#} KiB"+(state.Generated?"　·　合成数据":""):"UTF-8 CSV　·　上限 16 MiB";
            file.ToolTip=file.Text;
            message.Text=state.Message;
            message.Foreground=BrushOf(state.Error?"#A33821":Muted);
            message.Visibility=state.Message.Length>0?Visibility.Visible:Visibility.Collapsed;
            progress.IsIndeterminate=state.Busy;
            progress.Visibility=state.Busy?Visibility.Visible:Visibility.Collapsed;
            fromRun.IsEnabled=import.IsEnabled=example.IsEnabled=name.IsEnabled=seed.IsEnabled=ridge.IsEnabled=use.IsEnabled=idle;
            save.IsEnabled=train.IsEnabled=idle&&loaded;
            evaluate.IsEnabled=export.IsEnabled=idle&&hasModel;
            exportReport.IsEnabled=idle&&state.Result!=null;
            restore.Visibility=state.FitReport!=null&&state.Result!=state.FitReport?Visibility.Visible:Visibility.Collapsed;
            restore.IsEnabled=idle;
            target.Text=hasModel?state.ModelName+"  ·  "+state.ModelId[..Math.Min(10,state.ModelId.Length)]:"未选择复测模型";
            target.ToolTip=hasModel?state.ModelId:null;
            preview.Content=TrainPreview(state);
            scores.Content=state.Result==null?Stack(Txt("评估",16,Ink,true),Txt("训练后显示留出误差。复测可选已经安装的时序模型。",13,Muted)):
                TrainScores(state.Result,state.ModelName);
        }
        state.Refresh=Refresh;
        Refresh();
        var source=Card(Stack(Split(MHeading("逐扫记录"),Row(example,import,fromRun,save)),file,preview));
        var settings=Card(Stack(Split(MHeading("训练参数"),Mono("temporal-v1",12,Muted)),
            MField("模型名称",name),Row(MField("划分种子",seed),MField("正则系数",ridge)),
            MSub("训练后保存并启用新模型。"),train,progress,message));
        var evaluation=Card(Stack(scores,Row(restore,exportReport)));
        var tools=Card(Stack(MHeading("复测与导出"),target,Row(use,evaluate),export,
            MSub("原文件复测留出组。新 CSV 不得含训练轨迹。")));
        return Page("训练模型",Two(Stack(source,evaluation),Stack(settings,tools),304),
            Btn("模型管理",()=>Navigate("models")),Btn("显色预测",()=>Navigate("predict")));
    }
}
