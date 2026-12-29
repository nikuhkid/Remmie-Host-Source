using System;
using System.Collections.Generic;
using System.IO;
using System.ComponentModel;

// Compiled only into the isolated test harness, never the service binary.
// The input delegate records arrays; these tests never call real SendInput.
internal static partial class DesktopAgent {
    internal static int TestTextInputs(){
        int checks=0;
        Action<bool,string> expect=(condition,label)=>{if(!condition)throw new Exception(label);};
        string text="Olá 🙂世界";var events=TextInputs(text,0,new int[0]);
        expect(events.Length==text.Length*2,"Unicode count");
        for(int i=0;i<text.Length;i++){
            expect(events[i*2].data.key.scan==text[i]&&events[i*2].data.key.flags==4,"Unicode down");
            expect(events[i*2+1].data.key.scan==text[i]&&events[i*2+1].data.key.flags==6,"Unicode up");
            expect(events[i*2].data.key.vk==0,"Unicode VK must be zero");
        }checks++;
        events=TextInputs("\r\n\t\n",0,new int[0]);
        expect(events.Length==6&&events[0].data.key.scan==0x1C&&events[2].data.key.scan==0x0F,"Line and tab keys");checks++;
        events=TextInputs("é",2,new int[0]);
        expect(events.Length==6&&events[0].data.key.scan==0x0E&&events[4].data.key.scan==0xE9,"Erase before insertion");checks++;
        events=TextInputs("",0,new[]{0x1D,0x1E});
        expect(events.Length==4&&events[0].data.key.scan==0x1D&&events[2].data.key.scan==0x1E&&events[2].data.key.flags==10,"Chord release order");
        events=TextInputs("",0,new[]{0xE04B});expect(events[0].data.key.flags==9&&events[1].data.key.flags==11,"Extended key flags");checks++;
        foreach(string invalid in new[]{"\0","\uD800","\uDC00",new string('x',65)}){
            bool denied=false;try{TextInputs(invalid,0,new int[0]);}catch(InvalidDataException){denied=true;}
            expect(denied,"Invalid Unicode or bound accepted");
        }checks++;
        foreach(int[] invalid in new[]{new[]{0x1D,0x1D},new[]{0x1E01D},new[]{0xE000},new[]{-1}}){
            bool denied=false;try{TextInputs("",0,invalid);}catch(InvalidDataException){denied=true;}expect(denied,"Invalid scans accepted");
        }checks++;
        events=TextInputs("é",0,new int[0]);var calls=new List<Input[]>();bool partial=false;
        try{InjectText(events,values=>{calls.Add(values);return calls.Count==1?1U:(uint)values.Length;});}catch(Win32Exception){partial=true;}
        expect(partial&&calls.Count==2&&calls[1].Length==1&&calls[1][0].data.key.flags==6,"Partial send must release, never reinsert");checks++;
        calls.Clear();partial=false;
        try{InjectText(events,values=>{calls.Add(values);return calls.Count==1?1U:0U;});}catch(Win32Exception){partial=true;}
        expect(partial&&Held.Count==1,"Failed cleanup must retain a watchdog release");Held.Clear();checks++;
        Console.WriteLine("{\"ok\":true,\"nativeChecks\":"+checks+",\"realInputInjected\":false}");
        return 0;
    }
}
internal static class TextInputNativeTests {
    private static int Main(){return DesktopAgent.TestTextInputs();}
}
