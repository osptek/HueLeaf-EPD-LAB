using Microsoft.Win32;
using System.Text.Json;
using System.Windows.Automation;

namespace HueLeaf.Desktop;
public partial class MainWindow
{
    // No script or model is loaded into the desk process. Candidate files are pure data.
    UIElement ExchangePage(){
        var summary=new ContentControl{HorizontalContentAlignment=HorizontalAlignment.Stretch};
        var d=WaveState();
        var filename=Txt("尚未载入候选",13,Muted);
        var verified=Txt("等待检查",13,Muted);
        var detail=Txt("导入后可检查相位、总扫数和编译指纹。",13,Muted);
        var holder=new ContentControl{Content=detail};
        var intro=Txt("离线接口  /  JSON",13,Muted);
        JsonNode? candidate=null;
        string fingerprint="";
        int revision=d.Revision;
        async Task ExportRequest(){
            await WReady(d,async()=>{
                var req=await Api("solver_request",new{rev=d.Revision});
                await WriteResult("request.json",req.ToJsonString(Printed));
            });
        }
        var apply=Btn("保存为新修订",()=>{},true);apply.IsEnabled=false;
        async Task ReadCandidate(){
            var open=new OpenFileDialog{Filter="候选工程|*.json",InitialDirectory=storage.Results};
            if(open.ShowDialog(this)!=true)return;
            candidate=null;fingerprint="";apply.IsEnabled=false;
            summary.Content=null;holder.Content=detail;
            filename.Text=open.SafeFileName;verified.Text="未通过检查";
            if(new FileInfo(open.FileName).Length>2_097_152)throw new InvalidDataException("候选文件限 2 MiB");
            var obj=JsonNode.Parse(await File.ReadAllTextAsync(open.FileName))?.AsObject()??throw new InvalidDataException("需要 JSON 对象");
            revision=Doc["rev"]!.GetValue<int>();
            var check=await Api("solver_check",new{rev=revision,candidate=obj});
            var rows=new StackPanel();
            double[] weights=[2,3,1,1.2];
            rows.Children.Add(Head(weights,"组名","逻辑电平","相位","总宽度"));
            foreach(var g in obj["project"]!["groups"]!.AsArray()){
                var values=Pulse.Read(g!["wave"]!);
                rows.Children.Add(Columns(weights,Txt(Str(g["name"]),13),new WavePlot(values,-1,true){Height=36},Mono(values.Length.ToString()),Mono(values.Sum(v=>v.Width)+" t")));
            }
            candidate=obj;fingerprint=Str(check["candidateSha256"]);
            verified.Text=$"已编译　{check["scans"]} 扫　·　{check["bytes"]} B";
            summary.Content=Card(Stack(Split(Txt("候选预览",15,Ink,true),Btn("编译明细",()=>Detail("编译明细",check))),rows));
            holder.Content=Mono("SHA-256　"+fingerprint[..16]+"…",13,Muted);
            apply.IsEnabled=true;
        }
        apply.Click+=(_,_)=>_=Guard(async()=>{
            if(candidate==null||!Discard()||!Confirm($"将候选保存为工程 r{revision+1}？\n指纹　{fingerprint[..16]}\n设备不会执行。","导入候选"))return;
            apply.IsEnabled=false;
            await Api("solver_apply",new{rev=revision,candidate,candidateSha256=fingerprint,confirm=true});
            await ReloadDoc();ResetWaveDraft();Navigate("wave");Note("已保存候选工程");
        });
        var request=Card(Stack(Split(Txt("当前工程",16,Ink,true),intro),Txt(Str(d.Project["name"]),18,Ink,true),
            Mono($"r{revision}　·　{d.Groups.Count} 组　·　PLL {d.Pll:D2}　·　{d.Ticks} t / 扫",14,Muted),
            Row(WJob("导出请求",ExportRequest),Btn("编辑波形",()=>Navigate("wave")))));
        var reply=Card(Stack(Txt("外部候选",16,Ink,true),filename,verified,holder,Row(WJob("选择文件",ReadCandidate),apply)));
        return Page("外部求解",Stack(Two(request,reply,394),summary),Btn("接口格式",()=>{
            Dialog("外部求解",Stack(Txt("1　导出当前修订的 request.json。"),
                Txt("2　用自己的程序处理请求，或运行源码中的示例。"),
                Mono("python examples/solver.py request.json candidate.json",13,Accent),
                Txt("3　选择 candidate.json，检查后保存。"),
                Txt("导出的请求含当前波形。候选文件只携带工程数据。",13,Muted))).ShowDialog();
        }));
    }
}
