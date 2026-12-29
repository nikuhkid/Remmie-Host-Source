using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

internal static class Wire {
    internal static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 32768, RecursionLimit = 12 };
    internal static string Root { get { return AppDomain.CurrentDomain.BaseDirectory; } }
    internal static string Data { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "RemmieHost"); } }
    internal static Dictionary<string,object> ReadJson(string path) {
        try { lock(Json) return Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(path)); }
        catch { return new Dictionary<string,object>(); }
    }
    internal static string Serialize(object value) { lock(Json) return Json.Serialize(value); }
    internal static void Save(string path, object value) {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        string temporary = path + "." + Process.GetCurrentProcess().Id + ".tmp";
        File.WriteAllText(temporary, Serialize(value), new UTF8Encoding(false));
        if(File.Exists(path)) File.Replace(temporary,path,null); else File.Move(temporary,path);
    }
    internal static bool Desired { get { object value; var d=ReadJson(Path.Combine(Data,"app.local","desired.local.json"));return d.TryGetValue("sharing",out value) && value is bool && (bool)value; } }
    internal static void Intent(bool sharing) { Save(Path.Combine(Data,"app.local","desired.local.json"),new { sharing=sharing }); }
    internal static string Quote(string s) { if(s.Contains("\""))throw new ArgumentException("Invalid path");return "\""+s+new String('\\',s.Length-s.TrimEnd('\\').Length)+"\""; }
    internal static Dictionary<string,object> Request(Stream stream) {
        var reader=new BinaryReader(stream,Encoding.UTF8,true);int size=reader.ReadInt32();
        if(size<2 || size>16384)throw new InvalidDataException("Request too large");
        byte[] bytes=reader.ReadBytes(size);if(bytes.Length!=size)throw new EndOfStreamException();
        lock(Json) return Json.Deserialize<Dictionary<string,object>>(Encoding.UTF8.GetString(bytes));
    }
    internal static void Reply(Stream stream,object value,byte[] payload=null) {
        byte[] bytes=Encoding.UTF8.GetBytes(Serialize(value));var writer=new BinaryWriter(stream,Encoding.UTF8,true);
        writer.Write(bytes.Length);writer.Write(bytes);writer.Write(payload==null?0:payload.Length);if(payload!=null)writer.Write(payload);writer.Flush();
    }
    internal static PipeSecurity Security(bool transport) {
        var security=new PipeSecurity();security.SetAccessRuleProtection(true,false);
        var ids=new List<SecurityIdentifier> { new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null),new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null) };
        var config=ReadJson(Path.Combine(Root,"service.json"));object owner;
        if(config.TryGetValue("owner_sid",out owner))ids.Add(new SecurityIdentifier((string)owner));
        else ids.Add(WindowsIdentity.GetCurrent().User);
        if(transport) {
            try { ids.Add((SecurityIdentifier)new NTAccount("NT SERVICE","RemmieTransport").Translate(typeof(SecurityIdentifier))); }
            catch(IdentityNotMappedException) { }
        }
        foreach(var id in ids)security.AddAccessRule(new PipeAccessRule(id,
            id.Equals(WindowsIdentity.GetCurrent().User)||id.IsWellKnown(WellKnownSidType.LocalSystemSid)||id.IsWellKnown(WellKnownSidType.BuiltinAdministratorsSid)?PipeAccessRights.FullControl:PipeAccessRights.ReadWrite,AccessControlType.Allow));
        return security;
    }
    internal static NamedPipeServerStream Pipe(string name,bool transport) {
        return new NamedPipeServerStream(name,PipeDirection.InOut,16,PipeTransmissionMode.Byte,PipeOptions.None,65536,65536,Security(transport));
    }
    internal static void Log(string message) {
        try { Directory.CreateDirectory(Data);File.AppendAllText(Path.Combine(Data,"service.log"),DateTime.UtcNow.ToString("o")+" "+message+Environment.NewLine); } catch { }
    }
}

internal static class Native {
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)] internal struct Startup {
        internal int cb;internal string reserved,desktop,title;internal int x,y,w,h,cx,cy,fill,flags;internal short show,cbReserved;internal IntPtr reservedBytes,input,output,error;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct ProcessInfo { internal IntPtr process,thread;internal int pid,tid; }
    [DllImport("kernel32.dll")] internal static extern uint WTSGetActiveConsoleSessionId();
    [DllImport("wtsapi32.dll",SetLastError=true)] internal static extern bool WTSQueryUserToken(uint session,out IntPtr token);
    [DllImport("advapi32.dll",SetLastError=true)] internal static extern bool OpenProcessToken(IntPtr process,uint access,out IntPtr token);
    [DllImport("advapi32.dll",SetLastError=true)] internal static extern bool DuplicateTokenEx(IntPtr token,uint access,IntPtr attributes,int level,int type,out IntPtr result);
    [DllImport("advapi32.dll",SetLastError=true)] internal static extern bool SetTokenInformation(IntPtr token,int kind,ref uint value,int size);
    [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] internal static extern bool CreateProcessAsUser(IntPtr token,string app,StringBuilder args,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string cwd,ref Startup startup,out ProcessInfo info);
    [DllImport("userenv.dll",SetLastError=true)] internal static extern bool CreateEnvironmentBlock(out IntPtr block,IntPtr token,bool inherit);
    [DllImport("userenv.dll")] internal static extern bool DestroyEnvironmentBlock(IntPtr block);
    [DllImport("kernel32.dll")] internal static extern bool CloseHandle(IntPtr handle);
    [DllImport("advapi32.dll",SetLastError=true)] internal static extern bool ImpersonateLoggedOnUser(IntPtr token);
    [DllImport("advapi32.dll")] internal static extern bool RevertToSelf();
    [DllImport("sas.dll")] internal static extern void SendSAS(bool asUser);
    [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)]internal static extern IntPtr OpenSCManager(string machine,string database,uint access);
    [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)]internal static extern IntPtr OpenService(IntPtr manager,string name,uint access);
    [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)]internal static extern bool ChangeServiceConfig(IntPtr service,uint type,uint start,uint error,string binary,string group,IntPtr tag,string dependencies,string account,string password,string display);
    [DllImport("advapi32.dll")]internal static extern bool CloseServiceHandle(IntPtr handle);
    internal static void Boot(bool enabled){
        IntPtr manager=OpenSCManager(null,null,1);if(manager==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();
        try{IntPtr service=OpenService(manager,"RemmieDesktopBroker",2);if(service==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();
            try{if(!ChangeServiceConfig(service,0xffffffff,enabled?2U:3U,0xffffffff,null,null,IntPtr.Zero,null,null,null,null))throw new System.ComponentModel.Win32Exception();}finally{CloseServiceHandle(service);}}
        finally{CloseServiceHandle(manager);}
    }
    internal static Process Spawn(IntPtr token,string executable,string args,bool desktop) {
        IntPtr environment=IntPtr.Zero;ProcessInfo info;var startup=new Startup();startup.cb=Marshal.SizeOf(startup);startup.desktop=desktop?"winsta0\\default":null;
        if(!CreateEnvironmentBlock(out environment,token,false))throw new System.ComponentModel.Win32Exception();
        try {
            if(!CreateProcessAsUser(token,executable,new StringBuilder(Wire.Quote(executable)+" "+args),IntPtr.Zero,IntPtr.Zero,false,0x08000400,environment,Wire.Root,ref startup,out info))throw new System.ComponentModel.Win32Exception();
            CloseHandle(info.thread);CloseHandle(info.process);return Process.GetProcessById(info.pid);
        } finally { DestroyEnvironmentBlock(environment); }
    }
    internal static IntPtr SystemToken(uint session) {
        IntPtr current,copy;
        if(!OpenProcessToken(Process.GetCurrentProcess().Handle,0x0002|0x0008,out current))throw new System.ComponentModel.Win32Exception();
        try { if(!DuplicateTokenEx(current,0xF01FF,IntPtr.Zero,2,1,out copy))throw new System.ComponentModel.Win32Exception(); }
        finally { CloseHandle(current); }
        if(!SetTokenInformation(copy,12,ref session,4)){CloseHandle(copy);throw new System.ComponentModel.Win32Exception();}
        return copy;
    }
}

internal sealed class Broker : ServiceBase {
    private volatile bool ending,restart;
    private Process agent,userEntry;
    private uint active=0xffffffff;
    private string mode="idle",lastError="";
    private DateTime nextStart=DateTime.MinValue;
    private DateTime testSignInUntil=DateTime.MinValue;
    internal Broker(){ServiceName="RemmieDesktopBroker";CanHandleSessionChangeEvent=true;CanShutdown=true;AutoLog=false;}
    protected override void OnStart(string[] args) { new Thread(Loop){IsBackground=true}.Start();new Thread(ControlLoop){IsBackground=true}.Start(); }
    protected override void OnStop(){RequestAdditionalTime(90000);ending=true;StopHost();StopAgent();}
    protected override void OnShutdown(){ending=true;StopHost();StopAgent();}
    protected override void OnSessionChange(SessionChangeDescription change){Wire.Log("Session event "+change.Reason);}
    private bool Alive(Process process){try{return process!=null&&!process.HasExited;}catch{return false;}}
    private void StopAgent(){if(Alive(agent)){try{
        using(var pipe=new NamedPipeClientStream(".","RemmieDesktop-"+active,PipeDirection.InOut)){
            pipe.Connect(500);byte[] raw=Encoding.UTF8.GetBytes("{\"op\":\"release\"}");var writer=new BinaryWriter(pipe);writer.Write(raw.Length);writer.Write(raw);writer.Flush();Wire.Request(pipe);new BinaryReader(pipe).ReadInt32();
        }
    }catch{}try{agent.Kill();agent.WaitForExit(3000);}catch{}}agent=null;active=0xffffffff;}
    private ServiceController Transport(){return new ServiceController("RemmieTransport");}
    private void StopHost(){
        try {
            string state=Path.Combine(Wire.Data,"recovery.local");Directory.CreateDirectory(state);Wire.Save(Path.Combine(state,"stop.request"),new {});
            DateTime deadline=DateTime.UtcNow.AddSeconds(40);
            while(HostAlive()&&DateTime.UtcNow<deadline)Thread.Sleep(250);
            using(var service=Transport()){service.Refresh();if(service.Status!=ServiceControllerStatus.Stopped){service.Stop();service.WaitForStatus(ServiceControllerStatus.Stopped,TimeSpan.FromSeconds(45));}}
            if(Alive(userEntry)){if(!userEntry.WaitForExit(5000))userEntry.Kill();}userEntry=null;
        }catch(Exception error){Wire.Log("Stop: "+error.GetType().Name);}
        mode="idle";
    }
    private bool HostAlive(){
        try{
            var state=Wire.ReadJson(Path.Combine(Wire.Data,"recovery.local","status.local.json"));object identity;
            if(!state.TryGetValue("supervisor",out identity))return false;
            var owner=(Dictionary<string,object>)identity;var process=Process.GetProcessById(Convert.ToInt32(owner["pid"]));
            return !process.HasExited&&process.StartTime.ToUniversalTime().ToFileTimeUtc()==Convert.ToInt64(owner["created"]);
        }catch{return false;}
    }
    private void Loop(){
        while(!ending){
            try{
                if(!Wire.Desired){if(mode!="idle"||HostAlive())StopHost();if(Alive(agent))StopAgent();Thread.Sleep(500);continue;}
                uint console=Native.WTSGetActiveConsoleSessionId();if(console==0xffffffff){Thread.Sleep(1000);continue;}
                if(active!=console||!Alive(agent)){
                    if(mode!="idle")StopHost();StopAgent();IntPtr token=Native.SystemToken(console);
                    try{agent=Native.Spawn(token,Path.Combine(Wire.Root,"RemmieServices.exe"),"--agent "+console,true);active=console;}
                    finally{Native.CloseHandle(token);}
                }
                IntPtr user;bool logged=Native.WTSQueryUserToken(console,out user);string wanted=logged?"user":"sign-in";
                if(logged&&DateTime.UtcNow<testSignInUntil){Native.CloseHandle(user);user=IntPtr.Zero;logged=false;wanted="sign-in";}
                try{
                    if(restart||mode!="idle"&&mode!=wanted){restart=false;StopHost();nextStart=DateTime.UtcNow.AddSeconds(20);}
                    if(mode=="idle"&&DateTime.UtcNow>=nextStart){
                        if(logged){userEntry=Native.Spawn(user,Path.Combine(Wire.Root,"runtime","python.exe"),"-B -m remmie.service_entry --state-root "+Wire.Quote(Wire.Data)+" --session "+console,true);}
                        else{using(var service=Transport()){service.Refresh();if(service.Status==ServiceControllerStatus.Stopped)service.Start();}}
                        mode=wanted;lastError="";Wire.Log("Host mode "+mode+", console "+console);
                    }else if(mode=="user"&&!Alive(userEntry)){mode="idle";nextStart=DateTime.UtcNow.AddSeconds(20);}
                    else if(mode=="sign-in"){using(var service=Transport()){service.Refresh();if(service.Status==ServiceControllerStatus.Stopped){mode="idle";nextStart=DateTime.UtcNow.AddSeconds(20);}}}
                }finally{if(user!=IntPtr.Zero)Native.CloseHandle(user);}
            }catch(Exception error){lastError=error.GetType().Name+": "+error.Message;Wire.Log(lastError);Thread.Sleep(2000);}
            Thread.Sleep(500);
        }
    }
    private void ControlLoop(){while(!ending){try{var pipe=Wire.Pipe("RemmieHostControl",true);pipe.WaitForConnection();ThreadPool.QueueUserWorkItem(_=>{
        using(pipe){try{
            var request=Wire.Request(pipe);string op=(string)request["op"];
            if(op=="start")Wire.Intent(true);
            else if(op=="stop")Wire.Intent(false);
            else if(op=="restart"){if(!Wire.Desired)throw new InvalidOperationException("Start sharing first");restart=true;}
            else if(op=="boot-on"||op=="boot-off")Native.Boot(op=="boot-on");
            else if(op=="test-sign-in"){testSignInUntil=DateTime.UtcNow.AddMinutes(3);restart=true;}
            else if(op=="normal"){testSignInUntil=DateTime.MinValue;restart=true;}
            else if(op=="sas"){
                if(Convert.ToInt32(Microsoft.Win32.Registry.GetValue("HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System","SoftwareSASGeneration",0))%2!=1)throw new InvalidOperationException("Windows policy does not permit service-generated Ctrl+Alt+Del");
                IntPtr token=Native.SystemToken(Native.WTSGetActiveConsoleSessionId());
                try{if(!Native.ImpersonateLoggedOnUser(token))throw new System.ComponentModel.Win32Exception();try{Native.SendSAS(false);}finally{Native.RevertToSelf();}}finally{Native.CloseHandle(token);}
            }else if(op!="status")throw new InvalidDataException("Unsupported control command");
            Wire.Reply(pipe,new {ok=true,service="running",mode=mode,host_alive=HostAlive(),desired=Wire.Desired,session=active,agent=Alive(agent),last_error=lastError,
                boot_enabled=Convert.ToInt32(Microsoft.Win32.Registry.GetValue("HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\RemmieDesktopBroker","Start",3))==2,
                secure_attention=Convert.ToInt32(Microsoft.Win32.Registry.GetValue("HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System","SoftwareSASGeneration",0))%2==1});
        }catch(Exception error){try{Wire.Reply(pipe,new {ok=false,error=error.Message});}catch{}}
    }});}catch(Exception error){if(!ending){Wire.Log("Control pipe: "+error.GetType().Name);Thread.Sleep(500);}}}}
}

internal sealed class TransportService : ServiceBase {
    private Process entry;
    internal TransportService(){ServiceName="RemmieTransport";CanShutdown=true;AutoLog=false;}
    protected override void OnStart(string[] args){
        uint session=Native.WTSGetActiveConsoleSessionId();
        entry=Process.Start(new ProcessStartInfo(Path.Combine(Wire.Root,"runtime","python.exe"),"-B -m remmie.service_entry --state-root "+Wire.Quote(Wire.Data)+" --session "+session+" --prelogin") {WorkingDirectory=Wire.Root,UseShellExecute=false,CreateNoWindow=true});
        new Thread(()=>{entry.WaitForExit();Stop();}){IsBackground=true}.Start();
    }
    protected override void OnStop(){
        RequestAdditionalTime(60000);
        Wire.Save(Path.Combine(Wire.Data,"recovery.local","stop.request"),new {});
        if(entry!=null&&!entry.HasExited&&!entry.WaitForExit(45000))entry.Kill();
    }
    protected override void OnShutdown(){OnStop();}
}

internal static partial class DesktopAgent {
    [StructLayout(LayoutKind.Sequential)] private struct Rect{internal int left,top,right,bottom;}
    [StructLayout(LayoutKind.Sequential)]private struct Point{internal int x,y;}
    [StructLayout(LayoutKind.Sequential)]private struct CursorInfo{internal int size;internal uint flags;internal IntPtr cursor;internal Point position;}
    [StructLayout(LayoutKind.Sequential)]private struct IconInfo{internal bool icon;internal uint hotspotX,hotspotY;internal IntPtr mask,color;}
    [StructLayout(LayoutKind.Sequential)] private struct BitmapInfo{internal uint size;internal int width,height;internal ushort planes,bits;internal uint compression,imageSize;internal int x,y;internal uint used,important;}
    [StructLayout(LayoutKind.Sequential)] private struct Mouse{internal int x,y;internal uint data,flags,time;internal UIntPtr extra;}
    [StructLayout(LayoutKind.Sequential)] private struct Key{internal ushort vk,scan;internal uint flags,time;internal UIntPtr extra;}
    [StructLayout(LayoutKind.Explicit)] private struct Union{[FieldOffset(0)]internal Mouse mouse;[FieldOffset(0)]internal Key key;}
    [StructLayout(LayoutKind.Sequential)] private struct Input{internal uint type;internal Union data;}
    private delegate bool MonitorCallback(IntPtr monitor,IntPtr dc,ref Rect rect,IntPtr data);
    [DllImport("user32.dll",SetLastError=true)]private static extern IntPtr OpenInputDesktop(uint flags,bool inherit,uint access);
    [DllImport("kernel32.dll")]private static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")]private static extern IntPtr GetThreadDesktop(uint id);
    [DllImport("user32.dll",SetLastError=true)]private static extern bool SetThreadDesktop(IntPtr desktop);
    [DllImport("user32.dll")]private static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)]private static extern bool GetUserObjectInformation(IntPtr handle,int index,StringBuilder data,int size,out int needed);
    [DllImport("user32.dll")]private static extern bool EnumDisplayMonitors(IntPtr dc,IntPtr clip,MonitorCallback callback,IntPtr data);
    [DllImport("user32.dll")]private static extern IntPtr GetDC(IntPtr window);
    [DllImport("user32.dll")]private static extern int ReleaseDC(IntPtr window,IntPtr dc);
    [DllImport("user32.dll")]private static extern int GetSystemMetrics(int metric);
    [DllImport("user32.dll")]private static extern bool GetCursorPos(out Point point);
    [DllImport("user32.dll")]private static extern bool GetCursorInfo(ref CursorInfo info);
    [DllImport("user32.dll")]private static extern IntPtr CopyIcon(IntPtr icon);
    [DllImport("user32.dll")]private static extern bool DestroyIcon(IntPtr icon);
    [DllImport("user32.dll")]private static extern bool GetIconInfo(IntPtr icon,out IconInfo info);
    [DllImport("user32.dll")]private static extern bool DrawIconEx(IntPtr dc,int x,int y,IntPtr icon,int width,int height,uint step,IntPtr brush,uint flags);
    [DllImport("user32.dll")]private static extern short GetAsyncKeyState(int key);
    [DllImport("gdi32.dll")]private static extern IntPtr CreateCompatibleDC(IntPtr dc);
    [DllImport("gdi32.dll")]private static extern IntPtr CreateDIBSection(IntPtr dc,ref BitmapInfo info,uint usage,out IntPtr bits,IntPtr section,uint offset);
    [DllImport("gdi32.dll")]private static extern IntPtr SelectObject(IntPtr dc,IntPtr bitmap);
    [DllImport("gdi32.dll")]private static extern bool BitBlt(IntPtr target,int x,int y,int width,int height,IntPtr source,int left,int top,uint operation);
    [DllImport("gdi32.dll")]private static extern bool DeleteDC(IntPtr dc);
    [DllImport("gdi32.dll")]private static extern bool DeleteObject(IntPtr value);
    [DllImport("user32.dll",SetLastError=true)]private static extern uint SendInput(uint count,Input[] values,int size);
    private static readonly object InputLock=new object();
    private static void PaintCursor(IntPtr target,Rect rect){
        var cursor=new CursorInfo{size=Marshal.SizeOf(typeof(CursorInfo))};
        if(!GetCursorInfo(ref cursor)||(cursor.flags&1)==0)return;
        IntPtr copy=CopyIcon(cursor.cursor);if(copy==IntPtr.Zero)return;
        var info=new IconInfo();
        try{
            if(GetIconInfo(copy,out info))DrawIconEx(target,cursor.position.x-rect.left-(int)info.hotspotX,
                cursor.position.y-rect.top-(int)info.hotspotY,copy,0,0,0,IntPtr.Zero,3);
        }finally{if(info.mask!=IntPtr.Zero)DeleteObject(info.mask);if(info.color!=IntPtr.Zero)DeleteObject(info.color);DestroyIcon(copy);}
    }
    private static readonly Dictionary<int,Input> Held=new Dictionary<int,Input>();
    private static DateTime lastInput=DateTime.UtcNow;
    private static int Int(Dictionary<string,object> v,string key){return Convert.ToInt32(v[key]);}
    internal static int InputSize{get{return Marshal.SizeOf(typeof(Input));}}
    private static void Inject(Input input){if(SendInput(1,new[]{input},InputSize)!=1)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(),"SendInput failed; INPUT size "+InputSize);}
    private static Input[] TextInputs(string text,int erase,int[] keys){
        if(text==null||text.Length>64||erase<0||erase>32||keys==null||keys.Length>5)
            throw new InvalidDataException("Invalid bounded text edit");
        if((keys.Length>0&&(text.Length>0||erase>0))||(keys.Length==0&&text.Length==0&&erase==0))
            throw new InvalidDataException("Text and key chords must be separate nonempty edits");
        for(int i=0;i<text.Length;i++){
            char c=text[i];
            if(char.IsControl(c)&&c!='\r'&&c!='\n'&&c!='\t')throw new InvalidDataException("Invalid text control character");
            if(char.IsHighSurrogate(c)){
                if(i+1>=text.Length||!char.IsLowSurrogate(text[i+1]))throw new InvalidDataException("Invalid Unicode surrogate");
                i++;
            }else if(char.IsLowSurrogate(c))throw new InvalidDataException("Invalid Unicode surrogate");
        }
        var unique=new HashSet<int>();
        foreach(int scan in keys){
            if(!unique.Add(scan)||scan<=0||!((scan<=255)||(scan>=0xE001&&scan<=0xE0FF)))
                throw new InvalidDataException("Invalid text key chord");
        }
        var events=new List<Input>();
        Action<int,bool> key=(scan,down)=>{
            var value=new Input{type=1};
            value.data.key=new Key{scan=(ushort)(scan&255),flags=8U|(scan>255?1U:0U)|(down?0U:2U)};
            events.Add(value);
        };
        for(int i=0;i<erase;i++){key(0x0E,true);key(0x0E,false);}
        for(int i=0;i<text.Length;i++){
            char c=text[i];
            if(c=='\r'||c=='\n'||c=='\t'){
                int scan=c=='\t'?0x0F:0x1C;key(scan,true);key(scan,false);
                if(c=='\r'&&i+1<text.Length&&text[i+1]=='\n')i++;
            }else{
                var down=new Input{type=1};down.data.key=new Key{scan=c,flags=4};events.Add(down);
                down.data.key.flags=6;events.Add(down);
            }
        }
        foreach(int scan in keys)key(scan,true);
        for(int i=keys.Length-1;i>=0;i--)key(keys[i],false);
        return events.ToArray();
    }
    private static void InjectText(Input[] events){
        InjectText(events,values=>SendInput((uint)values.Length,values,InputSize));
    }
    private static void InjectText(Input[] events,Func<Input[],uint> send){
        uint accepted=send(events);
        if(accepted==(uint)events.Length)return;
        int error=Marshal.GetLastWin32Error();
        var pending=new Dictionary<int,Input>();
        for(int i=0;i<accepted;i++){
            var value=events[i];uint flags=value.data.key.flags;
            int id=value.data.key.scan+((flags&4)!=0?65536:0)+((flags&1)!=0?256:0);
            if((flags&2)!=0)pending.Remove(id);else pending[id]=value;
        }
        foreach(var entry in pending){
            var up=entry.Value;up.data.key.flags|=2;
            try{if(send(new[]{up})!=1)Held[entry.Key]=entry.Value;}catch{Held[entry.Key]=entry.Value;}
        }
        throw new System.ComponentModel.Win32Exception(error,"Text input accepted only "+accepted+" of "+events.Length+" events; not retried");
    }
    private static List<Rect> Monitors(){var result=new List<Rect>();EnumDisplayMonitors(IntPtr.Zero,IntPtr.Zero,delegate(IntPtr m,IntPtr d,ref Rect r,IntPtr p){result.Add(r);return true;},IntPtr.Zero);return result;}
    private static string Bind(out IntPtr desktop){
        desktop=OpenInputDesktop(0,false,0x0001|0x0008|0x0020|0x0080|0x0100);if(desktop==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();
        if(!SetThreadDesktop(desktop)){CloseDesktop(desktop);desktop=IntPtr.Zero;throw new System.ComponentModel.Win32Exception();}
        var name=new StringBuilder(256);int needed;GetUserObjectInformation(desktop,2,name,512,out needed);return name.ToString();
    }
    private static void Release(){lock(InputLock){foreach(var value in Held.Values){var up=value;if(up.type==1)up.data.key.flags|=2;else up.data.mouse.flags=up.data.mouse.flags==2?4U:up.data.mouse.flags==8?16U:64U;try{Inject(up);}catch{}}Held.Clear();}}
    internal static void Run(uint session){
        Wire.Log("Desktop agent console "+session);
        new Thread(()=>{while(true){Thread.Sleep(2000);if((DateTime.UtcNow-lastInput).TotalSeconds>15){IntPtr desktop=IntPtr.Zero,old=GetThreadDesktop(GetCurrentThreadId());try{Bind(out desktop);Release();}catch{}finally{SetThreadDesktop(old);if(desktop!=IntPtr.Zero)CloseDesktop(desktop);}}}}){IsBackground=true}.Start();
        while(true){var pipe=Wire.Pipe("RemmieDesktop-"+session,true);pipe.WaitForConnection();ThreadPool.QueueUserWorkItem(_=>Handle(pipe));}
    }
    private static void Handle(NamedPipeServerStream pipe){
        using(pipe){IntPtr desktop=IntPtr.Zero,prior=GetThreadDesktop(GetCurrentThreadId());try{
            var request=Wire.Request(pipe);string name=Bind(out desktop),op=(string)request["op"];
            if(op=="state"){lastInput=DateTime.UtcNow;Point cursor;GetCursorPos(out cursor);Wire.Reply(pipe,new{ok=true,protocol=2,text_input=true,cursor_capture=true,desktop=name,secure=name!="Default",cursor_x=cursor.x,cursor_y=cursor.y,shift_down=(GetAsyncKeyState(0x10)&0x8000)!=0});return;}
            if(op=="displays"){
                var monitors=Monitors();var displays=new List<object>();int index=1;foreach(var r in monitors)displays.Add(new{id=index++,width=r.right-r.left,height=r.bottom-r.top,left=r.left,top=r.top});
                Wire.Reply(pipe,new{ok=true,desktop=name,displays=displays});return;
            }
            if(op=="capture"){
                lastInput=DateTime.UtcNow;
                int index=Int(request,"monitor")-1;var monitors=Monitors();if(index<0||index>=monitors.Count)throw new InvalidDataException("Display unavailable");
                var rect=monitors[index];int width=rect.right-rect.left,height=rect.bottom-rect.top;
                long length=(long)width*height*4;if(width<1||height<1||length>67108864)throw new InvalidDataException("Display exceeds capture limit");
                IntPtr source=GetDC(IntPtr.Zero),target=IntPtr.Zero,bitmap=IntPtr.Zero,old=IntPtr.Zero,bits;
                try{
                    target=CreateCompatibleDC(source);var info=new BitmapInfo{size=40,width=width,height=-height,planes=1,bits=32,imageSize=(uint)length};
                    bitmap=CreateDIBSection(source,ref info,0,out bits,IntPtr.Zero,0);if(bitmap==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();
                    old=SelectObject(target,bitmap);if(!BitBlt(target,0,0,width,height,source,rect.left,rect.top,0x40CC0020))throw new System.ComponentModel.Win32Exception();
                    object cursor;if(request.TryGetValue("cursor",out cursor)&&cursor is bool&&(bool)cursor)PaintCursor(target,rect);
                    var raw=new byte[(int)length];Marshal.Copy(bits,raw,0,raw.Length);
                    Wire.Reply(pipe,new{ok=true,desktop=name,width=width,height=height,left=rect.left,top=rect.top},raw);
                }finally{if(old!=IntPtr.Zero)SelectObject(target,old);if(bitmap!=IntPtr.Zero)DeleteObject(bitmap);if(target!=IntPtr.Zero)DeleteDC(target);if(source!=IntPtr.Zero)ReleaseDC(IntPtr.Zero,source);}
                return;
            }
            lock(InputLock){
                lastInput=DateTime.UtcNow;
                if(op=="release"){Release();Wire.Reply(pipe,new{ok=true});return;}
                if(op=="text"){
                    if(!(request["text"] is string)||!(request["erase"] is int))throw new InvalidDataException("Invalid text edit fields");
                    var values=request["keys"] as System.Collections.IList;
                    if(values==null||values.Count>5)throw new InvalidDataException("Invalid text keys");
                    var keys=new int[values.Count];for(int i=0;i<keys.Length;i++){
                        if(!(values[i] is int))throw new InvalidDataException("Invalid text key");keys[i]=(int)values[i];
                    }
                    InjectText(TextInputs((string)request["text"],(int)request["erase"],keys));
                }else if(op=="move"){
                    double x=Convert.ToDouble(request["x"]),y=Convert.ToDouble(request["y"]);
                    if(Double.IsNaN(x)||Double.IsNaN(y)||x<0||x>1||y<0||y>1)throw new InvalidDataException("Invalid coordinates");
                    var bounds=(System.Collections.IList)request["bounds"];if(bounds.Count!=4)throw new InvalidDataException("Invalid bounds");
                    double px=Convert.ToInt32(bounds[0])+x*(Convert.ToInt32(bounds[2])-1)-GetSystemMetrics(76);
                    double py=Convert.ToInt32(bounds[1])+y*(Convert.ToInt32(bounds[3])-1)-GetSystemMetrics(77);
                    int w=GetSystemMetrics(78),h=GetSystemMetrics(79);if(w<2||h<2)throw new InvalidDataException("Desktop unavailable");
                    var move=new Input{type=0};move.data.mouse=new Mouse{x=(int)Math.Round(65535*Math.Max(0,Math.Min(w-1,px))/(w-1)),y=(int)Math.Round(65535*Math.Max(0,Math.Min(h-1,py))/(h-1)),flags=0xC001};Inject(move);
                }else if(op=="input"){
                    var value=new Input{type=(uint)Int(request,"kind")};
                    if(value.type==1){uint flags=(uint)Int(request,"flags");int scan=Int(request,"scan");if(scan<0||scan>255||(flags&~0xB)!=0)throw new InvalidDataException("Invalid key event");value.data.key=new Key{scan=(ushort)scan,flags=flags};Inject(value);int id=scan+((flags&1)!=0?256:0);if((flags&2)==0)Held[id]=value;else Held.Remove(id);}
                    else if(value.type==0){uint flags=(uint)Int(request,"flags");if((flags&~0xD87F)!=0)throw new InvalidDataException("Invalid pointer event");value.data.mouse=new Mouse{x=Int(request,"dx"),y=Int(request,"dy"),data=unchecked((uint)Convert.ToInt64(request["data"])),flags=flags};Inject(value);if(flags==2||flags==8||flags==32)Held[1000+(int)flags]=value;else if(flags==4||flags==16||flags==64)Held.Remove(1000+(int)flags/2);}
                    else throw new InvalidDataException("Unsupported input type");
                }else throw new InvalidDataException("Unsupported desktop command");
            }
            Wire.Reply(pipe,new{ok=true,desktop=name});
        }catch(Exception error){try{Wire.Reply(pipe,new{ok=false,error=error.Message});}catch{}}
        finally{SetThreadDesktop(prior);if(desktop!=IntPtr.Zero)CloseDesktop(desktop);}}
    }
}

internal static class Program {
    private static int Main(string[] args){
        try{
            if(args.Length==2&&args[0]=="--agent"){DesktopAgent.Run(UInt32.Parse(args[1]));return 0;}
            if(args.Length==1&&args[0]=="--transport"){ServiceBase.Run(new TransportService());return 0;}
            if(args.Length==1&&args[0]=="--self-test"){Console.WriteLine("{\"ok\":true,\"pointerSize\":"+IntPtr.Size+",\"inputSize\":"+DesktopAgent.InputSize+"}");return 0;}
            ServiceBase.Run(new Broker());return 0;
        }catch(Exception error){Wire.Log(error.GetType().Name+": "+error.Message);return 1;}
    }
}
