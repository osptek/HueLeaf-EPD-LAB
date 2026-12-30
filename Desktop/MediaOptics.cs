using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Globalization;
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
    string _moFile="";
    BitmapSource? _moImage;
    bool _moImported;
    readonly record struct OpticLens(string Serial,double Zoom,int Fps);
    static OpticLens CameraLens(JsonNode node)=>new(Ms(node["serial"],""),
        double.TryParse(Ms(node["zoom"]), NumberStyles.Float,CultureInfo.InvariantCulture,out var zoom)?zoom:0,
        Mi(node["fps"]));
    OpticLens? _moFrameLens;
    (JsonNode Basis,string Serial,string Zoom,int Fps)? _moLensDraft;
    long _moPage;
    readonly List<Point> _moLocalPoints = new();
    string _moLocalWhite="";
    readonly List<(string title, JsonNode values)> _moHistory = new();
    JsonNode? _moSix;
    string? _moRegions;
    int _moSelected;

    // Match the engine's EXIF-aware optical measurement orientation.
    static BitmapSource MOriented(BitmapSource image)
    {
        try
        {
            if (image.Metadata is not BitmapMetadata meta || meta.GetQuery("/app1/ifd/{ushort=274}") is not ushort orientation)
                return image;
            var matrix=orientation switch
            {
                2=>new Matrix(-1,0,0,1,0,0),3=>new Matrix(-1,0,0,-1,0,0),4=>new Matrix(1,0,0,-1,0,0),
                5=>new Matrix(0,1,1,0,0,0),6=>new Matrix(0,1,-1,0,0,0),7=>new Matrix(0,-1,-1,0,0,0),
                8=>new Matrix(0,-1,1,0,0,0),_=>Matrix.Identity
            };
            if(matrix.IsIdentity)return image;
            var oriented = new TransformedBitmap(image,new MatrixTransform(matrix));
            oriented.Freeze();return oriented;
        }
        catch (Exception e) when(e is NotSupportedException or InvalidOperationException) {return image;}
    }

    public UIElement OptPage()
    {
        long page=++_moPage, generation=gen;
        int revision=0;
        bool suspended=false;
        bool Current(int ticket)=>!suspended&&page==_moPage&&generation==gen&&ticket==revision;
        JsonNode config=Doc["camera"]!.DeepClone();
        // An unsaved change survives navigation, but not a replaced document or workspace.
        if(!ReferenceEquals(_moLensDraft?.Basis,Doc["camera"]))_moLensDraft=null;
        bool changed=_moLensDraft.HasValue;
        if(!_moImported&&(changed||_moFrameLens!=CameraLens(config))){
            _moFrameLens=null;_moImage=null;_moFile="";_moSix=null;
        }
        string savedSerial=_moLensDraft?.Serial??Ms(config["serial"],"");
        var phones=Choice(new[]{savedSerial.Length>0?savedSerial:"自动选择"},0,180);
        var serials=new List<string>{savedSerial};
        var zoom=Input(_moLensDraft?.Zoom??Ms(config["zoom"],"1"),61);
        var fps=Choice(new[]{"30 fps","60 fps"},(_moLensDraft?.Fps??Mi(config["fps"]))==60?1:0,98);
        var latency=Input(Ms(config["latency"],"0"),72);
        var formed=Input(Ms(config["formed"],"0"),65);
        var exit=Input(Ms(config["exit"],"0"),65);
        var paced=MCheck("64 字节分片",config["paced"]?.GetValue<bool>()==true);
        string white=_moImported?_moLocalWhite:changed?"":Ms(config["white"],"");
        TextBlock witness=MSub(white.Length==0?"邻白参照":"已绑定白底");
        var cameraStatus=MSub(changed?"机位已更改，请重新取景":_moImported?"本地照片":"未打开");
        cameraStatus.TextWrapping=TextWrapping.Wrap;
        string[] instructions=new[]{"左上","右上","右下","左下"};
        List<Point> corners=new List<Point>();
        TextBox[][] cornerFields=Enumerable.Range(0,4).Select(_=>new[]{Input("",78),Input("",78)}).ToArray();
        Image image=new Image { Stretch=Stretch.Fill,Source=_moImage };
        Canvas surface=new Canvas { Width=640,Height=360,Background=BrushOf("#152329"),ClipToBounds=true };
        var scale=new Viewbox { Height=322, Stretch=Stretch.Uniform, Child=surface };
        TextBlock help=Txt("",13,MediaMuted);
        TextBlock dim=MMono("",MediaMuted);
        ContentControl list=new ContentControl{HorizontalContentAlignment=HorizontalAlignment.Stretch};
        bool editing=false, disabledMark=false;
        var sixNames = new[]{"黑","白","黄","红","蓝","绿"};
        var sixCodes = new[]{0,1,2,3,5,6};
        // Centre each sample on the corresponding tile of the native test card.
        string ChartZones(bool reverse) => System.Text.Json.JsonSerializer.Serialize(
            sixNames.Select((name,i)=>new{name=reverse?sixNames[5-i]:name,x=19+i%3*74,y=28+i/3*112,w=50,h=70}),MediaPrint);
        var fields=MCodeBox(_moRegions??ChartZones(false),165);
        CheckBox applyPalette=MCheck("匹配六色",_moSix!=null);
        applyPalette.IsEnabled=_moSix!=null;
        fields.TextChanged+=(_,_)=>{
            _moRegions=fields.Text; _moSix=null;
            applyPalette.IsEnabled=false;applyPalette.IsChecked=false;
        };
        double photoW=0,photoH=0;
        bool updatingPhones=false;
        var refGroups=Choice(new[]{"当前波形分区","全屏中心","自选矩形"},0,145);
        var boxFields=new[]{Input("103",60), Input("103",60), Input("30",60), Input("30",60)};
        var singleRegion=Row(MField("X",boxFields[0]),MField("Y",boxFields[1]),MField("宽",boxFields[2]),MField("高",boxFields[3]));
        singleRegion.Visibility=Visibility.Collapsed;
        refGroups.SelectionChanged+=(_,_)=>singleRegion.Visibility=refGroups.SelectedIndex==2?Visibility.Visible:Visibility.Collapsed;
        int RegionValue(int i) => MInt(boxFields[i],new[]{"X","Y","宽","高"}[i],i<2?0:1,i<2?239:240);
        void ReadPoints()
        {
            if(_moImported){corners.Clear();corners.AddRange(_moLocalPoints);return;}
            if(changed||_moImage==null||_moFrameLens!=CameraLens(config))return;
            if(config["desktopCalibrated"]?.GetValue<bool>()!=true||config["corners"] is not JsonArray pts||pts.Count!=4)return;
            corners.Clear();
            foreach(var pt in pts)corners.Add(new Point(double.Parse(Ms(pt![0]),CultureInfo.InvariantCulture),double.Parse(Ms(pt![1]),CultureInfo.InvariantCulture)));
        }
        void Draw()
        {
            surface.Children.Clear();
            surface.Cursor=editing?Cursors.Cross:Cursors.Arrow;
            if(_moImage==null)
            {
                var waiting=Txt("导入照片或打开后摄",18,"#CEE3E4");
                Canvas.SetLeft(waiting,226);Canvas.SetTop(waiting,163);surface.Children.Add(waiting);
            }
            else
            {
                image.Source=_moImage;
                photoW=_moImage.PixelWidth;photoH=_moImage.PixelHeight;
                surface.Width=755;surface.Height=surface.Width*photoH/photoW;
                image.Width=surface.Width;image.Height=surface.Height;surface.Children.Add(image);
                dim.Text=$"{photoW} × {photoH}";
                var overlay=new Polyline { Stroke=BrushOf("#5DF1C8"),StrokeThickness=2.0 };
                for(int n=0;n<corners.Count;n++)
                {
                    var p=corners[n];double x=p.X*surface.Width/photoW,y=p.Y*surface.Height/photoH;
                    overlay.Points.Add(new Point(x,y));
                    var mark=new Border{Width=22,Height=22,Background=BrushOf("#006A5A"),BorderBrush=Brushes.White,BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(11),Child=Txt((n+1).ToString(),12,"#FFFFFF",true)};
                    ((TextBlock)mark.Child).HorizontalAlignment=HorizontalAlignment.Center;((TextBlock)mark.Child).VerticalAlignment=VerticalAlignment.Center;
                    Canvas.SetLeft(mark,x-11);Canvas.SetTop(mark,y-11);surface.Children.Add(mark);
                }
                if(corners.Count==4)overlay.Points.Add(overlay.Points[0]);
                if(corners.Count>1)surface.Children.Insert(1,overlay);
            }
            if(editing&&corners.Count<4)help.Text="下一点 · "+instructions[corners.Count];
            else help.Text=corners.Count==4?"四角已选":"未标定";
            disabledMark=true;
            for(int n=0;n<4;n++)for(int k=0;k<2;k++)cornerFields[n][k].Text=n<corners.Count?
                (k==0?corners[n].X:corners[n].Y).ToString("0.##",CultureInfo.InvariantCulture):"";
            disabledMark=false;
            if(_moImported){_moLocalPoints.Clear();_moLocalPoints.AddRange(corners);}
        }
        void RequirePhoto()
        {
            if(_moFile.Length==0||_moImage==null||(!_moImported&&(changed||_moFrameLens!=CameraLens(config))))
                throw new InvalidOperationException("请先重新取景或导入照片");
        }
        void Manual()
        {
            RequirePhoto();
            var pts=cornerFields.Select((f,i)=>new Point(MNum(f[0],instructions[i]+" X",0,60000),MNum(f[1],instructions[i]+" Y",0,60000))).ToArray();
            corners.Clear();corners.AddRange(pts);editing=false; Draw();
        }
        foreach(var f in cornerFields)foreach(var box in f)box.TextChanged+=(_,_)=>{if(!disabledMark){editing=false;help.Text="待应用坐标";}};
        void Mark()
        {
            RequirePhoto();
            corners.Clear();editing=true;Draw();
        }
        void ClearGeometry()
        {
            corners.Clear();editing=false;white="";witness.Text="邻白参照";_moSix=null;applyPalette.IsChecked=false;
            applyPalette.IsEnabled=false;Draw();
        }
        void ValidGeometry()
        {
            RequirePhoto();
            if(help.Text=="待应用坐标")Manual();
            if(corners.Count!=4)throw new InvalidOperationException("请按屏幕方向标记四角");
            for(int i=0;i<4;i++)
            {
                var a=corners[i];var v=corners[(i+1)%4]-a;var u=corners[(i+2)%4]-corners[(i+1)%4];
                if(photoW>0&&(a.X>photoW||a.Y>photoH))throw new InvalidOperationException("角点不在画面内");
                if(v.Length<12||Vector.CrossProduct(v,u)<40)throw new InvalidOperationException("请按屏幕方向依次标记左上、右上、右下、左下");
            }
        }
        async Task SaveCamera(bool must=false)
        {
            int ticket=revision;
            var next=config.DeepClone();
            if(phones.SelectedIndex<0||phones.SelectedIndex>=serials.Count)throw new InvalidOperationException("请选择手机");
            next["serial"]=serials[phones.SelectedIndex];next["zoom"]=MNum(zoom,"倍率",1,10);next["fps"]=fps.SelectedIndex==1?60:30;
            next["latency"]=MInt(latency,"时差",-1500,1500);next["formed"]=MInt(formed,"显影扫",0,210);
            next["exit"]=MInt(exit,"退场扫",0,210);next["paced"]=paced.IsChecked==true;
            if(changed||CameraLens(next)!=CameraLens(config))
            {
                next["desktopCalibrated"]=false;next["corners"]=new JsonArray();next["white"]="";
            }
            else if(!_moImported)
            {
                next["white"]=white;
                if(_moImage!=null){
                    RequirePhoto();
                    if(must||corners.Count==4||help.Text=="待应用坐标")ValidGeometry();
                    next["desktopCalibrated"]=corners.Count==4;
                    next["corners"]=corners.Count==4?Coordinates():new JsonArray();
                }
            }
            if(!JsonNode.DeepEquals(next,Doc["camera"]))await SaveDoc("camera",next);
            config=Doc["camera"]!.DeepClone();
            if(Current(ticket)){changed=false;_moLensDraft=null;}
            else if(!suspended&&page==_moPage&&changed)RememberLens();
        }
        JsonArray Coordinates()=>new(corners.Select(p=>(JsonNode)new JsonArray(p.X,p.Y)).ToArray());
        async Task WhitePhoto(bool attach)
        {
            int ticket=revision;
            if(attach){
                if(_moFile.Length==0)throw new InvalidOperationException("请先取景");
                ValidGeometry();
            }
            white=attach?_moFile:"";
            if(_moImported)_moLocalWhite=white;
            else await SaveCamera(attach);
            if(Current(ticket))witness.Text=attach?"已绑定白底":"邻白参照";
        }
        async Task Devices()
        {
            var all=(await Api("devices"))["camera"]!;
            if(all["error"]!=null)throw new InvalidOperationException(Ms(all["error"]));
            string keep=phones.SelectedIndex>=0?serials[phones.SelectedIndex]:"";
            var active=all["devices"]!.AsArray().Where(x=>Ms(x!["state"])=="device").ToArray();
            var labels=new List<string>{"自动选择"};
            serials.Clear();serials.Add("");
            foreach(var device in active)
            {
                serials.Add(Ms(device!["serial"]));labels.Add(Ms(device["model"],"手机")+" · "+Ms(device["serial"]));
            }
            if(!serials.Contains(keep)){serials.Add(keep);labels.Add(keep+" · 离线");}
            updatingPhones=true;
            try{phones.ItemsSource=null;phones.Items.Clear();phones.ItemsSource=labels;phones.SelectedIndex=serials.IndexOf(keep);}
            finally{updatingPhones=false;}
            cameraStatus.Text=active.Length==0?"无已授权的 USB 手机":$"{active.Length} 台 USB 手机";
        }
        async Task LoadPhoto(string asset,int ticket,OpticLens? captured=null)
        {
            bool imported=captured==null;
            var dto=await Api("asset",new{name=asset});
            if(!Current(ticket))return;
            if(!imported&&(changed||captured!=CameraLens(Doc["camera"]!)))
                throw new InvalidOperationException("机位已变化，请重新取景");
            using var stream=new MemoryStream(Convert.FromBase64String(Ms(dto["data"])));
            var decoder=BitmapDecoder.Create(stream,BitmapCreateOptions.PreservePixelFormat,BitmapCacheOption.OnLoad);
            var pic=MOriented(decoder.Frames[0]);
            bool reset=_moImported!=imported||_moImage==null;
            bool resized=!reset&&(_moImage!.PixelWidth!=pic.PixelWidth||_moImage.PixelHeight!=pic.PixelHeight);
            _moFrameLens=captured;_moImage=pic;_moFile=asset;
            if(reset)
            {
                _moImported=imported;
                _moSix=null;applyPalette.IsChecked=false;applyPalette.IsEnabled=false;editing=false;
                corners.Clear();ReadPoints();
                white=imported?_moLocalWhite:Ms(config["white"],"");
                witness.Text=white.Length==0?"邻白参照":"已绑定白底";
            }
            else if(resized){
                ClearGeometry();if(imported)_moLocalWhite="";
            }
            if(imported)cameraStatus.Text="本地照片";
            Draw();
        }
        async Task Capture(string request)
        {
            int ticket=++revision;
            if(request!="close"&&request!="status")await SaveCamera();
            if(!Current(ticket))return;
            var expected=CameraLens(config);
            var result=await Api("camera",new{action=request});
            if(!Current(ticket))return;
            var actual=CameraLens(result);
            if(request!="close"&&request!="status"){
                if(result["opened"]?.GetValue<bool>()!=true||actual.Serial.Length==0||
                   actual.Zoom!=expected.Zoom||actual.Fps!=expected.Fps||
                   (expected.Serial.Length>0&&expected.Serial!=actual.Serial)){
                    LensChanged();
                    throw new InvalidOperationException("后摄参数不符，请重新取景");
                }
                if(expected.Serial.Length==0){
                    // Bind auto-selection to the actual USB phone before accepting any points.
                    updatingPhones=true;
                    try{
                        if(!serials.Contains(actual.Serial)){
                            serials.Add(actual.Serial);
                            phones.ItemsSource=phones.Items.Cast<string>().Append(actual.Serial).ToArray();
                        }
                        phones.SelectedIndex=serials.IndexOf(actual.Serial);
                    }finally{updatingPhones=false;}
                    LensChanged();ticket=revision;
                    await SaveCamera();
                    if(!Current(ticket))return;
                }
            }
            cameraStatus.Text=result["opened"]?.GetValue<bool>()==true?
                $"后摄　{Ms(result["zoom"])}×　{Ms(result["fps"])} fps":"后摄未打开";
            if(result["file"]!=null)await LoadPhoto(Ms(result["file"]),ticket,actual);
        }
        async Task Import()
        {
            var dialog=new OpenFileDialog{Filter="实拍照片|*.jpg;*.jpeg;*.png;*.bmp;*.webp"};
            if(dialog.ShowDialog(this)!=true)return;
            int ticket=++revision;
            var file=await Upload(dialog.FileName);
            if(Current(ticket))await LoadPhoto(file,ticket);
        }
        void SavePhoto()
        {
            if(_moImage==null)throw new InvalidOperationException("没有可导出的画面");
            var dialog=new SaveFileDialog{InitialDirectory=storage.Results,Filter="PNG 图片|*.png",FileName="HueLeaf-"+DateTime.Now.ToString("HHmmss")+".png"};
            if(dialog.ShowDialog(this)!=true)return;
            using var file=dialog.OpenFile();
            var png=new PngBitmapEncoder();
            png.Frames.Add(BitmapFrame.Create(_moImage));png.Save(file);
            Note("照片已导出");
        }
        void Display()
        {
            if(_moHistory.Count==0){list.Content=MSub("暂无测量记录");return;}
            var history=Choice(_moHistory.Select(x=>x.title).ToArray(),_moSelected,190);
            history.SelectionChanged+=(_,_)=>{if(history.SelectedIndex<0)return;_moSelected=history.SelectedIndex;Display();};
            var result=_moHistory[_moSelected].values;
            var rows=new StackPanel();bool isPalette=result["patches"]!=null;
            string[] labels=isPalette?new[]{"色块","RGB","L*","a*","b*"}:new[]{"区域","RGB","ΔL*","Δa*","Δb*","ΔE76","近似色"};
            rows.Children.Add(MRow(MLine(labels.Select((label,i)=>(i==1?113d:-1d,(UIElement)MSub(label))).ToArray()),true));
            foreach(var data in (result["rows"]??result["patches"])!.AsArray())
            {
                var row=data!;
                var parts=new List<(double,UIElement)>{(-1,Txt(Ms(row["name"]),12)),(113,MMono(MTriplet(row["rgb"]),null,12))};
                if(isPalette)foreach(var n in row["lab"]!.AsArray())parts.Add((-1,MMono(Mf(n))));
                else foreach(var k in new[]{"dL","da","db","dE","nearest"})parts.Add((-1,MMono(k=="nearest"?Ms(row[k]):Mf(row[k]))));
                rows.Children.Add(MRow(MLine(parts.ToArray())));
                string issue=MWarn(row["warnings"]);
                if(issue.Length>0)rows.Children.Add(Txt(issue,12,"#974E12"));
            }
            var warnings=Txt(MWarn(result["warnings"]),12,"#974E12");warnings.TextWrapping=TextWrapping.Wrap;
            list.Content=Stack(Row(history,MClick("导出 JSON",()=>MWriteJson("HueLeaf-measurement.json",result))),MScroll(rows,254),warnings);
        }
        void Append(string label,JsonNode result)
        {
            _moHistory.Insert(0,(DateTime.Now.ToString("HH:mm:ss")+"　"+label,result.DeepClone()));
            if(_moHistory.Count>80)_moHistory.RemoveAt(_moHistory.Count-1);
            _moSelected=0;Display();
        }
        async Task Measure(bool sixColors)
        {
            int ticket=revision;
            if(_moFile.Length==0)throw new InvalidOperationException("请先取景");
            ValidGeometry();
            if(!_moImported)await SaveCamera(true);
            if(!Current(ticket))return;
            var measuredCorners=Coordinates();
            string measuredFile=_moFile;
            JsonNode result;
            if(sixColors)
            {
                var zones=JsonNode.Parse(fields.Text)??throw new InvalidOperationException("请设置六个区域");
                result=await Api("palette",new{file=measuredFile,regions=zones,corners=measuredCorners});
                if(!Current(ticket)||_moFile!=measuredFile)return;
                _moSix=result.DeepClone();applyPalette.IsEnabled=true;applyPalette.IsChecked=true;
            }
            else
            {
                var args=new JsonObject {["file"]=measuredFile,["corners"]=measuredCorners.DeepClone(),["white"]=white};
                if(applyPalette.IsChecked==true&&_moSix!=null)args["palette"]=_moSix.DeepClone();
                if(refGroups.SelectedIndex!=0)
                {
                    var coords=refGroups.SelectedIndex==1?new[]{103,103,30,30}:Enumerable.Range(0,4).Select(RegionValue).ToArray();
                    args["regions"]=new JsonArray((JsonNode)new JsonArray(coords[0],coords[1],coords[2],coords[3]));
                }
                result=await Api("measure",args);
                if(!Current(ticket)||_moFile!=measuredFile)return;
            }
            result["image"]=measuredFile;result["corners"]=measuredCorners;
            Append(sixColors?"六色标定":"取样",result);
        }
        async Task ReadHistory()
        {
            var sessions=(await Api("history")).AsArray().Where(t=>t!["capture"]?.GetValue<bool>()==true).Take(40).ToArray();
            if(sessions.Length==0){Note("暂无同步采集记录");return;}
            int total=0;
            foreach(var s in sessions)
            {
                var run=await Api("result",new{id=Ms(s!["id"])});
                int j=0;
                foreach(var batch in run["batches"]!.AsArray())
                {
                    j++;
                    if(batch!["trace"]?["summary"] is not JsonArray sum)continue;
                    string key=Ms(run["id"])+"-"+j;
                    if(_moHistory.Any(x=>Ms(x.values["source"])==key))continue;
                    var result=new JsonObject {["rows"]=sum.DeepClone(),["source"]=key,["warnings"]=batch["trace"]!["warnings"]?.DeepClone()};
                    Append(Ms(run["title"])+" · "+j,result);total++;
                }
            }
            Note($"新增 {total} 份测量记录");
        }

        void RememberLens(){
            string id=phones.SelectedIndex>=0?serials[phones.SelectedIndex]:"";
            _moLensDraft=(Doc["camera"]!,id,zoom.Text,fps.SelectedIndex==1?60:30);
        }
        void LensChanged(){
            if(suspended||page!=_moPage)return;
            revision++;changed=true;RememberLens();
            cameraStatus.Text="机位已更改，请重新取景";
            if(_moImported)return;
            _moFrameLens=null;
            _moFile=""; _moImage=null;image.Source=null;photoW=photoH=0;dim.Text="";
            surface.Width=640;surface.Height=360;ClearGeometry();
        }
        phones.SelectionChanged+=(_,_)=>{if(!updatingPhones)LensChanged();};
        zoom.TextChanged+=(_,_)=>LensChanged();
        fps.SelectionChanged+=(_,_)=>LensChanged();
        phones.Unloaded+=(_,_)=>suspended=true;
        surface.MouseLeftButtonDown+=(_,e)=>{
            if(!editing||_moImage==null||corners.Count>=4)return;
            var pt=e.GetPosition(surface);
            corners.Add(new Point(Math.Round(pt.X*photoW/surface.Width,2),Math.Round(pt.Y*photoH/surface.Height,2)));
            if(corners.Count==4)editing=false;
            Draw();
        };
        ReadPoints();Draw();Display();
        var manual=new StackPanel();
        for(int i=0;i<4;i++)manual.Children.Add(MLine((60,MSub(instructions[i])),(-1,cornerFields[i][0]),(-1,cornerFields[i][1])));
        manual.Children.Add(MClick("应用坐标",Manual));
        var lens=Card(Stack(Row(MHeading("USB 后摄"),cameraStatus),
            Row(phones,MButton("刷新",Devices)),Row(MField("倍率",zoom),MField("帧率",fps)),
            Row(MButton("打开",()=>Capture("open")),MButton("预览",()=>Capture("preview")),MButton("关闭",()=>Capture("close"))),
            Row(MField("时差 / ms",latency),MField("显影扫",formed),MField("退场扫",exit)),paced,
            MButton("保存设置",async()=>{await SaveCamera();Note("采集设置已保存");})));
        var preview=Card(Stack(Row(MHeading("取景"),dim),scale,Row(help,MClick("标记四角",Mark),
            MClick("撤回一点",()=>{if(corners.Count>0)corners.RemoveAt(corners.Count-1);editing=true;Draw();}),MClick("导出照片",SavePhoto)),
            Row(MButton("设为白底",()=>WhitePhoto(true)),MButton("解除白底",()=>WhitePhoto(false)),witness),
            Row(refGroups,applyPalette,MButton("测量",()=>Measure(false),true)),singleRegion));
        var nativeMode=Choice(new[]{"原生 · 全刷","原生 · 快刷"},0,121);
        async Task SaveNativeTable()
        {
            if(_moSix?["patches"] is not JsonArray patches)
                throw new InvalidOperationException("先为当前色卡生成六色参照");
            var rows=sixNames.Select((name,i)=>{
                var patch=patches.FirstOrDefault(p=>Ms(p?["name"])==name);
                if(patch?["rgb"] is not JsonArray values || values.Count!=3)throw new InvalidOperationException("六个区域需分别命名为黑、白、黄、红、蓝、绿");
                return new {code=sixCodes[i],rgb=values};
            }).ToArray();
            var key=nativeMode.SelectedIndex==0?"e6n4":"e6f4";
            var table=string.Join("\n",rows.Select((r,i)=>sixNames[i]+"　"+MTriplet(r.rgb)));
            if(!Confirm($"请核对参考色和刷新方式。\n{table}\n\n新建 palettes/{key}.json？"))return;
            await Api("palette_set",new{mode=key,rows});
            _mTable=null;_mBuilt=null;Note("已保存用户色表 "+key);
        }
        var anchor=Card(Stack(MExpand("四角坐标 · X / Y",manual),MExpand("六色参照",Stack(
            Row(MClick("首拍布局",()=>fields.Text=ChartZones(false)),MClick("换位布局",()=>fields.Text=ChartZones(true))),
            fields,MButton("生成参照",()=>Measure(true)),
            Row(nativeMode,MButton("保存色表",SaveNativeTable))))));
        return Page("光学采集",Two(Stack(preview,Card(Stack(Row(MHeading("测量记录"),MButton("载入历史",ReadHistory)),list))),Stack(lens,anchor),296),
            MButton("导入照片",Import),MButton("采集单帧",()=>Capture("capture"),true));
    }
}
