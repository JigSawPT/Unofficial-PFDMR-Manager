"""Which of the Manager's app lists an app belongs in.

Four groups that are never mixed:
  hub     2D apps that open inside the headset app's own window (only the headset app knows this; the PC list never has it)
  window  2D apps that open in a window of their own in the headset's Home (every 2D app is opened through the Home's
          2D door, which gives it its own virtual display: app_catalog.open_2d, AppsTab.openThroughHome)
  vr      immersive apps: the headset's own app manager says isVrApp (content://com.yvr.downloadmanager.service)
  system  the headset's own parts and the Manager's own helpers: Android's system flag, com.yvr.*, com.pfdm.*,
          com.android.*, android.* and the Manager's own packages. Never hidden: they have their own section, and
          each one says in one line what it is (SYSTEM_NOTES; UNKNOWN_NOTE for the rest)

The same rules are written in AppCatalogPanel.cs (AppGroups) and in AppsTab.java (Groups); a test reads all
three and fails when they differ. Importing is inert."""
HUB, WINDOW, VR, SYSTEM = 'hub', 'window', 'vr', 'system'
ORDER = (HUB, WINDOW, VR, SYSTEM)
TITLES = {HUB: '2D apps inside this window', WINDOW: '2D apps in their own window', VR: 'VR games and apps', SYSTEM: 'System apps'}
SYSTEM_PREFIXES = ('com.yvr.', 'com.pfdm.', 'com.android.', 'android.')
SYSTEM_PACKAGES = ('pt.pfdm.hub', 'pt.pfdm.standaloneinput', 'pt.pfdm.wifiauto')
# Steam Link and Virtual Desktop are immersive VR streaming apps, always, though the headset's app manager does not flag
# them isVrApp; they are not system apps either (the catalog marks them "system" only to protect them from removal).
PC_VR_STREAMING = ('com.valvesoftware.steamlinkvr', 'VirtualDesktop.Android')
UNKNOWN_NOTE = 'A system part of the headset.'
# One line for each system app seen on the headset. Sources: the
# Manager's own code (com.yvr.main is the base screen, com.yvr.framework2d the 2D service), and the app's own name where
# the name says it. Everything else gets UNKNOWN_NOTE.
SYSTEM_NOTES = {
    'com.yvr.appstore': 'Find and install apps and games on the headset.',
    'com.yvr.spatialhome': "The headset's Home, where your apps and windows are placed. Opening it from here does nothing.",
    'com.yvr.main': "The headset's base screen behind the Home when no app is open. Opening it from here does nothing.",
    'com.yvr.framework2d': "The headset's 2D window service: it gives 2D apps their windows in the Home.",
    'com.yvr.picturebrowser': "Album: the photos and videos taken on the headset.",
    'com.yvr.guardian': "The play-area boundary (Guardian) settings.",
    'com.yvr.eyecalibration': "Sets the headset up for your eyes.",
    'com.yvr.handcalibration': "Calibrates hand tracking.",
    'com.yvr.roomsetting': "Room settings.",
    'com.yvr.spacesetup': "Sets up your play space.",
    'com.yvr.account': "Your Play For Dream account sign-in.",
    'com.yvr.feedback': "Sends feedback to Play For Dream.",
    'com.yvr.boxmanager': "Dream Box, a Play For Dream app.",
    'com.yvr.launcher2d': "YVR Cinema: the headset's own video player.",
    'com.yvr.yvrfactorytest': "The headset's factory test. Not for everyday use.",
    'alvr.client.yvr': "PCVR Assistant: the headset's own PC streaming app.",
    'com.android.settings': "Android settings of the headset.",
    'com.android.documentsui': "Files: browse the files on the headset.",
    'com.android.healthconnect.controller': "Android Health Connect: lets apps share health data.",
    'org.chromium.chrome': "Browser: the headset's built-in web browser.",
    'com.sohu.inputmethod.sogou.car': "Sogou keyboard: types text on the headset.",
    'com.sohu.inputmethod.sogou.vr': "Sogou keyboard: types text on the headset.",
    'pt.pfdm.hub': "This Manager's own app on the headset.",
    'pt.pfdm.standaloneinput': "The Manager's helper on the headset: virtual controllers and input.",
    'pt.pfdm.wifiauto': "The Manager's helper on the headset: keeps Wi-Fi debugging on.",
}
# Parts of the headset's own software that are listed but not opened from here: opening them does nothing useful or
# disturbs the headset (the old hidden list of the PC app list).
NOT_OPENED = ('com.yvr.spatialhome', 'com.yvr.main', 'com.yvr.framework2d', 'com.sohu.inputmethod.sogou.car',
              'com.sohu.inputmethod.sogou.vr', 'pt.pfdm.standaloneinput', 'com.yvr.eyecalibration', 'com.yvr.handcalibration',
              'com.yvr.spacesetup', 'com.yvr.roomsetting', 'com.yvr.guardian', 'com.yvr.yvrfactorytest')


def kind_is_vr(kind):
    """True/False from a saved kind text ('VR app', 'VR app · needs controllers', '2D window'); None when unknown."""
    if not isinstance(kind, str):
        return None
    if kind.startswith('VR app'):
        return True
    return False if kind == '2D window' else None


def classify(package, vr=None, system=False):
    if package in PC_VR_STREAMING:
        return VR
    if system or package in SYSTEM_PACKAGES or package.startswith(SYSTEM_PREFIXES):
        return SYSTEM
    return VR if vr else WINDOW


def note(package):
    return SYSTEM_NOTES.get(package, UNKNOWN_NOTE)
