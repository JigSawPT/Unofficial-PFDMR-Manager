import com.sun.jdi.*;
import com.sun.jdi.connect.*;
import com.sun.jdi.event.*;
import com.sun.jdi.request.*;
import java.util.*;
public class LoadAgent {
  public static void main(String[] args) throws Exception {
    AttachingConnector connector =
        Bootstrap.virtualMachineManager()
            .attachingConnectors()
            .stream()
            .filter(c -> c.name().equals("com.sun.jdi.SocketAttach"))
            .findFirst()
            .get();
    if (args.length != 2)
      throw new IllegalArgumentException(
          "library path and forwarded loopback port required");
    Map<String, Connector.Argument> options = connector.defaultArguments();
    options.get("hostname").setValue("127.0.0.1");
    options.get("port").setValue(args[1]);
    options.get("timeout").setValue("10000");
    VirtualMachine vm = connector.attach(options);
    try {
      System.out.println("ATTACHED " + vm.name());
      MethodEntryRequest request =
          vm.eventRequestManager().createMethodEntryRequest();
      request.addClassFilter("android.os.Handler");
      request.addCountFilter(1);
      request.setSuspendPolicy(EventRequest.SUSPEND_EVENT_THREAD);
      request.enable();
      long end = System.currentTimeMillis() + 15000;
      boolean invoked = false;
      while (System.currentTimeMillis() < end && !invoked) {
        EventSet set = vm.eventQueue().remove(1000);
        if (set == null)
          continue;
        try {
          for (Event event : set) {
            if (event instanceof MethodEntryEvent) {
              ThreadReference thread = ((MethodEntryEvent)event).thread();
              System.out.println("EVENT " + thread.name() + " " +
                                 ((MethodEntryEvent)event).method().name());
              request.disable();
              ClassType system =
                  (ClassType)vm.classesByName("java.lang.System").get(0);
              Method load =
                  system.methodsByName("load", "(Ljava/lang/String;)V").get(0);
              try {
                system.invokeMethod(thread, load, List.of(vm.mirrorOf(args[0])),
                                    ObjectReference.INVOKE_SINGLE_THREADED);
                System.out.println("LOADED " + args[0]);
              } catch (InvocationException e) {
                System.out.println("EXCEPTION " +
                                   e.exception().referenceType().name());
                for (Field f : e.exception().referenceType().allFields())
                  if (f.name().equals("detailMessage"))
                    System.out.println(e.exception().getValue(f));
                throw e;
              }
              invoked = true;
            }
          }
        } finally {
          set.resume();
        }
      }
      if (!invoked)
        throw new IllegalStateException("No Java event; no library loaded");
    } finally {
      vm.dispose();
      System.out.println("DISPOSED resumed debugger threads");
    }
  }
}
