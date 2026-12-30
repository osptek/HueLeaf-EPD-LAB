using System;
using System.Linq;
using System.IO;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using Microsoft.Win32;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    static readonly string[] MediaPaletteModes = { "e6n4","e6f4","e6q6","e6f6" };
    static readonly string[] MediaPaletteLabels = { "原生六色 · 全刷","原生六色 · 快刷","48 色 · 全刷","48 色 · 快刷" };
    int _mMode = 0, _mPick = 0, _mFit, _mRepeat;
    bool _mDither;
    string _mPaletteFile = "", _mPaletteFileName = "", _mBright = "0", _mContrast = "1";
    JsonNode? _mBuilt, _mTable;
    Action? _mRefreshPaletteNotice;

    public UIElement PalettePage()
    {
        var mode = Choice(MediaPaletteLabels, _mMode, 177);
        ContentControl colorHost = new ContentControl { HorizontalContentAlignment=HorizontalAlignment.Stretch };
        ContentControl detail = new ContentControl { HorizontalContentAlignment=HorizontalAlignment.Stretch };
        var sampleView = MImage(240);
        TextBox selected = Input(_mPick.ToString(), 60);
        TextBox rgb = Input("",119);
        TextBlock note = MSub("");
        note.TextWrapping = TextWrapping.Wrap;
        void RefreshNotice()
        {
            string warning= _mBuilt==null ? "" : MWarn(_mBuilt["warnings"]);
            if(OtpOnly(Status["device"])&&_mMode!=0)
                warning=warning.Length>0 ? OtpImageLimit+"\n"+warning : OtpImageLimit;
            note.Text=warning;
        }
        _mRefreshPaletteNotice=RefreshNotice;
        TextBlock status = Txt("",13,MediaMuted);
        var tip = MSub("");
        var picture = new Border { Child = sampleView, Background=BrushOf("#F1F4F4"), Padding = new Thickness(8), CornerRadius = new CornerRadius(5) };
        var fileLabel = MSub(_mPaletteFileName.Length==0 ? "PNG · JPEG · BIN" : _mPaletteFileName);
        fileLabel.TextWrapping = TextWrapping.Wrap;
        var fit = Choice(new[]{"完整","填满","拉伸"}, _mFit, 88);
        var dither = MCheck("抖动",_mDither);
        var brightness = Input(_mBright, 67);
        var contrast = Input(_mContrast, 67);
        var repeat = Choice(new[]{"首拍","换位"},_mRepeat,90);
        var tiles = new System.Collections.Generic.Dictionary<int, Border>();
        Border mapBox = new Border { BorderBrush=BrushOf("#DFE5E6"), BorderThickness=new Thickness(1), Padding=new Thickness(7), CornerRadius=new CornerRadius(5) };
        string Key() => MediaPaletteModes[_mMode];
        int activeCode = -1;
        int generation = 0;
        bool suspended=false;
        var outputs = new ContentControl { HorizontalContentAlignment = HorizontalAlignment.Stretch };
        var emptyView = Txt("待生成",14,MediaMuted);
        emptyView.VerticalAlignment=VerticalAlignment.Center;emptyView.HorizontalAlignment=HorizontalAlignment.Center;
        var imHost = new Grid { Height = 256 };
        imHost.Children.Add(picture);
        imHost.Children.Add(emptyView);

        void Mark(int id, bool active)
        {
            if(!tiles.TryGetValue(id, out var tile))return;
            tile.BorderBrush = active?BrushOf("#007965"):Brushes.Transparent;
            tile.BorderThickness = new Thickness(active?2:0);
        }
        void Pick(int id)
        {
            var item = _mTable?["rows"]?.AsArray().FirstOrDefault(v=>Mi(v?["code"],-1)==id)
                ?? throw new InvalidOperationException("当前色表没有此码");
            Mark(activeCode,false); Mark(id,true); activeCode=id; _mPick=id;
            string hex = MHex(item["rgb"]);
            selected.Text=id.ToString();
            rgb.Text=MTriplet(item["rgb"]);
            var chip = new Border { Height=108, Background=BrushOf(hex), CornerRadius=new CornerRadius(5),
                BorderBrush = BrushOf("#CBD5D9"), BorderThickness = new Thickness(.5) };
            detail.Content = Stack(chip, Row(MHeading($"色码 {id}"),MMono(hex,MediaMuted),
                MClick("复制",()=> { Clipboard.SetText(hex); Note("已复制 "+hex); })),
                MInfo(("RGB",MTriplet(item["rgb"])),
                ("来源",Ms(_mTable!["source"])=="user"?"用户色表":"逻辑示意 · 非实测")));
        }
        void TableView()
        {
            if (_mTable?["mode"]?.ToString()!=Key())return;
            var rows=_mTable["rows"]!.AsArray();
            var cols = rows.Count==6?3:8;
            double height = cols==3?65:48;
            var grid = new UniformGrid { Columns = cols };
            tiles.Clear();
            foreach (var entry in rows)
            {
                int val=Mi(entry!["code"]);
                var name=$"色码 {val}  ·  {MHex(entry["rgb"])}";
                var tile = new Border { Padding=new Thickness(1), Height=height, CornerRadius=new CornerRadius(3),
                    ToolTip=name, Cursor=Cursors.Hand, Focusable=true,
                    Child=new Border{ Background=BrushOf(MHex(entry["rgb"])), CornerRadius = new CornerRadius(1.5) } };
                AutomationProperties.SetName(tile,name);
                tile.MouseLeftButtonDown+=(_,e)=>{Pick(val);tile.Focus();e.Handled=true;};
                tile.KeyDown+=(_,e)=>{
                    if(e.Key is System.Windows.Input.Key.Enter or System.Windows.Input.Key.Space){Pick(val);e.Handled=true;return;}
                    int step=e.Key switch{System.Windows.Input.Key.Left=>-1,System.Windows.Input.Key.Right=>1,System.Windows.Input.Key.Up=>-cols,System.Windows.Input.Key.Down=>cols,_=>0};
                    if(step==0)return;
                    int index=grid.Children.IndexOf(tile)+step;
                    if(index>=0&&index<rows.Count){
                        Pick(Mi(rows[index]!["code"]));grid.Children[index].Focus();}
                    e.Handled=true;
                };
                tiles.Add(val,tile);grid.Children.Add(tile);
            }
            mapBox.Child=grid; colorHost.Content=mapBox;
            status.Text=$"{(Ms(_mTable["source"])=="user"?"用户色表":"逻辑示意 · 非实测")}　·　{rows.Count} 码　·　{Ms(_mTable["bits"])} bit　·　格式 {Ms(_mTable["format"])}　·　{Mi(_mTable["bytes"]):N0} B";
            Pick(tiles.ContainsKey(_mPick)?_mPick:tiles.Keys.First());
        }
        void RenderPreview()
        {
            var item=_mBuilt;
            if(item==null){
                sampleView.Source=null;
                emptyView.Visibility=Visibility.Visible;
                outputs.Content=null;
                tip.Text="";RefreshNotice();
                return;
            }
            emptyView.Visibility=Visibility.Collapsed;
            sampleView.Source=MBitmap(item["preview"]);
            tip.Text=$"{Ms(item["bytes"])} B  ·  FNV {Ms(item["fnv"])}";
            RefreshNotice();
            outputs.Content=Row(MButton("导出 BIN",()=>Export("image-"+Ms(item["token"]),"HueLeaf-"+Key()+".bin")),
                MButton("运行",()=>PlanRun("image",new{imageToken=Ms(item["token"])}),true));
        }
        void Invalidate()
        {
            generation++;
            _mBuilt=null; RenderPreview();
        }
        async Task ReadTable()
        {
            var key=Key();
            tiles.Clear();_mTable=null;colorHost.Content=MSub("正在读取色表…");detail.Content=null;
            var response=await Api("palette_table",new {mode=key});
            if(key!=Key()||suspended)return;
            _mTable=response;
            if(_mBuilt!=null&&Ms(_mBuilt["tableSHA256"])!=Ms(_mTable["tableSHA256"]))_mBuilt=null;
            TableView();RenderPreview();
        }
        async Task ImportTable()
        {
            var dialog = new OpenFileDialog { Filter="色表|*.json" };
            if(dialog.ShowDialog(this)!=true)return;
            var key=Key();
            var imported=MReadJson(dialog.FileName,262144);
            if(Ms(imported["mode"])!=key || imported["rows"] is not JsonArray rows)
                throw new InvalidDataException("色档不匹配或未包含 rows");
            if(!Confirm($"将 {rows.Count} 个 RGB 值存到成果目录 palettes/{key}.json？"))return;
            var raw=rows.Select(r=>new {code=r!["code"],rgb=r["rgb"]}).ToArray();
            await Api("palette_set",new { mode=key,rows=raw });
            if(key==Key()&&!suspended){Invalidate();await ReadTable();}
        }
        async Task Generate(bool useChart)
        {
            var key=Key();int revision=generation;
            object args;
            if(useChart)args=new{mode=key,type="chart",page=0,repeat=_mRepeat};
            else
            {
                if(_mPaletteFile.Length==0)throw new InvalidOperationException("先选择图片或 BIN");
                args=new{mode=key,type=_mPaletteFile.EndsWith(".bin",StringComparison.OrdinalIgnoreCase)?"bin":"image",
                    file=_mPaletteFile,fit=new[]{"contain","cover","stretch"}[_mFit],dither=_mDither,
                    brightness=MNum(brightness,"亮度",-255,255),contrast=MNum(contrast,"对比度",0,4)};
            }
            var result=await Api("palette_build",args);
            if(revision!=generation||suspended)return;
            if(Ms(_mTable?["tableSHA256"])!=Ms(result["tableSHA256"])){await ReadTable();if(revision!=generation||suspended)return;}
            _mBuilt=result;RenderPreview();Note(useChart?"校色板已生成":"静图已生成");
        }
        async Task ChoosePhoto()
        {
            var dialog=new OpenFileDialog {Filter="图片或裸数据|*.png;*.jpg;*.jpeg;*.bin"};
            if(dialog.ShowDialog(this)!=true)return;
            var target=await Upload(dialog.FileName);
            _mPaletteFile=target;_mPaletteFileName=Path.GetFileName(dialog.FileName);fileLabel.Text=_mPaletteFileName;
            Invalidate();await Generate(false);
        }
        async Task FindRgb()
        {
            int[] values=rgb.Text.Split(new[]{' ', ',', '，','\t'},StringSplitOptions.RemoveEmptyEntries)
                .Select(v=>int.TryParse(v,out int t)?t:-1).ToArray();
            if(values.Length!=3||values.Any(v=>v<0||v>255))throw new InvalidOperationException("请输入 3 个 0–255 的 RGB 数值");
            string key=Key();
            var data=await Api("palette_pick",new{mode=key,rgb=values});
            if(key!=Key())return;
            if(Ms(_mTable?["tableSHA256"])!=Ms(data["tableSHA256"]))await ReadTable();
            if(key!=Key()||suspended)return;
            Pick(Mi(data["code"]));
            Note(data["exact"]?.GetValue<bool>()==true?"RGB 精确匹配":"最近 RGB 匹配");
        }
        mode.SelectionChanged+=async(_,_)=>{if(mode.SelectedIndex<0)return;_mMode=mode.SelectedIndex;_mPick=0;Invalidate();await Guard(ReadTable);};
        repeat.SelectionChanged+=(_,_)=>{_mRepeat=repeat.SelectedIndex;Invalidate();};
        fit.SelectionChanged+=(_,_)=>{_mFit=fit.SelectedIndex;Invalidate();};
        brightness.TextChanged+=(_,_)=>{_mBright=brightness.Text;Invalidate();};
        contrast.TextChanged+=(_,_)=>{_mContrast=contrast.Text;Invalidate();};
        dither.Click+=(_,_)=>{_mDither=dither.IsChecked==true;Invalidate();};
        sampleView.MouseLeftButtonDown+=(_,e)=>{
            if(_mBuilt?["tiles"] is not JsonArray list)return;
            var p=e.GetPosition(sampleView);
            double side=Math.Min(sampleView.ActualWidth,sampleView.ActualHeight);
            double x=(p.X-(sampleView.ActualWidth-side)/2)*240/side,y=(p.Y-(sampleView.ActualHeight-side)/2)*240/side;
            foreach(var t in list){
                if(x<Mi(t![1])||x>=Mi(t[3])||y<Mi(t[2])||y>=Mi(t[4]))continue;
                Pick(Mi(t[0]));break;
            }
        };
        mode.Unloaded+=(_,_)=>{
            suspended=true;
            if(_mRefreshPaletteNotice==RefreshNotice)_mRefreshPaletteNotice=null;
        };
        _=Guard(ReadTable);
        var left=Card(Stack(Row(MHeading("色码"),status),colorHost,
            Row(MField("色码",selected),MClick("定位",()=>Pick(MInt(selected,"色码",0,_mMode>=2?63:6))),
                MField("目标 RGB",rgb),MButton("查色",FindRgb))));
        var build=Card(Stack(MHeading("静图编译"),
            Row(MButton("导入图片 / BIN",ChoosePhoto),fileLabel),
            Row(MField("缩放",fit),MField("亮度",brightness),MField("对比度",contrast),dither,MButton("生成",()=>Generate(false))),
            Row(MField("次序",repeat),MButton("生成校色板",()=>Generate(true)))));
        return Page("图像色表",Two(Stack(left,build),Stack(Card(detail),Card(Stack(MHeading("静图预览"),imHost,tip,outputs,note))),304),
            mode,MButton("重新读取",async()=>{Invalidate();await ReadTable();}),MButton("导入色表",ImportTable),MButton("导出色表",()=>{if(_mTable?["mode"]?.ToString()!=Key())throw new InvalidOperationException("请先读取色表");
                MWriteJson(Key()+".json",_mTable);return Task.CompletedTask;}));
    }
}
