using System;
using System.Linq;
using System.IO;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    sealed class TrackSession
    {
        public JsonNode Draft = null!;
        public JsonNode? Baseline;
        public int Frame, Bank, Slot, Region=-1, Start, End, Phase, PhaseEnd, Mode;
        public Stack<string> Past=new(), Future=new();
        public string? Copied;
        public JsonArray Banks => Draft["banks"]!.AsArray();
        public JsonArray Frames => Draft["frames"]!.AsArray();
        public JsonNode Active => Frames[Frame]!;
        public JsonNode Table=>Banks[Bank]!;
        public JsonArray Track=>Table["slots"]![Slot]!.AsArray();
        public JsonArray? Rects=>Active["rects"]?.AsArray();
        public int ScanCount=>Frames.Sum(f=>Mi(f!["repeat"],1));
        public int TotalWidth=>Table["slots"]!.AsArray().Max(ph=>Units(ph!));
        public static int Units(JsonNode phases) => phases.AsArray().Sum(a=>Mi(a![1]));
        public bool Dirty=>!JsonNode.DeepEquals(Baseline,Draft);
        public void Use(JsonNode document)
        {
            Validate(document);
            Draft=document.DeepClone();Baseline=document.DeepClone();
            Past.Clear();Future.Clear();Frame=Bank=Slot=Phase=PhaseEnd=Start=End=Mode=0;
            Region=-1;Select(0);
        }
        public void Normalize()
        {
            Bank=Math.Clamp(Bank,0,Banks.Count-1);
            Frame=Math.Clamp(Frame,0,Frames.Count-1);
            Start=Math.Clamp(Start,0,Frames.Count-1);
            End=Math.Clamp(End,0,Frames.Count-1);
            Region=Math.Clamp(Region,-1,(Rects?.Count??0)-1);
            Phase=Math.Clamp(Phase,0,Math.Max(0,Track.Count-1));
            PhaseEnd=Math.Clamp(PhaseEnd,0,Math.Max(0,Track.Count-1));
        }
        public void Select(int index,bool extend=false)
        {
            Frame=End=index;if(!extend)Start=index;
            Bank=Mi(Active["bank"]);Phase=PhaseEnd=0;Region=-1;
            Mode=Rects==null?2:0;
            Normalize();
        }
        public void Apply(Action cmd)
        {
            string initial=Draft.ToJsonString();
            try {cmd();Validate(Draft);Normalize();}
            catch {Draft=JsonNode.Parse(initial)!;Normalize();throw;}
            if(initial==Draft.ToJsonString())return;
            Keep(Past,initial);Future.Clear();
        }
        static void Keep(Stack<string> stack,string snapshot)
        {
            if(stack.Count>=48||stack.Sum(z=>(long)z.Length)+snapshot.Length>12_000_000)
            {
                long count=snapshot.Length;
                var saved=stack.Take(35).TakeWhile(t=>(count+=t.Length)<=12_000_000).Reverse().ToArray();
                stack.Clear();foreach(var t in saved)stack.Push(t);
            }
            stack.Push(snapshot);
        }
        public void Undo(bool forward=false)
        {
            var pop=forward?Future:Past;
            if(pop.Count==0)return;
            Keep(forward?Past:Future,Draft.ToJsonString());
            Draft=JsonNode.Parse(pop.Pop())!;Normalize();Select(Frame);
        }
        static void Require(bool test,string why){if(!test)throw new InvalidDataException(why);}
        static int Range(JsonNode? v,int min,int max,string title)
        {
            int n=-1;
            Require(v is JsonValue j&&j.TryGetValue<int>(out n)&&n>=min&&n<=max,$"{title}范围 {min}–{max}");
            return n;
        }
        public static void Validate(JsonNode p)
        {
            Require(p["banks"] is JsonArray { Count:>=1 and <=8 },"波形表数量 1–8");
            Require(p["frames"] is JsonArray { Count:>=1 and <=210 },"步骤数量 1–210");
            var banks=p["banks"]!.AsArray();
            if(p["pll"]!=null)Require(Range(p["pll"],4,7,"PLL") is 4 or 7,"PLL 可选 04 或 07");
            foreach(var item in banks)
            {
                var bank=item!;
                Require(bank["slots"] is JsonArray{ Count:8 },"每表应有 8 轨");
                var tracks=bank["slots"]!.AsArray();
                Require(bank["align"]==null||Ms(bank["align"]) is "start" or "end","短轨对齐方式无效");
                int width=0;
                for(int i=0;i<8;i++)
                {
                    var track=tracks[i]!;
                    Require(track is JsonArray{ Count:<=83 },"每轨最多 83 单位");
                    foreach(var phase in track.AsArray()){
                        Require(phase is JsonArray { Count:2 } && phase[0] is JsonValue t&&t.TryGetValue<string>(out var code)&&MediaLevels.Contains(code),"相位格式无效");
                        Range(phase![1],1,83,"段宽");
                        if(i==3)Require(Ms(phase[0])=="0","动作槽 3 锁定在零电平");
                    }
                    width=Math.Max(width,Units(track));
                }
                Require(width>=1&&width<=83,"单表宽度范围 1–83 t");
                foreach(var track in tracks){
                    var seq=track!.AsArray().Select(t=>Ms(t![0])).ToList();
                    if(Units(track)<width){if(Ms(bank["align"])=="start")seq.Add("0");else seq.Insert(0,"0");}
                    Require(seq.Where((c,i)=>i==0||c!=seq[i-1]).Count()<=32,"合并及补零后每轨不得超过 32 段");
                }
            }
            int total=0;
            foreach(var item in p["frames"]!.AsArray())
            {
                var frame=item!;
                Range(frame["bank"],0,banks.Count-1,"表索引");
                total+=frame["repeat"]==null?1:Range(frame["repeat"],1,210,"重复数");
                Require(frame.AsObject().ContainsKey("rects")!=frame.AsObject().ContainsKey("pixels"),"需矩形或像素位面");
                if(frame["rects"] is JsonArray rects){
                    Require(rects.Count<=28,"每步最多 28 个矩形");
                    foreach(var r in rects){
                        Require(r is JsonArray {Count:5},"矩形格式为 [X,Y,宽,高,槽号]");
                        int x=Range(r![0],0,239,"X"),y=Range(r[1],0,239,"Y");
                        Range(r[2],1,240-x,"宽度");Range(r[3],1,240-y,"高度");Range(r[4],0,7,"槽号");
                    }
                }else Require(frame["pixels"] is JsonArray {Count:240} lines&&lines.All(r=>r is JsonValue v&&v.TryGetValue<string>(out var line)&&line.Length==240&&line.All(c=>c>='0'&&c<='7')),"像素位面应为 240 × 240 的槽号");
            }
            Require(total<=210,"展开后最多 210 扫");
        }

        public static JsonArray ParseTrack(string code)
        {
            var phases = new JsonArray();
            if(code.Length>2048)throw new InvalidOperationException("相位输入过长");
            foreach(var s in Regex.Split(code.Trim().ToUpperInvariant(),@"[\s,，;；→]+").Where(n=>n!=""))
            {
                if(Regex.IsMatch(s,"^[0-7]+$")){
                    if(s.Length>83)throw new InvalidOperationException("单轨最多 83 单位");
                    foreach(char c in s){
                        string level=MediaLevels[c-'0'];
                        if(phases.Count>0&&Ms(phases[^1]![0])==level)phases[^1]![1]=Mi(phases[^1]![1])+1;
                        else phases.Add(new JsonArray(level,1));
                    }
                } else {
                    var m=Regex.Match(s,@"^(SWK|WK|SK|SW|K|W|S|[0-7])(?:[:：*×X]?([0-9]+))?$");
                    if(!m.Success)throw new InvalidOperationException("无法解析 "+s+"，示例 0:2");
                    string key=m.Groups[1].Value;
                    string level=int.TryParse(key,out int idx)?MediaLevels[idx]:key;
                    int length=m.Groups[2].Success?int.Parse(m.Groups[2].Value):1;
                    phases.Add(new JsonArray(level,length));
                }
                if(Units(phases)>83)throw new InvalidOperationException("单轨最多 83 单位");
            }
            return phases;
        }
        public static string Notation(JsonNode a)=>string.Join(" ",a.AsArray().Select(t=>$"{Ms(t![0])}:{Mi(t[1])}"));
        public static byte[] Render(JsonNode frame)
        {
            if(frame["pixels"] is JsonArray rows)
                return string.Concat(rows.Select(r=>Ms(r))).Select(ch=>(byte)(ch-'0')).ToArray();
            var buffer=Enumerable.Repeat((byte)3,57600).ToArray();
            foreach(var rect in frame["rects"]!.AsArray()){
                var a=rect!.AsArray().Select(n=>Mi(n)).ToArray();
                for(int y=a[1];y<a[1]+a[3];y++)Array.Fill(buffer,(byte)a[4],y*240+a[0],a[2]);
            }
            return buffer;
        }
        public static JsonArray ToPixels(byte[] buffer)
        {
            var rows=new JsonArray();
            for(int y=0;y<240;y++)rows.Add(new string(Array.ConvertAll(buffer[(y*240)..((y+1)*240)],n=>(char)('0'+n))));
            return rows;
        }
        public static JsonArray ToRects(byte[] pixels)
        {
            var rects=new JsonArray();
            var prev=new Dictionary<(int x,int width,int slot),JsonArray>();
            for(int y=0;y<240;y++){
                var next=new Dictionary<(int,int,int),JsonArray>();
                for(int x=0;x<240;){
                    int i=x,slot=pixels[y*240+x++];
                    while(x<240&&pixels[y*240+x]==slot)x++;
                    if(slot==3)continue;
                    var k=(i,x-i,slot);
                    if(!prev.TryGetValue(k,out var rect)){
                        Require(rects.Count<28,"转换后超过 28 个矩形，已保留像素位面");
                        rect=new JsonArray(i,y,x-i,0,slot);rects.Add(rect);
                    }
                    rect[3]=Mi(rect[3])+1;next[k]=rect;
                }
                prev=next;
            }
            return rects;
        }
        public static void AsRaster(JsonNode frame,byte[] buffer)
        {
            frame.AsObject().Remove("rects");frame["pixels"]=ToPixels(buffer);
        }
        public void ShiftFrames(int offsetX,int offsetY,int times)
        {
            int lo=Math.Min(Start,End),hi=Math.Max(Start,End);
            if((hi-lo+1)*(times-1)+Frames.Count>210)throw new InvalidOperationException("展开后超过 210 步");
            int at=hi+1;
            for(int c=1;c<times;c++){
                for(int j=lo;j<=hi;j++){
                    var clone=Frames[j]!.DeepClone();
                    if(clone["rects"] is JsonArray regions){
                        foreach(var r in regions){r![0]=Mi(r[0])+offsetX*c;r[1]=Mi(r[1])+offsetY*c;}
                    }else if(offsetX!=0||offsetY!=0){
                        var src=Render(clone);var dst=Enumerable.Repeat((byte)3,57600).ToArray();
                        for(int y=0;y<240;y++)for(int x=0;x<240;x++){
                            int i=y*240+x;if(src[i]==3)continue;
                            int nx=x+offsetX*c,ny=y+offsetY*c;
                            Require(nx>=0&&nx<240&&ny>=0&&ny<240,"偏移后像素越界");
                            dst[ny*240+nx]=src[i];
                        }
                        AsRaster(clone,dst);
                    }
                    Frames.Insert(at++,clone);
                }
            }
        }
        public void PixelInfo(int x,int y,out string summary,out string detail)
        {
            var totals=MediaLevels.ToDictionary(k=>k,k=>0);
            var lines=new List<string>();
            int n=0;
            foreach(var frame in Frames)
            {
                var f=frame!;
                int code=Render(f)[y*240+x],count=Mi(f["repeat"],1);
                var b=Banks[Mi(f["bank"])]!;
                var selected=b["slots"]![code]!;
                var width=b["slots"]!.AsArray().Max(track=>Units(track!));
                foreach(var phase in selected.AsArray())totals[Ms(phase![0])]+=count*Mi(phase[1]);
                int fill=width-Units(selected);
                totals["0"]+=fill*count;
                string seq=Notation(selected);
                if(fill>0)seq=Ms(b["align"])=="start"?seq+" 0:"+fill:"0:"+fill+" "+seq;
                lines.Add($"{n+1:D3}–{n+count:D3}    槽 {code}   {seq}");
                n+=count;
            }
            summary=string.Join("   ",totals.Where(kv=>kv.Value>0).Select(kv=>kv.Key+" × "+kv.Value+" t"));
            detail=string.Join("\n",lines);
        }
    }

    static byte[] MMask(BitmapSource source,int mode,int threshold,int ink)
    {
        int w=source.PixelWidth,h=source.PixelHeight;
        if((long)w*h>48000000)throw new InvalidDataException("素材过大");
        var picture=new FormatConvertedBitmap(source,PixelFormats.Bgra32,null,0);
        var buffer=new byte[w*h*4];picture.CopyPixels(buffer,w*4,0);
        var result=Enumerable.Repeat((byte)3,57600).ToArray();
        double scale=Math.Min(240d/w,240d/h);
        var anchors=MediaTints.Select(s=>(Color)ColorConverter.ConvertFromString(s)).ToArray();
        for(int y=0;y<240;y++)for(int x=0;x<240;x++){
            int sx=(int)Math.Floor((x+.5-120)/scale+w*.5),sy=(int)Math.Floor((y+.5-120)/scale+h*.5);
            if(sx<0||sx>=w||sy<0||sy>=h)continue;
            int off=(sy*w+sx)*4;
            if(buffer[off+3]<128)continue;
            int r=buffer[off+2],g=buffer[off+1],b=buffer[off];
            int lum=(r*299+g*587+b*114)/1000;
            int slot=mode switch{
                1=>Math.Min(7,lum/32),
                2=>Enumerable.Range(0,8).MinBy(i=>(r-anchors[i].R)*(r-anchors[i].R)+(g-anchors[i].G)*(g-anchors[i].G)+(b-anchors[i].B)*(b-anchors[i].B)),
                _=>lum<threshold?ink:3
            };
            result[y*240+x]=(byte)slot;
        }
        return result;
    }
}
