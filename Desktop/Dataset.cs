namespace HueLeaf.Desktop;
public partial class MainWindow
{
    public async Task<(byte[] Data,string Title)?> PickDataset(){
        long initial=gen;
        var rows=(await Api("history")).AsArray().OfType<JsonObject>()
            .Where(r=>Str(r["kind"])=="groups"&&Str(r["mode"])=="hardware"&&Str(r["status"])=="completed"&&r["capture"]?.GetValue<bool>()==true).ToArray();
        if(rows.Length==0){
            Note("暂无已完成且带采集的实板分组记录");
            return null;
        }
        var checks=new List<CheckBox>();
        var items=new StackPanel();
        foreach(var r in rows){
            var line=new CheckBox{Content=Str(r["created"]).Replace("T"," ")+"　"+Str(r["title"])+"　·　"+Str(r["scans"])+" 扫",
                ToolTip=Str(r["id"]),Tag=Str(r["id"]),Margin=new(2,7,2,7),FontSize=13};
            checks.Add(line);items.Children.Add(line);
        }
        var extract=Btn("提取记录",()=>{},true);
        var pick=Dialog("从运行记录提取",Stack(Txt("选择带实拍的分组记录，最多 64 场。",13,Muted),
            new ScrollViewer{Content=items,MaxHeight=415,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},
            Row(Btn("清空",()=>checks.ForEach(c=>c.IsChecked=false)),extract)),690);
        extract.Click+=(_,_)=>pick.DialogResult=true;
        if(pick.ShowDialog()!=true)return null;
        var runIds=checks.Where(c=>c.IsChecked==true).Select(c=>c.Tag!.ToString()).ToArray();
        if(runIds.Length is <1 or >64)throw new InvalidDataException("请选择 1–64 场记录");
        var reply=await Api("training_dataset",new{runIds});
        if(initial!=gen)return null;
        var summary=reply["summary"]!;
        var title=$"实拍 {runIds.Length} 场 · {summary["trajectories"]} 条轨迹 · {summary["validSamples"]} 个有效点";
        if(summary["trainable"]?.GetValue<bool>()!=true)
            title+=" · 训练数据不足";
        if(summary["warnings"] is JsonArray notes&&notes.Count>0){
            if(!Confirm(title+"\n"+string.Join("\n",notes.Take(5).Select(n=>Str(n)))+"\n仍要载入？","采集质量"))return null;
        }
        return (Convert.FromBase64String(Str(reply["data"])),title);
    }
}
