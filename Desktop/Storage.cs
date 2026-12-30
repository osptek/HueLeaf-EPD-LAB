using System.Diagnostics;
using Microsoft.Win32;
using System.Windows.Media.Imaging;
using System.Text.Json;
using System.Windows.Controls.Primitives;

namespace HueLeaf.Desktop;
public partial class MainWindow
{
    static string StatusName(string s)=>s switch{"completed"=>"完成","running"=>"运行中","compiled"=>"已编译","failed"=>"失败","cancelled"=>"已停止","needs_review"=>"待核对","stopped"=>"已停止","aborted"=>"中止",_=>s};
    static string KindName(string s)=>s switch{"groups"=>"波形组","motion"=>"动画","advanced"=>"多轨","title"=>"开屏","image"=>"静图","library"=>"归档",_=>s};
    static string RunCount(JsonNode row, bool compact=false){
        if(Str(row["kind"])!="image")
            return compact ? $"{row["scans"]} 扫" : $"{row["done"]} / {row["scans"]} 扫";
        if(compact || Str(row["mode"])=="offline")return "1 幅";
        if(Str(row["status"])!="completed")return "静图 1 幅";
        return Str(row["countUnit"])=="refresh" ? "整屏刷新 1 次" : $"1 幅 · {row["done"]} 扫";
    }
    static void OpenFolder(string dir){
        Directory.CreateDirectory(dir);
        Process.Start(new ProcessStartInfo(dir){UseShellExecute=true});
    }
    static string? BrowseFolder(Window win,string initial){
        var p=new OpenFolderDialog{Title="选择文件夹",InitialDirectory=initial,Multiselect=false};
        return p.ShowDialog(win)==true?p.FolderName:null;
    }
    UIElement SettingsPage(){
        var results=Input(storage.Results,double.NaN);var archive=Input(storage.Archive,double.NaN);
        UIElement FolderField(string name,TextBox box){
            return Stack(Txt(name,14,Ink,true),Split(box,Row(Btn("选择",()=>{var path=BrowseFolder(this,box.Text);if(path!=null)box.Text=path;}),Btn("打开",()=>_=Guard(()=>{if(!Directory.Exists(box.Text))throw new IOException("找不到目录");OpenFolder(box.Text);return Task.CompletedTask;})))));
        }
        async Task Apply(){
            if(!Discard())return;
            if(!Confirm("切换后载入所选目录中的工程，原文件保留在原处。","切换目录"))return;
            await Api("set_locations",new{results=results.Text.Trim(),archive=archive.Text.Trim(),confirm=true});
            await ReadLocations();ResetMedia();ResetWaveDraft();await ReloadDoc();
            Navigate("settings");Note("目录已保存");
        }
        var mcp=Path.Combine(Locations.AppDir,"HueLeaf.Community.MCP.exe");
        var exe=Input(mcp,double.NaN);exe.IsReadOnly=true;
        var tools=Txt("读取中",13,Muted);
        async Task CountTools(){
            var n=(await Api("mcp_list"))["tools"]!.AsArray().Count;
            tools.Text=n+" 个工具　·　stdio";
        }
        _=Guard(CountTools);
        return Page("设置",Stack(Card(Stack(
                FolderField("成果目录",results),FolderField("历史归档",archive),
                Split(Txt("切换目录不会移动已有文件。",12,Muted),Btn("应用",()=>_=Guard(Apply),true))),22),
            Card(Stack(Split(Txt("MCP",17,Ink,true),tools),exe,Row(
                Btn("复制命令",()=>{Clipboard.SetText("codex mcp add hueleaf-epd-community -- \""+mcp+"\"");Note("已复制注册命令");}),
                Btn("复制 JSON",()=>{Clipboard.SetText(JsonSerializer.Serialize(new{mcpServers=new Dictionary<string,object>{{"hueleaf-epd-community",new{command=mcp,args=Array.Empty<string>()}}}},Printed));Note("已复制配置");}),
                Btn("工具清单",()=>_=Guard(async()=>Detail("本机 MCP",await Api("mcp_list")))))),22),
            Card(Split(Txt("HueLeaf EPD Lab Community  2.0.0　·　Windows x64"),Btn("帮助",Help)))));
    }
    public Grid Columns(double[] weights,params UIElement[] cells){
        var g=new Grid();
        for(int i=0;i<cells.Length;i++){
            g.ColumnDefinitions.Add(new(){Width=new GridLength(weights[i],GridUnitType.Star)});
            var box=new Border{Child=cells[i],Padding=new(7,4,5,4)};Grid.SetColumn(box,i);g.Children.Add(box);
        }
        return g;
    }
    Border Head(double[] w,params string[] captions)=>new(){Child=Columns(w,captions.Select(v=>Txt(v,12,Muted)).ToArray()),Padding=new Thickness(5,4,5,4),Background=BrushOf("#F3F6F7")};
    Button LineButton(UIElement content,Action onClick,bool selected=false){
        var b=Btn("",onClick);b.HorizontalContentAlignment=HorizontalAlignment.Stretch;b.Content=content;
        b.Background=selected?BrushOf(Tint):Brushes.Transparent;b.BorderBrush=Brushes.Transparent;b.Padding=new(4,3,4,3);return b;
    }
    UIElement RecordsPage(){
        var search=Input("",260);search.ToolTip="名称、日期、记录编号";
        var filter=Choice(["全部","波形组","多轨","动画","静图"],0,115);
        var list=new StackPanel();var count=Txt("读取中",13,Muted);
        var job=Txt("",13,Muted);var pageNo=0;var things=new List<JsonNode>();
        double[] weights=[1.7,2.5,1,1,1,.95];
        void Update(){
            list.Children.Clear();
            var rows=things.Where(a=>(filter.SelectedIndex==0||KindName(Str(a["kind"]))==filter.Text)&&
                (Str(a["title"])+" "+Str(a["created"])+" "+Str(a["id"])).Contains(search.Text.Trim(),StringComparison.OrdinalIgnoreCase)).ToList();
            pageNo=Math.Clamp(pageNo,0,Math.Max(0,(rows.Count-1)/20));
            count.Text=$"{rows.Count} 条　·　{pageNo+1} / {Math.Max(1,(rows.Count+19)/20)}";
            foreach(var a in rows.Skip(pageNo*20).Take(20)){
                var t=Txt(Str(a["title"]),13);t.TextWrapping=TextWrapping.NoWrap;t.TextTrimming=TextTrimming.CharacterEllipsis;t.ToolTip=t.Text;
                var row=Columns(weights,Mono(Str(a["created"]).Replace('T',' '),13,Muted),t,Txt(KindName(Str(a["kind"])),13),Txt(Str(a["mode"])=="hardware"?"实板":"离线",13),Mono(RunCount(a,true)),Txt(StatusName(Str(a["status"])),13,Str(a["error"],"")==""?Accent:"#9B341A"));
                var line=LineButton(row,()=>_=Guard(()=>ResultDetail(Str(a["id"]))));
                list.Children.Add(line);
            }
            if(rows.Count==0)list.Children.Add(Txt("暂无运行记录",14,Muted));
        }
        async Task Load(){
            var r=await Api("history");
            things=r.AsArray().OfType<JsonObject>().Cast<JsonNode>().ToList();Update();
            var currentJob=(await Api("status"))["job"];
            job.Text=currentJob==null?"":$"{currentJob["title"]}　{StatusName(Str(currentJob["status"]))}　{RunCount(currentJob)}";
        }
        search.TextChanged+=(_,_)=>{pageNo=0;Update();};filter.SelectionChanged+=(_,_)=>{pageNo=0;Update();};
        _=Guard(Load);
        return Page("运行记录",Card(Stack(Row(search,filter,Btn("筛选",Update),job),
            Head(weights,"时间","名称","类型","执行","数量","状态"),list,
            Row(count,Btn("上一页",()=>{pageNo--;Update();}),Btn("下一页",()=>{pageNo++;Update();})))),
            Btn("刷新",()=>_=Guard(Load)),Btn("停止运行",()=>_=Guard(async()=>{var a=await Api("stop");Note(a["requested"]?.GetValue<bool>()==true?"已请求停止":"当前无运行任务");})));
    }
    async Task ResultDetail(string id){
        var r=await Api("result",new{id});
        async Task Restore(){
            if(!Discard()||!Confirm("从记录创建新修订？"))return;
            await Api("load_run",new{rev=Doc["rev"],id});await ReloadDoc();ResetWaveDraft();ResetMedia();Note("已载入新修订");
        }
        var actions=Row(Btn("数据",()=>Detail("记录详情",r)),Btn("导出",()=>_=Guard(()=>Export(id,id+".zip"))));
        if(Str(r["kind"]) is "groups" or "advanced" or "library")actions.Children.Add(Btn("提取副本",()=>_=Guard(Restore)));
        var details=Stack(Txt(Str(r["title"]),18,Ink,true),Mono(id,13,Muted),Txt($"{KindName(Str(r["kind"]))}　·　{RunCount(r)}　·　{StatusName(Str(r["status"]))}"),actions);
        if(!string.IsNullOrEmpty(Str(r["error"],"")))details.Children.Add(Txt(Str(r["error"]),14,"#A44020"));
        if(r["capture"]?.GetValue<bool>()==true){
            var frame=Input("0",85);var batch=Input("1",70);var image=new Image{MaxHeight=330};
            details.Children.Add(Stack(Row(Txt("批次"),batch,Txt("帧号"),frame,Btn("读取原帧",()=>_=Guard(async()=>{
                var x=await Api("evidence",new{run=id,batch=int.Parse(batch.Text),frame=int.Parse(frame.Text)});
                image.Source=MBitmap(x["data"]);
            }))),image));
        }
        var win=Dialog("运行记录",details,750);
        if(r["receipt"] is JsonObject receipt) details.Children.Add(Btn("设备回执",()=>Detail("设备回执",receipt)));
        win.ShowDialog();
    }
    UIElement ResultsPage(){
        var box=new StackPanel();var query=Input("",280);
        void Load(){
            box.Children.Clear();Directory.CreateDirectory(storage.Results);
            foreach(var f in Broker.Files(storage.Results).Where(x=>x.Name.Contains(query.Text.Trim(),StringComparison.OrdinalIgnoreCase)).Take(300)){
                var label=Txt(f.Name,14,Ink,true);label.TextTrimming=TextTrimming.CharacterEllipsis;label.TextWrapping=TextWrapping.NoWrap;
                var summary=Txt($"{f.LastWriteTime:yyyy-MM-dd HH:mm}　·　{f.Length/1024.0:N1} KB",12,Muted);
                var view=Stack(label,summary);
                if(new[]{".jpg",".jpeg",".png",".bmp",".webp",".gif"}.Contains(f.Extension.ToLowerInvariant())&&f.Length<15000000){
                    try{
                        var thumbnail=new BitmapImage();thumbnail.BeginInit();thumbnail.CacheOption=BitmapCacheOption.OnLoad;
                        thumbnail.UriSource=new Uri(f.FullName);thumbnail.DecodePixelWidth=120;thumbnail.EndInit();thumbnail.Freeze();
                        view=Stack(new Image{Source=thumbnail,Width=92,Height=68,HorizontalAlignment=HorizontalAlignment.Left},view);
                    }catch(Exception){/* OS may lack a decoder for this format. */}
                }
                var open=Btn("打开",()=>_=Guard(()=>{Process.Start(new ProcessStartInfo(f.FullName){UseShellExecute=true});return Task.CompletedTask;}));
                box.Children.Add(Card(Split(view,open),12));
            }
            if(box.Children.Count==0)box.Children.Add(Txt("没有匹配的成果",14,Muted));
        }
        query.TextChanged+=(_,_)=>Load();Load();
        return Page("成果展示",Stack(Card(Split(query,Btn("更改目录",()=>Navigate("settings")))),Txt(storage.Results,12,Muted),box),
            Btn("打开文件夹",()=>OpenFolder(storage.Results)),Btn("导出当前波形",()=>_=Guard(async()=>{await Api("publish",new{kind="groups"});Load();}),true));
    }
    async Task Snapshot(string id){
        var img=MImage(300);
        var text=Txt("",13,Muted);
        var part=Input("1",58);var ordinal=Input("1",65);
        async Task Read(){
            var x=await Api("snapshot",new{id,segment=int.Parse(part.Text)-1,scan=int.Parse(ordinal.Text)});
            img.Source=MBitmap(x["image"]);text.Text=$"第 {x["scan"]} / {x["total"]} 扫　·　表 {x["bank"]}";
        }
        await Read();Dialog("动作位面",Stack(Row(Txt("分包"),part,Txt("扫号"),ordinal,Btn("定位",()=>_=Guard(Read))),img,text),500).ShowDialog();
    }
    UIElement LibraryPage(){
        var list=new StackPanel();var filter=Input("",250);var kind=Choice(["工程修订","实验模板"],0,124);
        var info=Txt("",13,Muted);var page=0;
        var pathLabel=Txt(storage.Archive,13,Muted);
        async Task Load(){
            bool versions=kind.SelectedIndex==0;JsonArray values;
            pathLabel.Text=versions?storage.Archive:Path.Combine(storage.Results,"catalog.zip");
            if(versions)values=(await Api("versions")).AsArray();
            else values=(await Api("library",new{q=filter.Text.Trim(),limit=100,offset=page*20}))["rows"]!.AsArray();
            var all=values.OfType<JsonNode>().Where(x=>!versions||x.ToString().Contains(filter.Text.Trim(),StringComparison.OrdinalIgnoreCase)).ToList();
            if(versions)page=Math.Min(page,Math.Max(0,(all.Count-1)/20));
            info.Text=versions?$"{all.Count} 个修订　·　第 {page+1} 页":$"第 {page+1} 页";
            list.Children.Clear();
            foreach(var item in all.Skip(versions?20*page:0).Take(20)){
                var id=versions?item.ToString():Str(item["id"]);
                var title=versions?"r"+id.Split('-')[0].TrimStart('0')+"　·　"+id.Substring(Math.Min(id.Length,11)):Str(item["name"],id);
                var controls=Row();
                if(!versions){
                    controls.Children.Add(Btn("位面",()=>_=Guard(()=>Snapshot(id))));
                    controls.Children.Add(Btn("详情",()=>_=Guard(async()=>Detail(title,await Api("record",new{id})))));
                    controls.Children.Add(Btn("导出",()=>_=Guard(()=>Export("lib-"+id,id+".zip"))));
                }
                controls.Children.Add(Btn(versions?"恢复为新修订":"提取多轨",()=>_=Guard(async()=>{
                    if(!Discard()||!Confirm("将所选内容载入为新修订？"))return;
                    await Api(versions?"restore":"open_record",new{id,rev=Doc["rev"]});
                    await ReloadDoc();ResetWaveDraft();ResetMedia();Navigate(versions?"wave":"multi");
                })));
                list.Children.Add(Split(Mono(title),controls));
            }
            if(all.Count==0)list.Children.Add(Txt(versions?"暂无修订":"未找到实验模板",14,Muted));
        }
        kind.SelectionChanged+=(_,_)=>{page=0;_=Guard(Load);};_=Guard(Load);
        return Page("历史归档",Stack(pathLabel,Card(Stack(Row(kind,filter,Btn("查找",()=>{page=0;_=Guard(Load);})),list,
            Row(info,Btn("上一页",()=>{page=Math.Max(0,page-1);_=Guard(Load);}),Btn("下一页",()=>{if(list.Children.Count>=20)page++;_=Guard(Load);}))))),
            Btn("更改目录",()=>Navigate("settings")),Btn("打开文件夹",()=>OpenFolder(kind.SelectedIndex==0?storage.Archive:storage.Results)));
    }
}
