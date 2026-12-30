using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;
using Microsoft.Win32;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    int _mvPattern, _mvBlock=2, _mvIndex;
    bool _mvClean=true;
    string _mvFrames="54", _mvRate="27", _mvStart="0";
    string[] _mvAssets=Array.Empty<string>(), _mvLabels=Array.Empty<string>();
    JsonNode? _mvProfile, _mvCompiled, _mvCatalog;

    // Source geometry only. A slot map deliberately appears only after DW2 compilation.
    DrawingImage MovieSourceIllustration(int pattern)
    {
        var layer=new DrawingGroup();
        using(var c=layer.Open()){
            c.DrawRectangle(Brushes.White,null,new Rect(0,0,240,240));
            if(pattern==0)
            {
                string[] ink={"#121216","#DA2222","#F6CE12","#1A5ACE","#249E44"};
                for(int j=0;j<5;j++)
                    c.DrawRoundedRectangle(BrushOf(ink[j]),null,new Rect(j%2==0?14:140,15+j*45,86,30),9,9);
            }
            else
            {
                for(int j=0;j<3;j++){
                    c.DrawRectangle(BrushOf("#1A5ACE"),null,new Rect(16+j*72,16,64,64));
                }
                c.DrawRectangle(BrushOf("#1A5ACE"),null,new Rect(16,176,64,48));
            }
        }
        layer.Freeze();return new DrawingImage(layer);
    }

    public UIElement MoviePage()
    {
        var source = Choice(new[]{"五色滑块","相位对照","本地素材"},_mvPattern,121);
        var frames=Input(_mvFrames,68);
        var rate=Input(_mvRate,68);
        var start=Input(_mvStart,68);
        var block=Choice(new[]{"1 px","2 px","4 px","8 px"},_mvBlock,84);
        var cleanup=MCheck("末帧退白",_mvClean);
        var assetTitle=MSub("");assetTitle.TextWrapping=TextWrapping.Wrap;
        Image target=MImage(231);Image action=MImage(231);
        TextBlock targetLabel=MSub("素材图案"),actionWait=MSub("待编译");
        TextBlock targetWait=MSub("待导入");
        var idleInfo=MSub("尚未编译");
        var intro=MovieSourceIllustration(0);var phaseIntro=MovieSourceIllustration(1);
        UIElement FrameBox(Image view, TextBlock prompt)
        {
            var layer=new Grid();
            prompt.HorizontalAlignment=HorizontalAlignment.Center;
            layer.Children.Add(view);layer.Children.Add(prompt);
            return new Border{Child=layer,Background=BrushOf("#F2F5F6"),CornerRadius=new CornerRadius(5),
                BorderThickness=new Thickness(1),BorderBrush=BrushOf("#E1E7E9"),Padding=new Thickness(4)};
        }
        TextBlock position=MMono("—");
        TextBlock counter=Txt("",13,MediaMuted);
        ContentControl previewInfo=new ContentControl {HorizontalContentAlignment=HorizontalAlignment.Stretch};
        ContentControl tracks=new ContentControl {HorizontalContentAlignment=HorizontalAlignment.Stretch};
        ContentControl buttons=new ContentControl {HorizontalContentAlignment=HorizontalAlignment.Stretch};
        Slider slider=new Slider { Minimum=1,Maximum=2,IsEnabled=false,Value=1,Height=28,IsSnapToTickEnabled=true,TickFrequency=1,IsMoveToPointEnabled=true };
        AutomationProperties.SetName(slider,"逐扫预览");
        DispatcherTimer timer=new DispatcherTimer { Interval=TimeSpan.FromMilliseconds(45) };
        Button play=null!;
        play=Btn("播放",Toggle);
        bool loading=false,suspended=false;
        int generation=0;
        TextBlock errors=Txt("",13,"#9C5014");errors.TextWrapping=TextWrapping.Wrap;
        Dictionary<string,TextBox> formFields=new Dictionary<string,TextBox>();
        Dictionary<string,TextBox> exitFields=new Dictionary<string,TextBox>();
        Button compile=null!;

        void Pause(){timer.Stop();play.Content="播放";}
        void Toggle(){
            if(timer.IsEnabled){Pause();return;}
            if(_mvCompiled==null){Note("请先编译动画");return;}
            if(slider.Value>=slider.Maximum)slider.Value=slider.Minimum;
            timer.Interval=TimeSpan.FromMilliseconds(1000d/Math.Clamp(Mi(_mvCompiled["summary"]?["sampleFps"],27),1,120));
            timer.Start();play.Content="暂停";
        }
        void Show()
        {
            if(_mvCompiled is not JsonNode result)return;
            int i=(int)slider.Value-1;
            if(i<0||i>=result["previews"]!.AsArray().Count)return;
            _mvIndex=i;
            target.Source=MBitmap(result["previews"]![i]);action.Source=MBitmap(result["action_previews"]![i]);
            position.Text=$"{i+1:D3} / {slider.Maximum:000} 扫";
            var summary=result["summary"]!;
            int content=Mi(summary["contentFrames"]);
            counter.Text=i<content?"目标帧":i<content+Mi(summary["finishScans"])?"显影补齐":"末帧退白";
        }
        void Invalidate()
        {
            if(loading)return;
            generation++; Pause();_mvCompiled=null;_mvIndex=0;
            previewInfo.Content=idleInfo;buttons.Content=null;
            target.Source=_mvPattern==0?intro:_mvPattern==1?phaseIntro:null;
            targetLabel.Text="素材图案";
            targetWait.Visibility=_mvPattern==2?Visibility.Visible:Visibility.Collapsed;
            targetWait.Text=_mvAssets.Length>0?"已导入素材":"待导入";
            actionWait.Visibility=Visibility.Visible;action.Source=null;
            slider.IsEnabled=play.IsEnabled=false;
            errors.Text="";position.Text="待编译";counter.Text="";
            slider.Value=1;
        }
        void Ready()
        {
            if(_mvCompiled is not JsonNode result){Invalidate();return;}
            targetWait.Visibility=actionWait.Visibility=Visibility.Collapsed;targetLabel.Text="目标色";
            var summary=result["summary"]!;
            bool previewOnly=summary["previewOnly"]?.GetValue<bool>()!=false;
            bool streamable=!previewOnly && summary["streamable"]?.GetValue<bool>()==true;
            slider.Maximum=Mi(summary["scans"],1);
            slider.Value=Math.Clamp(_mvIndex+1,1,(int)slider.Maximum);
            slider.IsEnabled=play.IsEnabled=slider.Maximum>1;
            Show();
            string hash=Ms(summary["wireSha256"]);
            var info=MInfo(("素材",Ms(summary["contentFrames"])+" 帧"),("补齐 / 退场",Ms(summary["finishScans"])+" / "+Ms(summary["eraseScans"])+" 扫"),
                ("DW2 分包",Ms(summary["segments"])+" 包 · "+Mi(summary["bytes"]).ToString("N0")+" B"),("连续传输",previewOnly?"仅预演":streamable?"可用":"超出容量"));
            var list=new StackPanel();
            int i=0;
            foreach(var packet in summary["packets"]!.AsArray())
            {
                list.Children.Add(MRow(MLine((45,MMono((++i).ToString("D2"))),(-1,MMono(Ms(packet!["scans"])+" 扫")),(-1,MMono(Ms(packet["bytes"])+" B")),(-1,MMono(Ms(packet["fnv"]))))));
            }
            previewInfo.Content=Stack(info,MExpand("分包",MScroll(list,180)));
            errors.Text=MWarn(summary["warnings"]);
            var run=MButton("运行",()=>{Pause();return PlanRun("motion",new{motionHash=hash});},true);
            run.IsEnabled=streamable;
            buttons.Content=Row(MButton(previewOnly?"导出预演":"导出 DW2",()=>Export("movie","HueLeaf-DW2.zip")),run);
        }
        void ShowFiles()
        {
            assetTitle.Text=_mvPattern!=2?"":_mvLabels.Length switch{0=>"未选择素材",1=>_mvLabels[0],_=>$"{_mvLabels.Length} 帧　{_mvLabels[0]} … {_mvLabels[^1]}"};
            assetTitle.Visibility=_mvPattern==2?Visibility.Visible:Visibility.Collapsed;
            assetTitle.ToolTip=string.Join("\n",_mvLabels);
            start.IsEnabled=_mvPattern==2;
        }
        async Task ImportAssets()
        {
            var dialog=new OpenFileDialog { Multiselect=true, Filter="图片序列、动画或视频|*.png;*.apng;*.jpg;*.jpeg;*.webp;*.gif;*.bmp;*.mp4;*.mov;*.m4v;*.mkv;*.webm;*.avi" };
            if(dialog.ShowDialog(this)!=true)return;
            if(dialog.FileNames.Length>210)throw new InvalidOperationException("最多导入 210 帧");
            var files=dialog.FileNames.ToList();
            if(files.Count>1&&files.Any(v=>new[]{".mp4",".mov",".m4v",".mkv",".webm",".avi"}.Contains(Path.GetExtension(v).ToLowerInvariant())))
                throw new InvalidOperationException("视频请单独导入");
            var imported=new List<string>();
            foreach(var name in files)imported.Add(await Upload(name));
            _mvAssets=imported.ToArray();
            _mvLabels=files.Select(v=>Path.GetFileName(v)!).ToArray();
            source.SelectedIndex=2;_mvPattern=2;
            if(files.Count>1)frames.Text=files.Count.ToString();
            ShowFiles();Invalidate();
        }
        JsonNode CurrentProfile()
        {
            if(_mvProfile==null)throw new InvalidOperationException("轨迹尚未载入");
            var p=_mvProfile.DeepClone();
            foreach(string key in MediaImageCodes)
            {
                p["form"]![key]=formFields[key].Text.Trim();
                p["exit"]![key]=exitFields[key].Text.Trim();
            }
            return p;
        }
        async Task Compile()
        {
            Pause();Invalidate();
            var profile=CurrentProfile();
            if(_mvPattern==2&&_mvAssets.Length==0)throw new InvalidOperationException("请先导入素材");
            var args=new{files=_mvPattern==2?_mvAssets:Array.Empty<string>(),block=1<<_mvBlock,
                frames=MInt(frames,"素材帧数",1,210),fps=MInt(rate,"采样帧率",1,120),start=_mvPattern==2?MNum(start,"起始秒数",0,86400):0.0,
                cleanup=_mvClean,profile,pattern=_mvPattern==1?"phase":"lanes"};
            var revision=generation;
            position.Text="编译中";
            try
            {
                var result=await Api("motion_build",args);
                if(generation!=revision){Note("参数已改动，请重新编译");return;}
                _mvCompiled=result;_mvIndex=0;
                Ready();Note("动画编译完成");
            }
            finally {if(_mvCompiled==null)position.Text="待编译";}
        }
        async Task SaveProfile(){var verified=await Api("resolve_profile",new{profile=CurrentProfile()});MWriteJson("HueLeaf-motion.json",verified);}
        async Task LoadProfile()
        {
            var dialog=new OpenFileDialog { Filter="轨迹文件|*.json" };
            if(dialog.ShowDialog(this)!=true)return;
            var verified=await Api("resolve_profile",new{profile=MReadJson(dialog.FileName,65536)});
            _mvProfile=verified;Invalidate();SetTracks();
        }
        void SetTracks()
        {
            if(_mvCatalog==null||_mvProfile==null)return;
            var choices=_mvCatalog["profiles"]!.AsArray();
            var currentMode=MSub("");

            void LabelProfile()
            {
                bool any = formFields.Values.Concat(exitFields.Values).Any(f=>f.Text.Trim('3',' ').Length>0);
                currentMode.Text=any?"用户轨道 · 未经光学验证":"全保持 · 仅预演";
            }
            var fields=new StackPanel();
            formFields.Clear();exitFields.Clear();
            fields.Children.Add(MRow(MLine((68,MSub("色轨")),(-1,MSub("显影槽")),(-1,MSub("退场槽"))),true));
            for(int i=0;i<MediaImageCodes.Length;i++)
            {
                var key=MediaImageCodes[i];
                var form=Input(Ms(_mvProfile["form"]![key]),170);
                var exit=Input(Ms(_mvProfile["exit"]![key]),170);
                foreach(var field in new[]{form,exit})
                {
                    field.Width=double.NaN;
                    field.HorizontalAlignment=HorizontalAlignment.Stretch;
                    field.MaxLength=24;
                    field.FontFamily=new System.Windows.Media.FontFamily("Consolas");
                }
                AutomationProperties.SetName(form,MediaColors[i]+"色显影");
                AutomationProperties.SetName(exit,MediaColors[i]+"色退场");
                form.TextChanged+=(_,_)=>{_mvProfile!["form"]![key]=form.Text.Trim();LabelProfile();Invalidate();};
                exit.TextChanged+=(_,_)=>{_mvProfile!["exit"]![key]=exit.Text.Trim();LabelProfile();Invalidate();};
                formFields[key]=form;exitFields[key]=exit;
                fields.Children.Add(MRow(MLine((68,Row(MChip(MediaInks[i]),Txt(MediaColors[i],13))),(-1,form),(-1,exit))));
            }
            LabelProfile();
            var schedule=MCodeBox(_mvProfile["schedule"]?.ToJsonString(MediaPrint)??"{\"tile\": 1, \"rules\": []}",122);
            var custom=Stack(schedule,Row(MButton("应用调度",async()=>{
                var p=CurrentProfile();p["schedule"]=JsonNode.Parse(schedule.Text)??throw new InvalidOperationException("调度为空");
                _mvProfile=await Api("resolve_profile",new{profile=p});Invalidate();SetTracks();}),
                MClick("清除调度",()=>{_mvProfile.AsObject().Remove("schedule");Invalidate();SetTracks();})));
            tracks.Content=Stack(Row(MHeading("动画轨迹"),currentMode),
                fields,Row(MButton("导入轨迹",LoadProfile),MButton("导出轨迹",SaveProfile),
                MClick("还原全保持",()=>{_mvProfile=choices[0]!.DeepClone();Invalidate();SetTracks();})),
                MExpand("轨道调度 · JSON",custom,_mvProfile["schedule"]!=null));
            compile.IsEnabled=true;
        }

        compile=MButton("编译动画",Compile,true);compile.IsEnabled=false;
        source.SelectionChanged+=(_,_)=>{_mvPattern=source.SelectedIndex;ShowFiles();Invalidate();};
        frames.TextChanged+=(_,_)=>{_mvFrames=frames.Text;Invalidate();};
        rate.TextChanged+=(_,_)=>{_mvRate=rate.Text;Invalidate();};
        start.TextChanged+=(_,_)=>{_mvStart=start.Text;Invalidate();};
        block.SelectionChanged+=(_,_)=>{_mvBlock=block.SelectedIndex;Invalidate();};
        cleanup.Click+=(_,_)=>{_mvClean=cleanup.IsChecked==true;Invalidate();};
        timer.Tick+=(_,_)=>{if(slider.Value>=slider.Maximum||!slider.IsLoaded){Pause();return;}slider.Value++;};
        slider.ValueChanged+=(_,_)=>Show();
        slider.Unloaded+=(_,_)=>{Pause();suspended=true;generation++;};
        _=Guard(async()=>{
            _mvCatalog??=await Api("profiles");
            _mvProfile??=_mvCatalog["profiles"]![0]!.DeepClone();
            if(suspended)return;
            loading=true;try{SetTracks();}finally{loading=false;}
            Ready();
        });
        ShowFiles();
        var video=Card(Stack(Row(MHeading("逐扫预览"),counter),
            MLine((-1,Stack(targetLabel,FrameBox(target,targetWait))),(-1,Stack(MSub("动作槽"),FrameBox(action,actionWait)))),
            slider,Row(play,MClick("上一扫",()=>{Pause();slider.Value=Math.Max(1,slider.Value-1);}),
            MClick("下一扫",()=>{Pause();slider.Value=Math.Min(slider.Maximum,slider.Value+1);}),position),
            buttons,errors));
        var properties=Card(Stack(MHeading("输入"),Row(source,MButton("导入素材",ImportAssets)),assetTitle,
            Row(MField("帧数",frames),MField("帧率",rate),MField("起点 / s",start)),Row(MField("像素分块",block),cleanup)));
        return Page("动画编排",Two(Stack(video,Card(tracks)),Stack(properties,Card(Stack(MHeading("编译结果"),previewInfo))),300),compile);
    }
}
