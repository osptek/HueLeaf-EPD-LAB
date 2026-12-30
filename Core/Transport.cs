using System.Buffers;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace HueLeaf.Lab;

public static class Transport
{
    static readonly SearchValues<char> Base64=SearchValues.Create("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=");
    static object? Field(object? value,string name)=>value switch{
        JsonObject obj=>obj[name],
        IDictionary<string,object?> map=>map.TryGetValue(name,out var member)?member:null,
        _=>value?.GetType().GetProperty(name)?.GetValue(value)
    };
    static bool IsString(object? value,out string? str){
        str=value as string;
        return str!=null||(value is JsonValue v&&v.TryGetValue(out str)&&str!=null);
    }
    static string[] Keys(object value)=>value switch{
        JsonObject obj=>obj.Select(i=>i.Key).ToArray(),
        IDictionary<string,object?> map=>map.Keys.ToArray(),
        _=>value.GetType().GetProperties().Select(p=>p.Name).ToArray()
    };
    // Large binary responses must not pass through Utf8JsonWriter as a single token.
    // Serialize the enclosing object exactly once and splice only validated base64.
    public static (string Prefix,string Payload,string Suffix)? BinaryReply(JsonNode result,Func<JsonObject,string> envelope)
    {
        if(result is not JsonObject obj || obj["data"] is not JsonValue val ||
           !val.TryGetValue<string>(out var raw)||raw.Length<=65536)return null;
        if(raw.AsSpan().ContainsAnyExcept(Base64))throw new InvalidDataException("二进制结果不是标准 Base64");
        var meta=new JsonObject();
        string label="__HL_BINARY_"+Guid.NewGuid().ToString("N")+"__";
        foreach(var pair in obj)meta[pair.Key]=pair.Key=="data"?JsonValue.Create(label):pair.Value?.DeepClone();
        var json=envelope(meta);
        int a=json.IndexOf(label,StringComparison.Ordinal);
        if(a<0)throw new InvalidDataException("二进制响应封装失败");
        return (json[..a],raw,json[(a+label.Length)..]);
    }
    public static async Task WriteBinary(StreamWriter writer,(string Prefix,string Payload,string Suffix) body)
    {
        await writer.WriteAsync(body.Prefix).ConfigureAwait(false);
        for(int p=0;p<body.Payload.Length;p+=65536)
            await writer.WriteAsync(body.Payload.AsMemory(p,Math.Min(65536,body.Payload.Length-p))).ConfigureAwait(false);
        await writer.WriteLineAsync(body.Suffix).ConfigureAwait(false);
        await writer.FlushAsync().ConfigureAwait(false);
    }
    public static async Task WriteRequest(StreamWriter writer,long id,string op,object args,string? workspace=null)
    {
        // Use a streaming string for large uploads. 128 MiB becomes 178,956,972 ASCII
        // characters, beyond the largest UTF-16 token supported by Utf8JsonWriter.
        if(Session.Operation(op,args)=="upload"){
            bool mcp=op=="mcp_call";
            var data=mcp?Field(args,"arguments"):args;
            if(data!=null && IsString(Field(data,"data"), out var payload) && payload!.Length>65536){
                if(payload.Length>4*((128*1024*1024+2)/3) || payload.AsSpan().ContainsAnyExcept(Base64))
                    throw new InvalidDataException("请提供不超过 128 MiB 的标准 Base64 素材");
                if(!IsString(Field(data,"ext"),out var ext)||ext!.Length>16||Keys(data).Except(["data","ext"]).Any()
                    || mcp&&Keys(args).Except(["name","arguments"]).Any())
                    throw new InvalidDataException("素材上传参数无效");
                var prefix="{\"id\":"+id+",\"op\":"+JsonSerializer.Serialize(op)+",\"workspace\":"+JsonSerializer.Serialize(workspace)+
                    ",\"args\":"+(mcp?"{\"name\":\"epd_upload\",\"arguments\":":"")+"{\"ext\":"+JsonSerializer.Serialize(ext)+",\"data\":\"";
                await writer.WriteAsync(prefix).ConfigureAwait(false);
                await writer.WriteAsync(payload).ConfigureAwait(false);
                await writer.WriteLineAsync(mcp?"\"}}}":"\"}}").ConfigureAwait(false);
            }else await writer.WriteLineAsync(JsonSerializer.Serialize(new{id,op,args,workspace},Session.Options)).ConfigureAwait(false);
        }else await writer.WriteLineAsync(JsonSerializer.Serialize(new{id,op,args,workspace},Session.Options)).ConfigureAwait(false);
        await writer.FlushAsync().ConfigureAwait(false);
    }
}
