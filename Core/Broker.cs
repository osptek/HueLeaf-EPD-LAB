using System.IO.Pipes;
using System.Diagnostics;
using System.Text.Json.Nodes;
using System.Text.Json;
using System.Collections.Concurrent;

namespace HueLeaf.Lab;

sealed class Engine
{
    Process? proc;
    long request;
    readonly Queue<string> errors=new();
    readonly SemaphoreSlim input=new(1,1);
    readonly ConcurrentDictionary<long,TaskCompletionSource<JsonNode>> pending=new();
    Task? pump;
    volatile bool ended,closing;
    public bool Alive{
        get{try{return proc is {HasExited:false}&&!ended;}catch(InvalidOperationException){return false;}}
    }
    public void Launch(Locations dirs)
    {
        var root=Path.Combine(Locations.AppDir,"Engine");
        var local=Path.Combine(root,"python","python.exe");
        var dev=Path.Combine(root,"python.path");
        var python=File.Exists(local)?local:Environment.GetEnvironmentVariable("HUELEAF_CE_PYTHON")
            ?? (File.Exists(dev)?File.ReadAllText(dev).Trim():"");
        if(!Path.IsPathFullyQualified(python)||!File.Exists(python))
            throw new FileNotFoundException("未找到 Python。请运行 tools/build.py 或指定 HUELEAF_CE_PYTHON。");
        var psi=new ProcessStartInfo(python){
            WorkingDirectory=root,RedirectStandardOutput=true,RedirectStandardError=true,RedirectStandardInput=true,
            StandardOutputEncoding=Session.Utf8,StandardInputEncoding=Session.Utf8,StandardErrorEncoding=Session.Utf8,
            CreateNoWindow=true,UseShellExecute=false};
        foreach(string a in new[]{"-I","-B","-X","utf8",Path.Combine(root,"bridge.py"),"--data",dirs.Archive,"--results",dirs.Results})psi.ArgumentList.Add(a);
        psi.Environment["PYTHONDONTWRITEBYTECODE"]="1";
        psi.Environment["OPENBLAS_NUM_THREADS"]="1";
        psi.Environment["OMP_NUM_THREADS"]="1";
        proc=Process.Start(psi)??throw new IOException("引擎启动失败");
        proc.ErrorDataReceived+=(_,e)=>{if(e.Data!=null)lock(errors){errors.Enqueue(e.Data);while(errors.Count>10)errors.Dequeue();}};
        proc.BeginErrorReadLine();
        pump=ReadReplies(proc);
    }
    async Task ReadReplies(Process process)
    {
        Exception? failure=null;
        try{
            while(await process.StandardOutput.ReadLineAsync().ConfigureAwait(false) is string line){
                var res=JsonNode.Parse(line)!.AsObject();
                if(res["id"] is not JsonValue id||!id.TryGetValue<long>(out var n)||!pending.TryRemove(n,out var waiter))
                    throw new IOException("引擎响应编号不匹配");
                waiter.TrySetResult(res);
            }
        }catch(Exception ex){failure=ex;}
        finally{
            ended=true;
            string extra;
            lock(errors)extra=string.Join("\n",errors);
            var why=new IOException("引擎通信已结束，未自动重发。"+extra,failure);
            foreach(var id in pending.Keys)if(pending.TryRemove(id,out var q))q.TrySetException(why);
            try{process.StandardInput.Close();}catch(Exception){/* Already disconnected. */}
        }
    }
    public async Task<JsonNode> Query(string op, object args)
    {
        var id=Interlocked.Increment(ref request);
        var waiter=new TaskCompletionSource<JsonNode>(TaskCreationOptions.RunContinuationsAsynchronously);
        // Only the write must be serialized. A stop can complete before the request it interrupts.
        await input.WaitAsync().ConfigureAwait(false);
        try{
            if(!Alive||closing)throw new IOException("引擎已停止");
            if(op=="shutdown")closing=true;
            pending[id]=waiter;
            if(ended)throw new IOException("工作进程已关闭");
            await Transport.WriteRequest(proc!.StandardInput,id,op,args).ConfigureAwait(false);
        }catch{
            pending.TryRemove(id,out _);
            if(op=="shutdown")closing=false;
            throw;
        }finally{input.Release();}
        var res=await waiter.Task.ConfigureAwait(false);
        if(op=="shutdown"&&res["ok"]?.GetValue<bool>()!=true)closing=false;
        if(res["ok"]?.GetValue<bool>()!=true)throw new InvalidOperationException(res["error"]?.ToString()??"调用失败");
        return res["result"]??new JsonObject();
    }
    public async Task Close()
    {
        if(Alive)await Query("shutdown",new{});
        if(proc!=null){
            await proc.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(12));
            if(pump!=null)await pump;
            proc.Dispose();proc=null;
        }
    }
}
public sealed class Broker
{
    readonly SemaphoreSlim gate=new(1,1);
    volatile Engine engine=new();
    Locations dirs=Locations.Read();
    int clients;
    long last=Environment.TickCount64, generation=DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
    string workspace=Guid.NewGuid().ToString("N");
    long nextClient,deviceOwner,cameraOwner;
    public static int Run()
    {
        using var one=new Mutex(true,@"Local\"+Session.Key,out bool created);
        if(!created)return 0;
        try {new Broker().Serve().GetAwaiter().GetResult();return 0;}
        finally {one.ReleaseMutex();}
    }
    async Task Serve()
    {
        while(true){
            var ch=new NamedPipeServerStream(Session.Key,PipeDirection.InOut,NamedPipeServerStream.MaxAllowedServerInstances,
                PipeTransmissionMode.Byte,PipeOptions.Asynchronous|PipeOptions.CurrentUserOnly);
            using var cts=new CancellationTokenSource();
            var wait=ch.WaitForConnectionAsync(cts.Token);
            while(!wait.IsCompleted){
                if(await Task.WhenAny(wait,Task.Delay(1200))==wait)break;
                if(Volatile.Read(ref clients)==0&&Environment.TickCount64-Interlocked.Read(ref last)>6000){
                    try {
                        await gate.WaitAsync();
                        if(engine.Alive&&await Busy())continue;
                        if(wait.IsCompleted||clients!=0)break;
                        await engine.Close();
                        if(wait.IsCompleted)break;
                        cts.Cancel();ch.Dispose();return;
                    }catch(Exception){Interlocked.Exchange(ref last,Environment.TickCount64);}
                    finally{gate.Release();}
                }
            }
            await wait;
            Interlocked.Increment(ref clients);
            _=Task.Run(()=>Client(ch));
        }
    }
    async Task Client(NamedPipeServerStream ch)
    {
        long client=Interlocked.Increment(ref nextClient);
        string accepted=Volatile.Read(ref workspace);
        try{
            using var reader=new StreamReader(ch,Session.Utf8,false,65536,true);
            using var writer=new StreamWriter(ch,Session.Utf8,65536,true){AutoFlush=true};
            while(await reader.ReadLineAsync() is string line){
                string reply;long id=0;
                try {
                    var m=JsonNode.Parse(line)!;id=m["id"]!.GetValue<long>();
                    string op=m["op"]!.ToString();
                    var args=m["args"]?.AsObject()??new();
                    string key=Session.Operation(op,args);
                    JsonNode res;
                    if(key=="stop"){
                        // Only an explicit stop may bypass the ordinary queue. Never start a new engine to stop.
                        var target=engine;
                        if(!target.Alive)res=Session.Obj(new{requested=false});
                        else res=await target.Query(op,args).WaitAsync(TimeSpan.FromSeconds(10));
                    }else{
                        await gate.WaitAsync();
                        try {
                            var stamp=m["workspace"]?.GetValue<string>();
                            var read=key is "document" or "locations" or "storage" or "status" or "mcp_list";
                            var payload=op=="mcp_call"?args["arguments"]?.AsObject()??new():args;
                            // Reading paths/status cannot make an earlier document current. Check again here, atomically with revision dispatch.
                            bool versioned=key is "save" or "patch" or "restore" or "run" or "load_run" or "open_record" or "matrix" or "solver_apply" or "palette_set" or "reconcile"
                                or "model_import" or "model_select" or "model_remove" or "model_train"
                                ||key=="sweep"&&payload["apply"]?.GetValue<bool>()==true
                                ||key=="plan"&&payload["serial"]!=null;
                            if(!read&&(accepted!=workspace||stamp!=null&&stamp!=workspace||versioned&&stamp!=workspace))
                                throw new InvalidOperationException("目录已更换或尚未读取工程，请先重新读取 document / epd_document");
                            res=await Dispatch(op,args);
                            if(key=="document"){
                                res["workspaceToken"]=workspace;
                                res["storageGeneration"]=generation;
                                accepted=workspace;
                            }
                            TakeLease(client,key,payload);
                        }finally{gate.Release();}
                    }
                    var chunks=Transport.BinaryReply(res,meta=>JsonSerializer.Serialize(new{id,ok=true,result=meta},Session.Options));
                    if(chunks is { } binary){await Transport.WriteBinary(writer,binary);continue;}
                    reply=JsonSerializer.Serialize(new{id,ok=true,result=res},Session.Options);
                } catch(Exception e){reply=JsonSerializer.Serialize(new{id,ok=false,error=e.Message},Session.Options);}
                await writer.WriteLineAsync(reply);
            }
        }catch(IOException){}finally{
            ch.Dispose();
            if(Interlocked.Read(ref deviceOwner)==client||Interlocked.Read(ref cameraOwner)==client)
                _=ReleaseLease(client);
            Interlocked.Exchange(ref last,Environment.TickCount64);
            Interlocked.Decrement(ref clients);
        }
    }
    void TakeLease(long client,string key,JsonObject args)
    {
        if(key=="connect")deviceOwner=client;
        if(key=="disconnect")deviceOwner=0;
        if(key=="camera"){
            switch(args["action"]?.ToString()){
                case "open":case "preview":case "capture":case "zoom":cameraOwner=client;break;
                case "close":cameraOwner=0;break;
            }
        }
    }
    async Task ReleaseLease(long client)
    {
        // An unrelated MCP tools/list connection must not keep a disconnected owner's hardware open.
        while(true){
            await gate.WaitAsync();
            try{
                if(deviceOwner!=client&&cameraOwner!=client)return;
                if(!engine.Alive){deviceOwner=cameraOwner=0;return;}
                var st=await engine.Query("status",new{});
                if(st["active"]?.GetValue<bool>()!=true&&st["cameraBusy"]?.GetValue<bool>()!=true){
                    if(deviceOwner==client){
                        if(st["device"]!=null)await engine.Query("disconnect",new{});
                        deviceOwner=0;
                    }
                    if(cameraOwner==client){
                        await engine.Query("camera",new{action="close"});
                        cameraOwner=0;
                    }
                    return;
                }
            }catch(Exception){ /* Recheck the old lease before any retry. Never touch another owner's new session. */ }
            finally{gate.Release();}
            await Task.Delay(300);
        }
    }
    async Task<JsonNode> Call(string op,object a)
    {
        if(!engine.Alive){
            await engine.Close();
            engine=new Engine();
            deviceOwner=cameraOwner=0;
            engine.Launch(dirs);
        }
        return await engine.Query(op,a);
    }
    async Task<bool> Busy()
    {
        if(!engine.Alive)return false;
        var st=await Call("status",new{});
        if(st["active"]?.GetValue<bool>()==true||st["preparing"]?.GetValue<bool>()==true||st["cameraBusy"]?.GetValue<bool>()==true)return true;
        return false;
    }
    async Task<JsonNode> Change(JsonObject arg)
    {
        if(arg["confirm"]?.GetValue<bool>()!=true)throw new InvalidOperationException("需要确认切换目录");
        var next=new Locations(arg["results"]?.ToString()??dirs.Results,arg["archive"]?.ToString()??dirs.Archive).Checked();
        if(next==dirs)return Paths();
        if(await Busy()||(await Call("status",new{}))["device"]!=null)
            throw new InvalidOperationException("请先结束任务并断开设备");
        if(!string.Equals(next.Archive,dirs.Archive,StringComparison.OrdinalIgnoreCase)){
            var waiting=await Call("pending",new{});
            if(waiting["items"] is not JsonArray items || items.Count>0)
                throw new InvalidOperationException("有待核验回执，请先在“设备”中核对。");
        }
        var original=dirs;
        await engine.Close();
        try {
            engine=new Engine();engine.Launch(next);
            await engine.Query("document",new{});
            next.Save();dirs=next;generation++;workspace=Guid.NewGuid().ToString("N");
            deviceOwner=cameraOwner=0;
            return Paths();
        }catch{
            try{await engine.Close();}catch{}
            dirs=original;engine=new Engine();throw;
        }
    }
    JsonNode Paths()=>Session.Obj(new{results=dirs.Results,archive=dirs.Archive,generation});
    static readonly string[] Extensions=[".png",".jpg",".jpeg",".webp",".bmp",".gif",".apng",".mp4",".m4v",".avi",".mov",".mkv",".webm",".json",".txt",".md",".zip",".bin",".csv",".dw1",".dw2",".pdf"];
    public static IEnumerable<FileInfo> Files(string path)=>new DirectoryInfo(path).EnumerateFiles()
        .Where(f=>(f.Attributes&FileAttributes.ReparsePoint)==0&&Extensions.Contains(f.Extension.ToLowerInvariant())).OrderByDescending(f=>f.LastWriteTimeUtc);
    async Task<JsonNode> Export(JsonObject a)
    {
        var k=a["kind"]!.ToString();
        var f=await Call("download",new{kind=k});
        var name=Path.GetFileName(f["name"]!.ToString());
        if(!Extensions.Contains(Path.GetExtension(name).ToLowerInvariant()))throw new IOException("文件类型不受支持");
        Directory.CreateDirectory(dirs.Results);
        var dest=Path.Combine(dirs.Results,DateTime.Now.ToString("yyyyMMdd-HHmmss-fff")+"-"+name);
        var bytes=Convert.FromBase64String(f["data"]!.ToString());
        using(var stream=new FileStream(dest,FileMode.CreateNew))await stream.WriteAsync(bytes);
        return Session.Obj(new{file=dest,length=bytes.Length});
    }
    static object Tool(string name,string description,bool read,object props,string[]? required=null)
        =>new{name,description,inputSchema=new{type="object",properties=props,required=required??Array.Empty<string>(),additionalProperties=false},annotations=new{readOnlyHint=read,openWorldHint=false}};
    async Task<JsonNode> Dispatch(string op,JsonObject a)
    {
        if(op=="mcp_list"){
            var list=await Call(op,a);var tools=list["tools"]!.AsArray();
            var str=new{type="string"};
            tools.Add(Session.Obj(Tool("epd_storage","当前成果与归档目录。",true,new{})));
            tools.Add(Session.Obj(Tool("epd_set_storage","指定成果或历史归档绝对目录。用户确认后传 confirm=true，不迁移旧文件。",false,new{results=str,archive=str,confirm=new{type="boolean"}},["confirm"])));
            tools.Add(Session.Obj(Tool("epd_results","浏览成果目录。",true,new{offset=new{type="integer"},limit=new{type="integer"}})));
            tools.Add(Session.Obj(Tool("epd_export_result","将 groups、advanced、movie、image-令牌或运行 ID 导出至成果目录。",false,new{kind=str},["kind"])));
            return list;
        }
        if(op=="mcp_call"){
            var arg=a["arguments"]?.AsObject()??new();
            switch(a["name"]?.ToString()){
                case "epd_storage":return Paths();
                case "epd_set_storage":return await Change(arg);
                case "epd_results":await Call("status",new{});return ListFiles(arg);
                case "epd_export_result":return await Export(arg);
            }
        }
        switch(op){
            case "set_locations":return await Change(a);
            case "locations":return Paths();
            case "files":await Call("status",new{});return ListFiles(a);
            case "publish":return await Export(a);
        }
        var res=await Call(op,a);
        if(op=="status")res["storageGeneration"]=generation;
        return res;
    }
    JsonNode ListFiles(JsonObject a)
    {
        Directory.CreateDirectory(dirs.Results);
        var items=Files(dirs.Results).Skip(Math.Max(0,a["offset"]?.GetValue<int>()??0)).Take(Math.Clamp(a["limit"]?.GetValue<int>()??100,1,500))
            .Select(f=>new{file=f.Name,bytes=f.Length,modified=f.LastWriteTime}).ToArray();
        return Session.Obj(new{dir=dirs.Results,items});
    }
}
