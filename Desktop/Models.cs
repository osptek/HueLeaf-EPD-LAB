using System.Globalization;
using System.Security.Cryptography;
using System.Windows.Automation;
using Microsoft.Win32;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    const string BundleFilter="HueLeaf 模型 (*.hlmodel)|*.hlmodel";
    string modelName="";
    async Task<JsonNode> ImportBundle(string path){
        if(!Path.GetExtension(path).Equals(".hlmodel",StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("请选择 .hlmodel 文件");
        using var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read);
        if(f.Length is <=0 or >8_388_608)throw new InvalidDataException("文件为空或超过 8 MiB");
        var bytes=new byte[(int)f.Length];await f.ReadExactlyAsync(bytes);
        var digest=Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();
        var r=await Api("model_import",new{data=Convert.ToBase64String(bytes),sha256=digest});
        if(Str(r["id"])!=digest)throw new InvalidDataException("模型校验失败");
        modelName=Str(r["name"]);
        Note("已启用 "+modelName+"　·　"+digest[..12]);return r;
    }
    async Task PickModel(){
        var dialog=new OpenFileDialog{Filter=BundleFilter,CheckFileExists=true,Multiselect=false,Title="导入模型"};
        if(dialog.ShowDialog(this)!=true)return;
        var version=gen;Note("正在校验模型…");
        await ImportBundle(dialog.FileName);
        if(version==gen)Navigate("models");
    }
    public async Task ExportModel(string id,string name){
        Directory.CreateDirectory(storage.Results);
        var filename=string.Concat(name.Select(c=>Path.GetInvalidFileNameChars().Contains(c)?'_':c));
        var dialog=new SaveFileDialog{Filter=BundleFilter,FileName=filename+".hlmodel",DefaultExt=".hlmodel",AddExtension=true,
            InitialDirectory=storage.Results,OverwritePrompt=true};
        if(dialog.ShowDialog(this)!=true)return;
        var r=await Api("model_export",new{id});
        var bytes=Convert.FromBase64String(Str(r["data"]));
        if(Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant()!=id)
            throw new InvalidDataException("模型指纹不一致");
        var storeRoot=Path.TrimEndingDirectorySeparator(Path.GetFullPath(Path.Combine(storage.Archive,"models")))+Path.DirectorySeparatorChar;
        if(Path.GetFullPath(dialog.FileName).StartsWith(storeRoot,StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("导出时请选择模型库以外的目录");
        await File.WriteAllBytesAsync(dialog.FileName,bytes);Note("已导出 "+dialog.SafeFileName);
    }
    static string KindLabel(JsonNode row)=>Str(row["kind"])=="temporal-v1"?"时序回归":"序列计算图";
    UIElement ModelPage(){
        var body=new StackPanel();var header=Txt("载入中",13,Muted);var area=new ContentControl();
        async Task Switch(string id){await Api("model_select",new{id});Navigate("models");}
        async Task Remove(string id,string name){
            if(!Confirm("移除 “"+name+"” 的本地安装副本？原始模型包保留。","移除模型"))return;
            await Api("model_remove",new{id,confirm=true});Navigate("models");
        }
        async Task Load(){
            var index=await Api("model_list");
            var currentId=Str(index["active"],"");var items=index["items"]!.AsArray();
            header.Text=items.Count+" 个模型";
            var active=items.FirstOrDefault(item=>Str(item?["id"])==currentId);
            modelName=Str(active?["name"],"");
            if(active!=null){
                string hint=KindLabel(active);
                if(active["temperatureC"]!=null)hint+="　·　假定 "+active["temperatureC"]+" ℃";
                if(active["points"] is JsonArray pts)hint+="　·　"+pts.Count+" 个位置";
                area.Content=Stack(Split(Txt(modelName,21,Ink,true),Txt("使用中",13,Accent,true)),
                    Txt(hint,13,Muted),Mono("SHA-256  "+currentId,13,Muted),
                    Row(Btn("显色预测",()=>Navigate("predict"),true),MButton("停用",()=>Switch(""))));
            }else{
                area.Content=Stack(Txt("尚未启用模型",17,Ink,true),
                    Txt("选择 .hlmodel 文件，或用自己的逐扫记录训练。",14,Muted),
                    Row(Btn("训练模型",()=>Navigate("train")),Btn("查看格式",ModelHelp)));
            }
            body.Children.Clear();
            if(items.Count==0){body.Children.Add(Txt("模型库为空",14,Muted));return;}
            foreach(var item in items.Reverse()){
                var r=item!;var id=Str(r["id"]);var name=Str(r["name"]);
                var summary=Stack(Txt(name,15,Ink,true),Mono($"{KindLabel(r)}　·　{r["bytes"]!.GetValue<long>()/1024.0:N1} KiB　·　{id[..12]}",13,Muted));
                var buttons=Row();
                if(id==currentId)buttons.Children.Add(Txt("已启用   ",13,Accent,true));
                else buttons.Children.Add(MButton("启用",()=>Switch(id)));
                buttons.Children.Add(MButton("导出模型",()=>ExportModel(id,name)));
                buttons.Children.Add(MButton("移除模型",()=>Remove(id,name)));
                body.Children.Add(new Border{Child=Split(summary,buttons),Padding=new Thickness(5,14,5,14),
                    BorderThickness=new(0,0,0,1),BorderBrush=BrushOf(Line)});
            }
        }
        _=Guard(Load);
        var p=Page("模型管理",Stack(Card(area,20),Card(Stack(Split(Txt("本地模型",16,Ink,true),header),body))),
            Btn("刷新",()=>Navigate("models")), Btn("训练模型",()=>Navigate("train")),MButton("导入模型",PickModel,true));
        return p;
    }
    void ModelHelp(){
        Dialog("模型包",Stack(Txt("HueLeaf · .hlmodel",17,Ink,true),
            Txt("导入会校验长度、摘要和参数，再执行一次离线试算。成功后启用，失败不会替换原模型。"),
            Txt("支持时序回归与受限序列计算图，文件上限 8 MiB。校验值用于识别内容，不能证明作者身份。"),
            Txt("请只导入来源可信、已获授权的模型。",13,Muted))).ShowDialog();
    }
    string predictSlots="33333333";
    string predictArea="1";
    string predictPoint="118,118";
    string predictOrigin="手动输入";
    void OpenWavePrediction(WaveSession d){
        if(d.Ticks!=2||d.Pll!=7)throw new InvalidOperationException("当前预测只支持双单位、PLL 07");
        var drive=d.Wave.SelectMany(v=>Enumerable.Repeat(v.Code,v.Width)).ToList();
        int units=d.Mode=="parallel"?d.Widths.Max():drive.Count;
        while(drive.Count<(units+1)/2*2)drive.Add("0");
        var slots=new List<char>();
        for(int i=0;i<drive.Count;i+=2){
            var index=Array.FindIndex(OrderedPairs,x=>x[0]==drive[i]&&x[1]==drive[i+1]);
            if(index<0)throw new InvalidDataException($"第 {i/2+1} 扫的电平对不在模型输入表中");
            slots.Add((char)('0'+index));
        }
        predictSlots=string.Concat(Enumerable.Repeat(new string(slots.ToArray()),d.Cycles));
        var (_,_,w,h)=Pulse.Rect(d.Mode=="parallel"?d.Groups.Count:1,d.Mode=="parallel"?d.Group:0);
        predictArea=(w*h/57600.0).ToString("G12",CultureInfo.InvariantCulture);
        predictOrigin="仅推演 "+Pulse.GroupLabel(d.Group)+" 组，其他区域按保持计算";
        Navigate("predict");
    }
    static readonly string[][] OrderedPairs=[
        ["K","K"],["S","SK"],["W","W"],["0","0"],["SK","SK"],["SW","SW"],["WK","WK"],["S","S"]
    ];
    UIElement PredictPage(){
        var input=Input(predictSlots,double.NaN);input.FontFamily=new FontFamily("Consolas");input.MaxLength=4096;
        var x=Input(predictPoint,106);var area=Input(predictArea,118);
        var source=Txt(predictOrigin,12,Muted);
        var model=Txt("读取模型…",14,Accent,true);
        var panel=new ContentControl{HorizontalContentAlignment=HorizontalAlignment.Stretch};
        var locationHost=new ContentControl{Content=x};
        string? id=null;long change=0;
        void Invalidate(){change++;panel.Content=null;}
        input.TextChanged+=(_,_)=>{predictOrigin="手动输入";source.Text=predictOrigin;predictSlots=input.Text;Invalidate();};
        area.TextChanged+=(_,_)=>{predictArea=area.Text;Invalidate();};
        x.TextChanged+=(_,_)=>{predictPoint=x.Text;Invalidate();};
        async Task Calculate(){
            if(id==null){Navigate("models");return;}
            long requested=++change;
            if(!double.TryParse(area.Text,NumberStyles.Float,CultureInfo.InvariantCulture,out var a)||!double.IsFinite(a)||a<=0||a>1)
                throw new InvalidDataException("面积占比须大于 0 且不超过 1");
            int[] pos=predictPoint.Replace('，',',').Split(',').Select(q=>int.Parse(q.Trim(),CultureInfo.InvariantCulture)).ToArray();
            var slots=string.Concat(input.Text.Where(c=>!char.IsWhiteSpace(c)));
            if(pos.Length!=2||pos.Any(v=>v<0||v>239))throw new InvalidDataException("采样坐标应为 0–239 的两个整数");
            if(slots.Length is <1 or >4096||slots.Any(c=>c<'0'||c>'7'))throw new InvalidDataException("请输入 1–4096 位动作槽号 0–7");
            panel.Content=Txt("正在推演…",13,Muted);
            try{
                var result=await Api("predict",new{id,slots,area=a,point=pos});
                if(requested==change&&current=="predict")panel.Content=PredictionResult(result);
            }catch{panel.Content=null;throw;}
        }
        var run=MButton("预测",Calculate,true);run.IsEnabled=false;
        async Task Load(){
            var data=await Api("model_list");
            id=data["active"]?.ToString();
            var row=data["items"]!.AsArray().FirstOrDefault(r=>Str(r?["id"])==id);
            if(row==null){model.Text="未启用模型";panel.Content=Card(Row(Txt("选择现有模型或训练一个新模型。"),MButton("导入模型",PickModel,true),Btn("训练模型",()=>Navigate("train"))));return;}
            model.Text=Str(row["name"])+"　·　"+KindLabel(row);
            if(row["temperatureC"]!=null)model.Text+="　·　假定 "+row["temperatureC"]+" ℃";
            if(row["points"] is JsonArray points){
                string[] labels=points.Select(p=>p![0]+","+p[1]).ToArray();
                var idx=Array.IndexOf(labels,predictPoint);
                if(idx<0)idx=Array.IndexOf(labels,"118,118");
                var chooser=Choice(labels,Math.Max(0,idx),115);predictPoint=labels[chooser.SelectedIndex];
                chooser.SelectionChanged+=(_,_)=>{predictPoint=labels[chooser.SelectedIndex];Invalidate();};
                locationHost.Content=chooser;
            }
            run.IsEnabled=true;
        }
        _=Guard(Load);
        return Page("显色预测",Stack(Card(Stack(Split(model,source),
            Row(Txt("采样中心",13,Muted),locationHost,Txt("驱动面积占比",13,Muted),area,Txt("相对白底　·　单区域",12,Muted)),
            MField("动作槽　0–7　/　3 表示保持",input))),panel),Btn("模型管理",()=>Navigate("models")),run);
    }
    UIElement PredictionResult(JsonNode result){
        var lab=result["lab"]!.AsArray();var slots=Str(result["sequence"]);
        var num=Mono("",14,Ink,true);
        var graph=new TraceView{Height=307,Code=slots,Values=lab.Select(v=>v!.AsArray().Select(n=>n!.GetValue<double>()).ToArray()).ToArray()};
        var chart=TracePanel(graph,"相对 Lab",i=>num.Text=$"第 {i+1} 扫　·　槽 {slots[i]}　·　{Pair(slots,i)}",lab.Count-1);
        var csv=MButton("导出 CSV",async()=>{
            var rows=new System.Text.StringBuilder("scan,slot,dL,da,db\n");
            for(int i=0;i<lab.Count;i++)rows.AppendLine($"{i+1},{slots[i]},"+string.Join(",",graph.Values[i].Select(v=>v.ToString("G10",CultureInfo.InvariantCulture))));
            await WriteResult("prediction.csv",rows.ToString());
        });
        return Stack(chart,Split(Row(num,Txt("模型输出，未实测",13,Muted)),Row(csv,MButton("导出 JSON",()=>WriteResult("prediction.json",result.ToJsonString(Printed))))));
    }
}
