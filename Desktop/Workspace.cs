using System.Text.Json;
using System.Diagnostics;
using System.Windows.Threading;
using Microsoft.Win32;
using System.Text.Encodings.Web;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    readonly static JsonSerializerOptions Printed=new(){WriteIndented=true,Encoder=JavaScriptEncoder.UnsafeRelaxedJsonEscaping};
    async Task Initialize(){
        Note("载入工程…");
        await ReadLocations();await ReloadDoc();Status=await Api("status");
        ready=true;Navigate("home");RefreshStatus();
        if(!verifying)clock.Start();
        Note(string.IsNullOrEmpty(Str(Status["warning"],""))?"本机工作区":Status["warning"]!.ToString());
    }
    async Task ReadLocations(){
        var a=await Api("locations");
        storage=new(Str(a["results"]),Str(a["archive"]));gen=a["generation"]!.GetValue<long>();
    }
    void RefreshStatus(){
        var dev=Status["device"];
        endpoint.Text=dev!=null?Str(dev["port"])+" · E6":"未连接";
        if(current=="palette")_mRefreshPaletteNotice?.Invoke();
        var j=Status["job"];
        if(Status["active"]?.GetValue<bool>()==true){
            if(Str(j?["kind"])=="image")Note(Str(j?["mode"])=="hardware"?"静图刷新中":"离线编译静图");
            else Note($"{Str(j?["phase"],"执行中")}　{j?["done"]} / {j?["scans"]} 扫");
        }
        if(Str(Status["rev"])!=Str(Doc["rev"])||Status["storageGeneration"]?.GetValue<long>()!=gen){
            revLabel.Text="已更新 · F5";revLabel.Foreground=BrushOf("#A0530B");
            Note("工程有更新　按 F5 载入");
        }else revLabel.Foreground=BrushOf(Muted);
    }
    async Task Poll(){
        if(checking||!ready||leaving)return;checking=true;
        try{
            bool active=Status["active"]?.GetValue<bool>()==true;
            var before=Status["job"]?["status"]?.ToString();
            Status=await Api("status");RefreshStatus();
            if((active||before!=Status["job"]?["status"]?.ToString())&&Status["job"] is JsonObject j&&Status["active"]?.GetValue<bool>()!=true){
                Note("运行结束　"+Str(j["title"])+"　"+StatusName(Str(j["status"]))+"  "+Str(j["error"],""));
                if(current=="time")Navigate("time");
            }
        }catch(Exception e){Note(e.Message);}finally{checking=false;}
    }
    bool Discard()=>!(WaveDirty||MediaDirty)||Confirm("放弃未保存的修改？");
    async Task ReloadWorkspace(){
        if(!Discard())return;
        await ReadLocations();await ReloadDoc();ResetWaveDraft();ResetMedia();Navigate(current);Note("已载入 r"+Doc["rev"]);
    }
    Window Dialog(string title,UIElement content,double w=520,double? h=null){
        var win=new Window{Title=title,Owner=this,Icon=Icon,Width=w,MaxWidth=SystemParameters.WorkArea.Width*.95,
            MaxHeight=SystemParameters.WorkArea.Height*.9,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            FontFamily=FontFamily,FontSize=13,UseLayoutRounding=true,Foreground=BrushOf(Ink),Background=BrushOf("#F7F9FA"),
            ShowInTaskbar=false,Content=new ScrollViewer{Content=content,Padding=new Thickness(20),VerticalScrollBarVisibility=ScrollBarVisibility.Auto,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled}};
        if(h.HasValue)win.Height=h.Value;else win.SizeToContent=SizeToContent.Height;
        win.PreviewKeyDown+=(_,e)=>{if(e.Key==Key.Escape){win.Close();e.Handled=true;}};
        return win;
    }
    void Detail(string title,JsonNode json){
        var text=Input(json.ToJsonString(Printed),double.NaN);
        text.IsReadOnly=true;text.FontFamily=new FontFamily("Consolas, Microsoft YaHei UI");text.Height=440;
        text.VerticalScrollBarVisibility=ScrollBarVisibility.Auto;text.HorizontalScrollBarVisibility=ScrollBarVisibility.Auto;
        Dialog(title,Stack(text,Row(Btn("复制",()=>Clipboard.SetText(text.Text)),Btn("导出 JSON",()=>_=Guard(()=>WriteResult(title+".json",text.Text)),true))),760).ShowDialog();
    }
    async Task WriteResult(string file,string text){
        Directory.CreateDirectory(storage.Results);
        var picker=new SaveFileDialog{InitialDirectory=storage.Results,FileName=string.Concat(file.Select(c=>Path.GetInvalidFileNameChars().Contains(c)?'_':c)),OverwritePrompt=true,DefaultExt=Path.GetExtension(file)};
        if(picker.ShowDialog(this)==true){await File.WriteAllTextAsync(picker.FileName,text,Session.Utf8);Note("已导出 · "+picker.SafeFileName);}
    }
    void Help(){
        Dialog("帮助",Stack(Txt("HueLeaf EPD Lab Community  2.0",20,Ink,true),
            Card(Stack(Txt("Ctrl + N　新建波形　　 Ctrl + O　打开工程"),Txt("Ctrl + K　查找页面　　 F5　同步修订"),Txt("在波形图中选中相位，拖动平台改电平，拖动边界调宽度。"))),
            Txt("设备",15,Ink,true),Txt("通过原生 USB 连接已烧录 Lab 固件的设备。连接后检查 E6 规格及 HLUT/1 能力。实板运行前需单独确认。"),
            Txt("模型",15,Ink,true),Txt("模型管理可导入 .hlmodel。训练模型可使用 CSV 和已采集记录。显色预测只计算相对白底的 Lab。"),
            Txt("外部求解",15,Ink,true),Txt("导出工程请求，导入候选文件后检查编译结果。保存候选不会启动硬件。"),
            Txt("MCP",15,Ink,true),Txt("桌面端与 MCP 共用本机工作区。旧修订不能覆盖新工程。目录及接入配置见设置。"))).ShowDialog();
    }
    void GoToPage(){
        var query=Input("",double.NaN);var list=new ListBox{Height=360,BorderThickness=new Thickness(0),Padding=new Thickness(6)};
        var w=Dialog("查找页面",Stack(query,list),450);
        void Update(){list.ItemsSource=routes.Values.Select(v=>v.name).Where(x=>x.Contains(query.Text.Trim(),StringComparison.OrdinalIgnoreCase)).ToArray();list.SelectedIndex=0;}
        void Open(){if(list.SelectedItem is string label){w.Close();Navigate(routes.First(p=>p.Value.name==label).Key);}}
        query.TextChanged+=(_,_)=>Update();w.Loaded+=(_,_)=>query.Focus();
        w.KeyDown+=(_,e)=>{if(e.Key==Key.Enter)Open();else if(e.Key==Key.Down&&query.IsFocused)list.Focus();};
        list.MouseDoubleClick+=(_,_)=>Open();Update();w.ShowDialog();
    }
    void NewProject(){
        if(!ready)return;
        var name=Input("未命名工程",double.NaN);var make=Btn("新建",()=>{},true);
        var w=Dialog("新建波形工程",Stack(Txt("工程名"),name,Txt("当前已保存的波形保留在历史版本。",12,Muted),make),390);
        make.IsDefault=true;make.Click+=(_,_)=>w.DialogResult=true;
        w.Loaded+=(_,_)=>{name.Focus();name.SelectAll();};
        if(w.ShowDialog()==true&&Discard())_=Guard(async()=>{
            await SaveDoc("project",Session.Obj(new{name=name.Text.Trim(),mode="parallel",pll=7,ticks=2,cycles=1,groups=new[]{new{name="A",wave=new object[][]{["0",16]}}}}));
            ResetWaveDraft();Navigate("wave");
        });
    }
    async Task OpenProject(){
        if(!ready)return;
        var open=new OpenFileDialog{Filter="波形工程|*.json",InitialDirectory=storage.Results};
        if(open.ShowDialog(this)!=true||!Discard())return;
        if(new FileInfo(open.FileName).Length>16_777_216)throw new IOException("工程文件过大");
        var t=JsonNode.Parse(await File.ReadAllTextAsync(open.FileName))?.AsObject()??throw new InvalidDataException("工程格式无效");
        var p=t["project"]??t;
        if(p["wave"] is JsonArray wave)p=Session.Obj(new{name=Str(p["name"],"导入波形"),mode="parallel",pll=7,ticks=2,cycles=1,groups=new[]{new{name="A",wave}}});
        if(p["groups"] is JsonArray){await SaveDoc("project",p);ResetWaveDraft();Navigate("wave");}
        else if(p["banks"] is JsonArray){await SaveDoc("advanced",p);ResetMedia();Navigate("multi");}
        else throw new InvalidDataException("请选择波形或多轨工程");
    }
    async Task StopRun(){
        var response=await Api("stop");
        Note(response["requested"]?.GetValue<bool>()==true?"停止请求已发送，请核对回执":"未检测到运行任务");
    }
    static bool OtpOnly(JsonNode? device)=>device?["flags"] is JsonArray flags&&flags.Any(v=>v?.ToString()=="image-otp-only");
    static bool SupportsImage(JsonNode? device,JsonNode? format)=>format!=null&&device?["imageFormats"] is JsonArray formats&&formats.Any(v=>JsonNode.DeepEquals(format,v));
    const string OtpImageLimit="社区固件仅支持原生六色全刷。此色档可离线编译和导出。";
    async Task Devices(){
        var ports=(await Api("ports"))["ports"]!.AsArray();
        var status=await Api("status");var d=status["device"];
        var body=Stack(Txt("HueLeaf EPD Lab Community　·　HLUT/1",13,Muted));
        var win=Dialog("连接设备",body,485);
        void Add(UIElement el)=>body.Children.Add(new Border{Child=el,Margin=new(0,10,0,0)});
        if(d!=null){
            Add(Txt(Str(d["port"])+"　E6　240 × 240",18,Ink,true));
            Add(Txt("固件　"+Str(d["firmwareVersion"])+"　·　"+(OtpOnly(d)?"静图仅原生六色全刷":d["imageFormats"] is JsonArray a&&a.Count>0?"静图四档":"无静图支持"),13,Muted));
            if(OtpOnly(d))Add(Txt("每批波形先刷白一次，约 28 秒。分段续传无需重复刷白。",13,Muted));
            Add(Row(Btn("检查状态",()=>_=Guard(async()=>Detail("设备状态",await Api("probe")))),Btn("休眠",()=>_=Guard(async()=>{await Api("sleep_image");Note("已休眠");})),Btn("断开",()=>_=Guard(async()=>{await Api("disconnect");win.Close();await Poll();}))));
        }else{
            if(ports.Count==0)Add(Txt("未检测到 USB 设备。请接入已烧录 Lab 固件的设备。"));
            foreach(var p in ports){
                var port=Str(p!["port"]);
                Add(Card(Split(Txt(port+"　"+Str(p["name"])),Btn("连接",()=>_=Guard(async()=>{await Api("connect",new{port});win.Close();await Poll();Note("已连接 "+port);}),true))));
            }
            Add(Btn("重新检测",()=>{win.Close();_=Guard(Devices);}));
        }
        Add(Row(Btn("待核回执",()=>{win.Close();_=Guard(Receipts);})));
        win.ShowDialog();
    }
    async Task Receipts(){
        var info=await Api("pending");
        var body=Stack(Txt("待核回执",17,Ink,true));
        var pending=info["items"] as JsonArray;
        if(pending==null||pending.Count==0)body.Children.Add(Txt("没有待核回执",13,Muted));
        else foreach(var row in pending){
            string rid=Str(row?["runId"]),serial=Str(row?["serial"]);
            body.Children.Add(Card(Stack(Mono(rid),Txt(Str(row?["reason"]),13,Muted),
             Row(Btn("核对",()=>_=Guard(async()=>Detail("核对结果",await Api("reconcile",new{runId=rid,disposition="verify"})))),
                Btn("登记缺失",()=>_=Guard(async()=>{
                    if(Confirm("核实设备已下电且原回执无法恢复后再登记。将为 "+serial+" 保留一次未知事件。","登记缺失"))
                       Detail("核对结果",await Api("reconcile",new{runId=rid,disposition="unknown",serial}));
                }))))));
        }
        Dialog("设备记录",body,625).ShowDialog();
    }
    public async Task PlanRun(string kind,object? extra=null){
        int rev=Doc["rev"]!.GetValue<int>();
        var p=Session.Obj(extra);p["rev"]=rev;p["kind"]=kind;
        var report=await Api("plan",p);
        var st=await Api("status");var device=st["device"];bool connected=device!=null;
        bool image=kind=="image",otp=OtpOnly(device);
        bool allowed=connected&&(!image||SupportsImage(device,report["batches"]?[0]?["format"]));
        var cam=new CheckBox{Content="同步采集",IsEnabled=allowed&&Doc["camera"]?["desktopCalibrated"]?.GetValue<bool>()==true};
        cam.ToolTip=allowed?"请在光学采集保存屏幕四角":"需连接支持此任务的设备";
        ToolTipService.SetShowOnDisabled(cam,true);
        var offline=Btn("离线运行",()=>{},!allowed);var send=Btn("核对下发",()=>{},allowed);send.IsEnabled=allowed;
        string length=image?(allowed&&otp?"原生六色全刷 · 1 次":"静图 · 1 幅"):report["scans"]+" 扫";
        string hint=connected&&!allowed?(otp?OtpImageLimit:"当前固件不支持此静图格式。"):
            otp?(image?"同步采集仅存原片，不生成逐扫训练数据。":"每批先刷白一次，约 28 秒。准备时间另计。"):"";
        var body=Stack(Txt($"{length}　·　{report["bytes"]} B",20,Ink,true),
            Row(Txt("工程 r"+rev),Txt(connected?Str(device?["port"]):"未连接设备",13,Muted),cam));
        if(hint.Length>0)body.Children.Add(new Border{Child=Txt(hint,13,Muted),Margin=new Thickness(0,12,0,0)});
        body.Children.Add(new Border{Child=Row(Btn("编译详情",()=>Detail("编译详情",report)),offline,send),Margin=new Thickness(0,12,0,0)});
        var w=Dialog("编译检查",body,460);
        bool drive=false;
        send.Click+=(_,_)=>{drive=true;w.DialogResult=true;};offline.Click+=(_,_)=>w.DialogResult=true;
        if(w.ShowDialog()!=true)return;
        if(drive){
            var serial=Str(device?["serial"],"");if(serial=="")throw new IOException("USB 设备未返回标识");
            p["serial"]=serial;p["capture"]=cam.IsChecked==true;p["wireSha256"]=Str(report["wireSha256"]);
            var plan=await Api("plan",p);
            var hash=Str(plan["wireSha256"],"");
            if(hash.Length<16||plan["confirmToken"]==null)throw new IOException("未收到预检确认信息");
            if(Str(plan["firmwareVersion"])!=Str(device?["firmwareVersion"]))throw new IOException("设备固件已变化，请重新核对");
            if(!Confirm($"设备　{device!["port"]}　{serial}\n操作　{kind} · r{rev}\n长度　{length}\n采集　{(cam.IsChecked==true?"开启":"关闭")}\n指纹　{hash[..16]}\n\n执行后将改变屏幕画面。","实板下发"))return;
            p["wireSha256"]=hash;p["confirmToken"]=Str(plan["confirmToken"]);
        }
        p["mode"]=drive?"hardware":"offline";
        var started=await Api("run",p);Note("已提交 · "+Str(started["id"]));Navigate("time");
    }
}
