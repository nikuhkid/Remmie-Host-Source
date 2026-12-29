using System;
using System.Runtime.InteropServices;

// Render the real OS cursor onto synthetic pixels. No screen capture or input.
internal static partial class DesktopAgent {
    internal static int TestCursor(){
        var cursor=new CursorInfo{size=Marshal.SizeOf(typeof(CursorInfo))};
        if(!GetCursorInfo(ref cursor))throw new Exception("GetCursorInfo failed");
        const int width=256,height=256,length=width*height*4;
        IntPtr source=GetDC(IntPtr.Zero),target=IntPtr.Zero,bitmap=IntPtr.Zero,old=IntPtr.Zero,bits;
        try{
            target=CreateCompatibleDC(source);
            var info=new BitmapInfo{size=40,width=width,height=-height,planes=1,bits=32,imageSize=length};
            bitmap=CreateDIBSection(source,ref info,0,out bits,IntPtr.Zero,0);
            if(bitmap==IntPtr.Zero)throw new Exception("CreateDIBSection failed");
            old=SelectObject(target,bitmap);
            var background=new byte[length];for(int i=0;i<length;i++)background[i]=83;
            Marshal.Copy(background,0,bits,length);
            PaintCursor(target,new Rect{left=cursor.position.x-128,top=cursor.position.y-128,right=cursor.position.x+128,bottom=cursor.position.y+128});
            var painted=new byte[length];Marshal.Copy(bits,painted,0,length);
            int changed=0;for(int i=0;i<length;i++)if(painted[i]!=background[i])changed++;
            bool visible=(cursor.flags&1)!=0;
            if(visible&&changed==0)throw new Exception("Visible cursor did not render on synthetic pixels");
            if(!visible&&changed!=0)throw new Exception("Hidden cursor changed synthetic pixels");
            Console.WriteLine("{\"ok\":true,\"cursorVisible\":"+visible.ToString().ToLowerInvariant()+",\"changedBytes\":"+changed+",\"desktopCaptured\":false,\"realInputInjected\":false}");
            return 0;
        }finally{
            if(old!=IntPtr.Zero)SelectObject(target,old);
            if(bitmap!=IntPtr.Zero)DeleteObject(bitmap);
            if(target!=IntPtr.Zero)DeleteDC(target);
            if(source!=IntPtr.Zero)ReleaseDC(IntPtr.Zero,source);
        }
    }
}
internal static class CursorNativeTests { private static int Main(){return DesktopAgent.TestCursor();} }
