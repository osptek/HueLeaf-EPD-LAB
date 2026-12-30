using System.Globalization;
using System.Text.RegularExpressions;

namespace HueLeaf.Desktop;

/// <summary>Time units are integral LUT units. Slot numbers are not native pixel codes.</summary>
internal readonly record struct Pulse(string Code, int Width)
{
    internal string Label => Code == "0" ? "HOLD" : Code;
    internal static readonly string[] Axis = ["SWK", "SW", "WK", "W", "0", "K", "S", "SK"];
    internal static readonly string[] Names = Axis.Select(v => v=="0"?"HOLD":v).ToArray();
    internal static Pulse[] Read(JsonNode array) => array.AsArray()
        .Select(n=>new Pulse(n![0]!.ToString(),n[1]!.GetValue<int>())).ToArray();
    internal static JsonArray Write(IEnumerable<Pulse> values)
    {
        var result=new JsonArray();
        foreach (var p in values) {
            if (p.Width is <1 or >83 || !Axis.Contains(p.Code)) throw new ArgumentException("单段宽度 1–83 t");
            if(result.Count>=128) throw new ArgumentException("每组最多 128 段");
            result.Add(new JsonArray(p.Code,p.Width));
        }
        if(result.Count==0)throw new ArgumentException("至少保留一段");
        return result;
    }
    internal static string Summary(IEnumerable<Pulse> values) =>
        string.Join(" ",values.Select(p=>$"{p.Code}:{p.Width}"));
    internal static string GroupLabel(int i)=>i<26?((char)('A'+i)).ToString():"G"+(i+1);
    internal static Pulse[] Parse(string input)
    {
        if(input.Length>5000)throw new ArgumentException("表达式过长");
        var source=Regex.Replace(input.ToUpperInvariant().Replace("HOLD","0").Replace('：',':'),@"[，,;；→、]+"," ");
        for(int k=0;k<12 && source.Contains('(');k++){
            int expanded=0;
            source=Regex.Replace(source,@"\(([^()]+)\)\s*[×*X]\s*(\d+)",m=>{
                var block=" "+m.Groups[1].Value+" ";
                if(!int.TryParse(m.Groups[2].Value,out var n)||n is <1 or >128 || (expanded+=block.Length*n)>5000)
                    throw new ArgumentException("重复块过长");
                return string.Concat(Enumerable.Repeat(block,n));
            });
            if(source.Length>5000)throw new ArgumentException("表达式过长");
        }
        var fields=Regex.Split(source.Trim(),@"\s+");
        if(fields.Length is <1 or >128)throw new ArgumentException("每组 1–128 段");
        return fields.Select(field=>{
            var m=Regex.Match(field,@"^(0|K|S|SK|W|WK|SW|SWK)[:×*X](\d+)$");
            if(!m.Success||!int.TryParse(m.Groups[2].Value,out var n)||n is <1 or >83)
                throw new ArgumentException("请按 K:8 0:2 SW:4 输入，单段 1–83 t");
            return new Pulse(m.Groups[1].Value,n);
        }).ToArray();
    }

    internal static Pulse[] Transform(Pulse[] src,int start,int end,int kind,double factor)
    {
        if(start<0||end<start||end>=src.Length)throw new ArgumentException("请检查所选范围");
        var middle=src[start..(end+1)];
        if(kind==3)return middle;
        if(kind==0){
            if(!double.IsFinite(factor)||factor is <1 or >128 ||factor!=Math.Floor(factor)||src.Length+middle.Length*(factor-1)>128)
                throw new ArgumentException("重复次数应为正整数，展开后不超过 128 段");
            middle=Enumerable.Repeat(middle,(int)factor).SelectMany(q=>q).ToArray();
        }
        if(kind==1)Array.Reverse(middle);
        if(kind==2){
            if(!double.IsFinite(factor)||factor<=0||factor>128)throw new ArgumentException("缩放倍数应大于 0，且不超过 128");
            middle=middle.Select(p=>new Pulse(p.Code,(int)Math.Round(p.Width*factor,MidpointRounding.AwayFromZero))).ToArray();
        }
        var result=src[..start].Concat(middle).Concat(src[(end+1)..]).ToArray();
        Write(result);
        return result;
    }
    internal static int[] CandidateWidths(string s)
    {
        var values=Regex.Split(s.Trim(),@"[\s,，;；、]+");
        if(values.Length is <1 or >28)throw new ArgumentException("候选数量 1–28");
        return values.Select(v=>int.TryParse(v,out int w)&&w is >=1 and <=83?w:
            throw new ArgumentException("候选宽度为 1–83 的整数，用逗号分隔")).ToArray();
    }
    internal static (int x,int y,int w,int h) Rect(int count,int j)
    {
        var cols=(int)Math.Ceiling(Math.Sqrt(count+1));var rows=(count+cols)/cols;
        var w=224/cols;var h=224/rows;var edge=Math.Min(12,Math.Min(w,h)/6);
        return (8+j%cols*w+edge,8+j/cols*h+edge,w-edge*2,h-edge*2);
    }
    // Derived only from the backend's compiled assignments. Never guess slot or bank numbers.
    internal static JsonObject MultiTrack(JsonNode project, JsonNode batch)
    {
        var rows=batch["assignments"]!.AsArray();
        var regions=batch["regions"]!.AsArray();
        var frames=new JsonArray();
        int cycles=batch["cycles"]!.GetValue<int>();
        for(int pass=0;pass<cycles;pass++)
        for(int i=0;i<rows.Count;i++){
            int bank=batch["bankIndex"]![i]!.GetValue<int>();
            var rects=new JsonArray();
            for(int k=0;k<regions.Count;k++){
                var r=regions[k]!;
                int code=rows[i]![k]!.GetValue<int>();
                if(code==3)continue;
                rects.Add(new JsonArray(r["x"]!.DeepClone(),r["y"]!.DeepClone(),r["w"]!.DeepClone(),r["h"]!.DeepClone(),code));
            }
            var last=frames.LastOrDefault();
            if(last!=null&&last["bank"]!.GetValue<int>()==bank&&JsonNode.DeepEquals(last["rects"],rects))
                last["repeat"]=last["repeat"]!.GetValue<int>()+1;
            else frames.Add(new JsonObject{["bank"]=bank,["rects"]=rects,["repeat"]=1});
        }
        return new JsonObject{["name"]=project["name"]!.DeepClone(),["pll"]=project["pll"]!.DeepClone(),
            ["banks"]=batch["lut"]!.DeepClone(),["frames"]=frames};
    }
}

internal sealed class WaveSession
{
    internal sealed record Snapshot(JsonNode Project,int Group,int Phase);
    readonly List<Snapshot> past=[], next=[];
    internal JsonNode Project {get;private set;}
    internal JsonNode Baseline {get;private set;}
    internal int Revision {get;private set;}
    internal int Group, Phase;
    internal bool Dirty => !JsonNode.DeepEquals(Baseline,Project);
    internal bool CanUndo=>past.Count>0;
    internal bool CanRedo=>next.Count>0;
    internal JsonArray Groups=>Project["groups"]!.AsArray();
    internal JsonNode Selected=>Groups[Group]!;
    internal Pulse[] Wave=>Pulse.Read(Selected["wave"]!);
    internal string GroupName=>Selected["name"]!.ToString();
    internal int Ticks=>Project["ticks"]!.GetValue<int>();
    internal int Cycles=>Project["cycles"]!.GetValue<int>();
    internal string Mode=>Project["mode"]!.ToString();
    internal int Pll=>Project["pll"]!.GetValue<int>();
    internal int Batch=>Mode=="parallel"?0:Group;
    internal int[] Widths=>Groups.Select(v=>Pulse.Read(v!["wave"]!).Sum(x=>x.Width)).ToArray();
    internal string[] Names=>Groups.Select((g,i)=>Pulse.GroupLabel(i)+"    "+g!["name"]!.ToString()).ToArray();
    internal string[] PhaseNames=>Wave.Select((p,j)=>$"{j+1:00}   {p.Label}  ×  {p.Width}").ToArray();
    internal WaveSession(JsonNode doc)
    {
        Baseline=doc["project"]!.DeepClone(); Project=Baseline.DeepClone();
        Revision=doc["rev"]!.GetValue<int>();
    }
    internal void Saved(int rev, JsonNode saved)
    {
        Revision=rev;
        Baseline=saved.DeepClone();
    }
    internal void Clamp()
    {
        Group=Math.Clamp(Group,0,Groups.Count-1);
        Phase=Math.Clamp(Phase,0,Wave.Length-1);
    }
    internal void Edit(Action<JsonNode> update,int? group=null,int? phase=null)
    {
        var copy=Project.DeepClone();update(copy);
        if(JsonNode.DeepEquals(Project,copy)){Group=group??Group;Phase=phase??Phase;Clamp();return;}
        past.Add(new(Project,Group,Phase));
        if(past.Count>80)past.RemoveAt(0);
        Project=copy;Group=group??Group;Phase=phase??Phase;Clamp();next.Clear();
    }
    internal void ChangeWave(Pulse[] wave,int? phase=null) =>
        Edit(p=>p["groups"]![Group]!["wave"]=Pulse.Write(wave),null,phase);
    internal void Travel(bool redo)
    {
        var from=redo?next:past;var to=redo?past:next;
        if(from.Count==0)return;
        to.Add(new(Project,Group,Phase));
        var snap=from[^1];from.RemoveAt(from.Count-1);
        Project=snap.Project;Group=snap.Group;Phase=snap.Phase;Clamp();
    }
    internal void MoveGroup(int by)
    {
        var target=Group+by;
        if(target<0||target>=Groups.Count)return;
        Edit(d=>{var g=d["groups"]!.AsArray();var source=g[Group];g.RemoveAt(Group);g.Insert(target,source);},target);
    }
    internal void InsertGroup(bool duplicate)
    {
        if(Groups.Count>=28)throw new ArgumentException("最多 28 组");
        var add=duplicate?Selected.DeepClone():new JsonObject{["name"]="新波形",["wave"]=Pulse.Write([new("0",2)])};
        if(duplicate)add["name"]=string.Concat(GroupName.EnumerateRunes().Take(66).Select(v=>v.ToString()))+" 副本";
        Edit(d=>d["groups"]!.AsArray().Add(add),Groups.Count,0);
    }
    internal void RemoveGroup()
    {
        if(Groups.Count<=1)throw new ArgumentException("至少保留一个实验组");
        Edit(d=>d["groups"]!.AsArray().RemoveAt(Group),Math.Max(Group-1,0),0);
    }
}
