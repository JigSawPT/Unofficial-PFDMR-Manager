import android.system.Os;
import android.system.OsConstants;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.FileDescriptor;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
public class UhidKeyboard {
 static void putString(ByteBuffer buffer,String text,int length) {
  byte[] value=text.getBytes(StandardCharsets.US_ASCII);if(value.length>=length)throw new IllegalArgumentException("long identity");
  buffer.put(value);buffer.position(buffer.position()+length-value.length);
 }
 static java.util.List<byte[]> packets(String encoded)throws Exception {
  byte[] raw=android.util.Base64.decode(encoded,android.util.Base64.NO_WRAP);
  if(raw.length>1024)throw new IllegalArgumentException("Text exceeds 256 characters");
  String text=new String(raw,StandardCharsets.UTF_8);
  if(text.length()<1||text.length()>256)throw new IllegalArgumentException("Text length must be 1 to 256 characters");
  for(int i=0;i<text.length();i++)if(Character.isISOControl(text.charAt(i))||Character.isSurrogate(text.charAt(i)))throw new IllegalArgumentException("Control or unsupported characters were not sent");
  android.view.InputDevice own=null;
  for(int id:android.view.InputDevice.getDeviceIds()){
   android.view.InputDevice d=android.view.InputDevice.getDevice(id);
   if(d!=null&&d.getName().equals("PFDM Unicode Probe")&&d.getVendorId()==0x1209&&d.getProductId()==0x5046){if(own!=null)throw new IllegalStateException("Ambiguous own keyboard");own=d;}
  }
  if(own==null)throw new IllegalStateException("Own keyboard missing");
  android.view.KeyEvent[] events=own.getKeyCharacterMap().getEvents(text.toCharArray());
  if(events==null)throw new IllegalArgumentException("Text cannot be represented; no key was sent");
  int[] codes=new int[events.length];int[] actions=new int[events.length];
  for(int i=0;i<events.length;i++){codes[i]=events[i].getKeyCode();actions[i]=events[i].getAction();}
  return KeyboardReportPlan.build(codes,actions);
 }
 static void report(FileDescriptor fd,byte[] payload)throws java.io.IOException {
  ByteBuffer event=ByteBuffer.allocate(14).order(ByteOrder.LITTLE_ENDIAN);event.putInt(12);event.putShort((short)8);event.put(payload);
  byte[] bytes=event.array();
  try {if(Os.write(fd,bytes,0,bytes.length)!=bytes.length)throw new java.io.IOException("Short keyboard report");}
  catch(android.system.ErrnoException error){throw new java.io.IOException("Keyboard device write failed",error);}
 }
 public static void main(String[] args) throws Exception {
  if(args.length!=2||!args[0].equals("create-neutral")||!args[1].matches("[0-9a-f]{32}"))throw new IllegalArgumentException("neutral-only own session");
  int[] values={0x05,0x01,0x09,0x06,0xA1,0x01,0x05,0x07,0x19,0xE0,0x29,0xE7,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x08,0x81,0x02,0x95,0x01,0x75,0x08,0x81,0x01,0x95,0x06,0x75,0x08,0x15,0x00,0x25,0x65,0x05,0x07,0x19,0x00,0x29,0x65,0x81,0x00,0xC0};
  byte[] descriptor=new byte[values.length];for(int i=0;i<values.length;i++)descriptor[i]=(byte)values[i];
  ByteBuffer event=ByteBuffer.allocate(4+128+64+64+2+2+4*4+descriptor.length).order(ByteOrder.LITTLE_ENDIAN);
  event.putInt(11);putString(event,"PFDM Unicode Probe",128);putString(event,"pfdm/keyboard-probe",64);putString(event,args[1],64);
  event.putShort((short)descriptor.length);event.putShort((short)3);event.putInt(0x1209);event.putInt(0x5046);event.putInt(1);event.putInt(0);event.put(descriptor);
  FileDescriptor fd=Os.open("/dev/uhid",OsConstants.O_RDWR|OsConstants.O_CLOEXEC,0);
  try {
   byte[] bytes=event.array();if(Os.write(fd,bytes,0,bytes.length)!=bytes.length)throw new java.io.IOException("short create");
   System.out.println("UHID_CREATED "+args[1]);System.out.flush();
   final java.util.concurrent.atomic.AtomicBoolean cancelled=new java.util.concurrent.atomic.AtomicBoolean(false);
   final java.util.concurrent.BlockingQueue<String> messages=new java.util.concurrent.LinkedBlockingQueue<String>(2);
   Thread reader=new Thread(new Runnable(){public void run(){
    try {
     BufferedReader input=new BufferedReader(new InputStreamReader(System.in));String line;
     while((line=input.readLine())!=null){
      if(line.equals("stop")){cancelled.set(true);break;}
      if(!messages.offer(line)){cancelled.set(true);break;}
     }
    }catch(java.io.IOException error){cancelled.set(true);}
    finally {cancelled.set(true);messages.offer("stop");}
   }},"pfdm-keyboard-stdin");reader.setDaemon(true);reader.start();
   boolean received=false;
   while(!cancelled.get()) {
    String line=messages.take();if(line.equals("stop")||cancelled.get())break;
    if(!line.startsWith("text:")||received){System.out.println("UHID_TEXT_REJECTED protocol");System.out.flush();break;}
    received=true;java.util.List<byte[]> prepared;
    try {prepared=packets(line.substring(5));}
    catch(IllegalArgumentException error){System.out.println("UHID_TEXT_REJECTED unsupported");System.out.flush();break;}
    System.out.println("UHID_TEXT_PREPARED reports="+prepared.size());System.out.flush();
    boolean completed;
    try {
     completed=KeyboardReportPlan.emit(prepared,new KeyboardReportPlan.Sink(){
      public void write(byte[] payload)throws java.io.IOException {report(fd,payload);}
     },new java.util.function.BooleanSupplier(){public boolean getAsBoolean(){return cancelled.get();}},8);
    }catch(java.io.IOException error){System.out.println("UHID_TEXT_ERROR transport");System.out.flush();break;}
    System.out.println(completed?"UHID_TEXT_DONE":"UHID_TEXT_CANCELLED");System.out.flush();
   }
  } finally {
   try {byte[] destroy=ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(1).array();Os.write(fd,destroy,0,destroy.length);}
   finally {Os.close(fd);System.out.println("UHID_CLOSED "+args[1]);System.out.flush();}
  }
 }
}
