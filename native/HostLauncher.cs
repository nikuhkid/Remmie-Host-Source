using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class HostLauncher {
    [STAThread]
    private static int Main(string[] args) {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        if(args.Length==1 && args[0]=="--reopen-after-update") {
            try { UpdateRelaunch.Run(root);return 0; }
            catch(Exception error) { Console.Error.WriteLine(error.Message);return 1; }
        }
        string configured = Environment.GetEnvironmentVariable("REMMIE_PYTHON");
        string[] candidates = { configured, Path.Combine(root,"runtime","pythonw.exe"), Path.Combine(root, ".venv", "Scripts", "pythonw.exe"),
            Path.GetFullPath(Path.Combine(root, "..", "..", "work", "remmie-test-env", "Scripts", "pythonw.exe")) };
        string python = Array.Find(candidates, p => !String.IsNullOrEmpty(p) && File.Exists(p));
        if (python == null) {
            MessageBox.Show("Python and Remmie's dependencies were not found. Set REMMIE_PYTHON to pythonw.exe or create .venv beside this application.", "Remmie Host", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        string arguments = "-B -m remmie.host_app";
        if (args.Length == 2 && args[0] == "--observe") arguments += " --observe " + Quote(args[1]);
        else if(args.Length==1 && args[0]=="--updated")arguments+=" --updated";
        else if (args.Length != 0) return 2;
        try {
            var info=new ProcessStartInfo(python, arguments) { WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true };
            if(File.Exists(Path.Combine(root,"installed.marker")))info.EnvironmentVariables["REMMIE_STATE_ROOT"]=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),"RemmieHost");
            Process.Start(info);
            return 0;
        } catch (Exception error) {
            MessageBox.Show(error.Message, "Remmie Host", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
    private static string Quote(string value) {
        if (value.Contains("\"")) throw new ArgumentException("Invalid Windows path");
        return "\"" + value + new String('\\', value.Length - value.TrimEnd('\\').Length) + "\"";
    }
}
