package pt.pfdm.standaloneinput;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.IpPrefix;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.RouteInfo;

import java.net.Inet4Address;
import java.util.HashSet;
import java.util.Set;
import java.util.TreeSet;

/**
 * The Wi-Fi networks where the Manager reached this headset, each kept as its router's address and its range of
 * addresses. The Wi-Fi name would need the location permission, which this app does not have and does not ask for.
 */
final class KnownNetworks {
    private static final String KEY = "networks";

    private KnownNetworks() { }

    static SharedPreferences store(Context context) {
        return context.getSharedPreferences("wifi_return", Context.MODE_PRIVATE);
    }

    static Set<String> read(SharedPreferences store) {
        return new HashSet<String>(store.getStringSet(KEY, new HashSet<String>()));
    }

    static boolean add(SharedPreferences store, String name) {
        Set<String> names = read(store);
        return name != null && (!names.add(name) || store.edit().putStringSet(KEY, names).commit());
    }

    static void clear(SharedPreferences store) {
        store.edit().clear().commit();
    }

    /** "router address and range" of a network, or null when Android gives no IPv4 address for it. */
    static String describe(LinkProperties link) {
        if (link == null) {
            return null;
        }
        Set<String> ranges = new TreeSet<String>();
        for (LinkAddress address : link.getLinkAddresses()) {
            if (address.getAddress() instanceof Inet4Address) {
                ranges.add(new IpPrefix(address.getAddress(), address.getPrefixLength()).toString());
            }
        }
        if (ranges.isEmpty()) {
            return null;
        }
        String router = "";
        for (RouteInfo route : link.getRoutes()) {
            if (route.isDefaultRoute() && route.getGateway() instanceof Inet4Address) {
                router = route.getGateway().getHostAddress();
            }
        }
        return router + " " + ranges;
    }
}
