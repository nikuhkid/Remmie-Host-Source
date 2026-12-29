using System;
class ExplorerLaunchSmoke {
 [STAThread]static int Main(){try{UpdateRelaunch.Run(@"C:\Program Files\RemmieHost");return 0;}catch(Exception error){Console.Error.WriteLine(error.ToString());return 1;}}
}
