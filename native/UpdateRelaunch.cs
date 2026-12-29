using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using System.Web.Script.Serialization;

// Ask the existing desktop's shell to open the fixed installed application.
// This preserves the desktop user's account AND keeps the new GUI outside
// the original PowerShell updater's Start-Process -Wait job.
internal static class UpdateRelaunch {
    [DllImport("user32.dll")] private static extern IntPtr GetShellWindow();
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window,out int pid);
    [DllImport("kernel32.dll",SetLastError=true)] private static extern IntPtr OpenProcess(uint access,bool inherit,int pid);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] private static extern bool QueryFullProcessImageName(IntPtr process,uint flags,StringBuilder name,ref int length);
    [DllImport("kernel32.dll")] private static extern bool CloseHandle(IntPtr handle);
    [DllImport("advapi32.dll",SetLastError=true)] private static extern bool OpenProcessToken(IntPtr process,uint access,out IntPtr token);

    internal static void Run(string root) {
        string expected=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"RemmieHost");
        if(!String.Equals(Path.GetFullPath(root).TrimEnd('\\'),expected,StringComparison.OrdinalIgnoreCase) || !File.Exists(Path.Combine(root,"installed.marker")))
            throw new InvalidOperationException("Reopening after an update requires the installed host.");
        var config=new JavaScriptSerializer().Deserialize<System.Collections.Generic.Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,"service.json")));
        string owner=(string)config["owner_sid"];
        int pid;IntPtr shell=GetShellWindow();
        if(shell==IntPtr.Zero || GetWindowThreadProcessId(shell,out pid)==0)throw new InvalidOperationException("The Windows desktop is unavailable. Open Remmie Host from Start after signing in.");
        if(Process.GetProcessById(pid).SessionId!=Process.GetCurrentProcess().SessionId)throw new InvalidOperationException("The Windows desktop is in a different session.");
        IntPtr process=OpenProcess(0x1000,false,pid),token=IntPtr.Zero;
        if(process==IntPtr.Zero)throw new Win32Exception();
        try {
            var image=new StringBuilder(32768);int length=image.Capacity;
            if(!QueryFullProcessImageName(process,0,image,ref length))throw new Win32Exception();
            if(!String.Equals(image.ToString(),Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows),"explorer.exe"),StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("Windows Explorer is unavailable.");
            if(!OpenProcessToken(process,8,out token))throw new Win32Exception();
            using(var identity=new WindowsIdentity(token))if(identity.User.Value!=owner)throw new InvalidOperationException("The desktop user is not this host's installation owner.");
            dynamic shellApplication=Activator.CreateInstance(Type.GetTypeFromProgID("Shell.Application",true));
            dynamic windows=shellApplication.Windows();
            object location=0,baseLocation=0;int desktopWindow;
            dynamic desktop=windows.FindWindowSW(ref location,ref baseLocation,8,out desktopWindow,1);
            if(desktop==null || unchecked((uint)desktopWindow)!=unchecked((uint)shell.ToInt64()))throw new InvalidOperationException("The interactive desktop could not be verified.");
            // Use the returned desktop Document.Application, not the newly
            // created Shell.Application object, which can inherit elevation.
            desktop.Document.Application.ShellExecute(Path.Combine(root,"Remmie Host.exe"),"--updated",root,"open",1);
        } finally {
            if(token!=IntPtr.Zero)CloseHandle(token);
            CloseHandle(process);
        }
    }
}
