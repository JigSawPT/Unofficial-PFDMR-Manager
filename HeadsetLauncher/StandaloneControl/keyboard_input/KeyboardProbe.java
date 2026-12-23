import android.view.InputDevice;
import android.view.KeyEvent;
import java.lang.reflect.Method;
import org.json.JSONArray;
import org.json.JSONObject;
public class KeyboardProbe {
 public static void main(String[] args) throws Exception {
  if(args.length!=1||!args[0].equals("inspect"))throw new IllegalArgumentException("Read-only inspect only");
  JSONObject result=new JSONObject();JSONArray methods=new JSONArray();
  for(Method method:Class.forName("android.hardware.input.IInputManager").getMethods())
   if(method.getName().toLowerCase().contains("keyboardlayout"))methods.put(method.toGenericString());
  result.put("keyboard_layout_methods",methods);
  android.os.IBinder binder=(android.os.IBinder)Class.forName("android.os.ServiceManager").getMethod("getService",String.class).invoke(null,"input");
  Class<?> inputInterface=Class.forName("android.hardware.input.IInputManager");
  Object service=Class.forName("android.hardware.input.IInputManager$Stub").getMethod("asInterface",android.os.IBinder.class).invoke(null,binder);
  Object layouts=inputInterface.getMethod("getKeyboardLayouts").invoke(service);JSONArray ownLayouts=new JSONArray();
  for(int i=0;i<java.lang.reflect.Array.getLength(layouts);i++){
   Object candidate=java.lang.reflect.Array.get(layouts,i);String descriptor=(String)candidate.getClass().getMethod("getDescriptor").invoke(candidate);
   if(descriptor.startsWith("pt.pfdm.kcmprobe/"))ownLayouts.put(descriptor);
  }
  result.put("own_layouts",ownLayouts);JSONArray devices=new JSONArray();
  for(int id:InputDevice.getDeviceIds()) {
   InputDevice device=InputDevice.getDevice(id);if(device==null)continue;
   JSONObject row=new JSONObject();row.put("id",id);row.put("name",device.getName());row.put("descriptor",device.getDescriptor());row.put("vendor",device.getVendorId());row.put("product",device.getProductId());row.put("sources",device.getSources());row.put("keyboard_type",device.getKeyboardType());row.put("external",device.isExternal());
   if(device.getKeyboardType()!=InputDevice.KEYBOARD_TYPE_NONE) {
    row.put("e_unicode",device.getKeyCharacterMap().get(KeyEvent.KEYCODE_E,0));row.put("c_unicode",device.getKeyCharacterMap().get(KeyEvent.KEYCODE_C,0));row.put("a_unicode",device.getKeyCharacterMap().get(KeyEvent.KEYCODE_A,0));row.put("e_alt",device.getKeyCharacterMap().get(KeyEvent.KEYCODE_E,KeyEvent.META_ALT_ON));row.put("c_alt",device.getKeyCharacterMap().get(KeyEvent.KEYCODE_C,KeyEvent.META_ALT_ON));row.put("a_alt",device.getKeyCharacterMap().get(KeyEvent.KEYCODE_A,KeyEvent.META_ALT_ON));
   }
   devices.put(row);
  }
  result.put("devices",devices);System.out.println("KEYBOARD_PROBE "+result.toString());
 }
}
