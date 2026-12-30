using System.Text.Json;
using System.Text.Json.Nodes;
using HueLeaf.Lab;

try {
if(args.Contains("--broker")) return Broker.Run();
using var session=new Session();
using var stdin=new StreamReader(Console.OpenStandardInput(),Session.Utf8,true,65536,true);
using var stdout=new StreamWriter(Console.OpenStandardOutput(),Session.Utf8,65536,true);
using var writing=new SemaphoreSlim(1,1);
string[] protocols=["2024-11-05","2025-03-26","2025-06-18","2025-11-25"];
async Task Handle(string line)
{
    JsonNode? id=null;object output;
    try {
        var q=JsonNode.Parse(line)!.AsObject();
        if(!q.TryGetPropertyValue("id",out id))return;
        var param=q["params"]??new JsonObject();
        object? result=null;
        switch(q["method"]?.ToString()){
            case "initialize":
                var v=param["protocolVersion"]?.ToString();
                result=new {protocolVersion=protocols.Contains(v)?v:protocols[^1],capabilities=new {tools=new {listChanged=false}},serverInfo=new{name="hueleaf-epd-community",title="HueLeaf EPD Lab Community · Windows",version="2.0.0"}};break;
            case "ping":result=new {};break;
            case "tools/list":result=await session.Call("mcp_list");break;
            case "tools/call":
                try{
                    var val=await session.Call("mcp_call",new{name=param["name"]!.ToString(),arguments=param["arguments"]??new JsonObject()});
                    object Contents(JsonNode node)=>new{content=new[]{new{type="text",text=node.ToJsonString(Session.Options)}},isError=false};
                    var chunks=Transport.BinaryReply(val,meta=>JsonSerializer.Serialize(new{jsonrpc="2.0",id,result=Contents(meta)},Session.Options));
                    if(chunks is { } binary){
                        await writing.WaitAsync();
                        try {await Transport.WriteBinary(stdout,binary);}finally{writing.Release();}
                        return;
                    }
                    result=Contents(val);
                }catch(Exception e){result=new{content=new[]{new{type="text",text=e.Message}},isError=true};}
                break;
        }
        output=result!=null?new {jsonrpc="2.0",id,result}:new{jsonrpc="2.0",id,error=new{code=-32601,message="Unknown method"}};
    }catch(Exception e){output=new{jsonrpc="2.0",id,error=new{code=e is JsonException?-32700:-32603,message=e.Message}};}
    var reply=JsonSerializer.Serialize(output,Session.Options);
    await writing.WaitAsync();
    try{await stdout.WriteLineAsync(reply);await stdout.FlushAsync();}
    finally{writing.Release();}
}
// Keep reading JSON-RPC while Session serializes ordinary operations. A subsequent stop uses its own connection.
var running=new List<Task>();
while(await stdin.ReadLineAsync() is string line){
    for(int n=running.Count-1;n>=0;n--){
        if(!running[n].IsCompleted)continue;
        await running[n];
        running.RemoveAt(n);
    }
    running.Add(Handle(line));
}
await Task.WhenAll(running);
return 0;
} catch(Exception error) {
    try{Console.Error.WriteLine(error.Message);}catch(IOException){}
    return 1;
}
