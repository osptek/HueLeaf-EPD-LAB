using System.Diagnostics;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Runtime.Versioning;
using System.Text.Encodings.Web;

[assembly:SupportedOSPlatform("windows")]

namespace HueLeaf.Lab;

public record Locations(string Results,string Archive)
{
    public static string Root {get;}=Path.TrimEndingDirectorySeparator(Path.GetFullPath(
        Environment.GetEnvironmentVariable("HUELEAF_CE_HOME") ??
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Osptek","HueLeafEPDCommunity")));
    public static string Settings => Path.Combine(Root,"community-locations.json");
    public static string AppDir => AppContext.BaseDirectory;
    public static Locations Read()
    {
        if(File.Exists(Settings))return (JsonSerializer.Deserialize<Locations>(File.ReadAllText(Settings))
            ?? throw new IOException("目录设置无效")).Checked();
        return new(Path.Combine(Root,"Results"),Path.Combine(Root,"Archive"));
    }
    public Locations Checked()
    {
        static string Folder(string p) {
            if(string.IsNullOrWhiteSpace(p)||!Path.IsPathFullyQualified(p))throw new IOException("请选择完整的文件夹路径");
            var dir=Path.TrimEndingDirectorySeparator(Path.GetFullPath(p));
            if(dir.StartsWith(@"\\")||dir.Length<=3||dir.AsSpan(2).Contains(':'))throw new IOException("请选择本机独立文件夹");
            if(dir.StartsWith(AppDir,StringComparison.OrdinalIgnoreCase)||dir.Equals(Path.TrimEndingDirectorySeparator(AppDir),StringComparison.OrdinalIgnoreCase))
                throw new IOException("请选择程序目录以外的文件夹");
            for(DirectoryInfo? part=new(dir);part!=null;part=part.Parent){
                if(part.Exists&&(part.Attributes&FileAttributes.ReparsePoint)!=0)
                    throw new IOException("目录路径中不能有重定向");
            }
            Directory.CreateDirectory(dir);
            using(var f=new FileStream(Path.Combine(dir,Guid.NewGuid().ToString("N")+".tmp"),FileMode.CreateNew,FileAccess.Write,FileShare.None,1,FileOptions.DeleteOnClose)) f.WriteByte(1);
            return dir;
        }
        var a=Folder(Results);var b=Folder(Archive);
        if((a+"\\").StartsWith(b+"\\",StringComparison.OrdinalIgnoreCase)||(b+"\\").StartsWith(a+"\\",StringComparison.OrdinalIgnoreCase))
            throw new IOException("成果与归档请选择两个独立目录");
        return new(a,b);
    }
    public void Save()
    {
        Directory.CreateDirectory(Root);
        var tmp=Settings+"."+Guid.NewGuid().ToString("N");
        File.WriteAllText(tmp,JsonSerializer.Serialize(this));
        File.Move(tmp,Settings,true);
    }
}
public sealed class Session : IDisposable
{
    public static readonly UTF8Encoding Utf8=new(false);
    // The MCP binary and GUI must agree about the distribution channel and wire schema.
    public static readonly string Key="HueLeaf-Community-2-"+Convert.ToHexString(SHA256.HashData(Utf8.GetBytes(
        WindowsIdentity.GetCurrent().User?.Value+"|"+Locations.Root.ToUpperInvariant())))[..22];
    // Local JSON Lines, never embedded in HTML. Base64 '+' must stay one byte on every hop.
    public static readonly JsonSerializerOptions Options=new(){Encoder=JavaScriptEncoder.UnsafeRelaxedJsonEscaping};
    readonly SemaphoreSlim gate=new(1,1);
    NamedPipeClientStream? pipe;
    StreamReader? reader;
    StreamWriter? writer;
    long id;
    string? workspace;
    bool disposed;
    public static JsonObject Obj(object? value)=>value is null?new():JsonSerializer.SerializeToNode(value,Options)!.AsObject();
    public static Process Start(string path,params string[] args)
    {
        var psi=new ProcessStartInfo(path){WorkingDirectory=Locations.AppDir,UseShellExecute=false,CreateNoWindow=true};
        foreach(var a in args)psi.ArgumentList.Add(a);
        return Process.Start(psi)??throw new IOException("无法启动工作进程");
    }
    async Task Connect(bool urgent)
    {
        for(int i=0;i<16;i++){
            pipe?.Dispose();
            pipe=new(".",Key,PipeDirection.InOut,PipeOptions.Asynchronous|PipeOptions.CurrentUserOnly);
            try{await pipe.ConnectAsync(urgent?1600:i==0?125:500);break;}
            catch(TimeoutException){
                if(urgent)throw new TimeoutException("未能联系当前工作台，无法确认停止状态");
                if(i==0)Start(Path.Combine(Locations.AppDir,"HueLeaf.Community.MCP.exe"),"--broker").Dispose();
                if(i==15)throw new TimeoutException("本机引擎未响应，请检查工作目录");
            }
        }
        reader=new(pipe!,Utf8,false,65536,true);
        writer=new(pipe!,Utf8,65536,true){AutoFlush=true};
    }
    internal static string Operation(string op,object? args)
    {
        if(op!="mcp_call")return op;
        var name=args is JsonObject j?j["name"]?.ToString():args?.GetType().GetProperty("name")?.GetValue(args)?.ToString();
        return name!=null&&name.StartsWith("epd_",StringComparison.Ordinal)?name[4..]:"mcp_call";
    }
    public async Task<JsonNode> Call(string op,object? args=null)
    {
        ObjectDisposedException.ThrowIf(disposed,this);
        if(Operation(op,args)=="stop"){
            // Do not queue behind this client's own preflight or a stale workspace.
            using var instant=new Session();
            return await instant.Exchange(op,args,null,true).ConfigureAwait(false);
        }
        return await Exchange(op,args,Volatile.Read(ref workspace),false).ConfigureAwait(false);
    }
    async Task<JsonNode> Exchange(string op,object? args,string? token,bool urgent)
    {
        await gate.WaitAsync().ConfigureAwait(false);
        try {
            ObjectDisposedException.ThrowIf(disposed,this);
            if(pipe?.IsConnected!=true)await Connect(urgent).ConfigureAwait(false);
            await Transport.WriteRequest(writer!,++id,op,args??new{},token).ConfigureAwait(false);
            var line=await reader!.ReadLineAsync().ConfigureAwait(false)??throw new IOException("本机会话已结束，请重新读取工程");
            var res=JsonNode.Parse(line)!;
            if(res["id"]!.GetValue<long>()!=id)throw new IOException("响应编号不一致");
            if(res["ok"]?.GetValue<bool>()!=true)throw new InvalidOperationException(res["error"]?.ToString()??"请求失败");
            var value=res["result"]??new JsonObject();
            if(Operation(op,args)=="document"){
                var binding=value["workspaceToken"]?.GetValue<string>();
                if(string.IsNullOrEmpty(binding))throw new IOException("工作台版本不兼容，缺少工程标识");
                Volatile.Write(ref workspace,binding);
            }
            return value;
        }catch(Exception e) when(e is IOException or JsonException or TimeoutException){
            // Never repeat a command on an ambiguous response. Preserve the old document stamp.
            Reset();throw;
        }
        finally {gate.Release();}
    }
    void Reset(){pipe?.Dispose();pipe=null;reader=null;writer=null;}
    public void Dispose(){disposed=true;Reset();}
}
