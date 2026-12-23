// Own diagnostic library, loaded in memory only in an already-debuggable app.
// No target package files, APK, manifest, or executable pages are changed.
#include <android/log.h>
#include <atomic>
#include <dlfcn.h>
#include <jni.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <sys/system_properties.h>
#define LOG(...)                                                               \
  __android_log_print(ANDROID_LOG_INFO, "PFDM_STANDALONE", __VA_ARGS__)
static std::atomic<bool> running(false);
static std::atomic<bool> enabled(true);
static bool home_process() {
  char name[64] = {0};
  FILE *f = fopen("/proc/self/cmdline", "r");
  if (!f) return false;
  size_t n = fread(name, 1, sizeof(name)-1, f); fclose(f);
  return n && !strcmp(name, "com.yvr.spatialhome");
}
static bool home_mode(char *id, char *selected) {
  FILE *f = fopen("/sdcard/Download/pfdm-home-input-mode.txt", "r");
  if (!f) return false;
  char line[1025] = {0}, serial[128], firmware[64], boot[16], session[33], mode[16], library[512];
  bool read = fgets(line, sizeof(line), f) != nullptr; fclose(f);
  if (!read || sscanf(line, "%127[^|]|%63[^|]|%15[^|]|%32[^|]|%15[^|]|%511[^\n]", serial, firmware, boot, session, mode, library) != 6)
    return false;
  char actual_serial[PROP_VALUE_MAX] = {0};
  if (__system_property_get("ro.serialno", actual_serial) <= 0) return false;
  if (strcmp(serial, actual_serial) || strcmp(firmware, "D3_4.7.0.190") || strlen(session)!=32)
    return false;
  for (int i=0;i<32;i++) if (!((session[i]>='0'&&session[i]<='9')||(session[i]>='a'&&session[i]<='f'))) return false;
  if (!strcmp(mode, "hand")) enabled = true;
  else if (!strcmp(mode, "cursor") || !strcmp(mode, "idle")) enabled = false;
  else return false;
  strcpy(id,session);strcpy(selected,mode);return true;
}
static bool home_ack(const char *id,const char *mode,uint64_t actual,uint64_t baseline) {
  if (strlen(id)!=32) return false;
  char path[160],temporary[170];
  snprintf(path,sizeof(path),"/sdcard/Download/pfdm-home-input-%s.ack",id);
  snprintf(temporary,sizeof(temporary),"%s.tmp",path);
  FILE *f=fopen(temporary,"w");
  if (!f) {LOG("MODE_ACK_ERROR open");return false;}
  fprintf(f,"PFDM_HOME_MODE1|%s|%d|%s|%llu|%llu\n",id,getpid(),mode,(unsigned long long)actual,(unsigned long long)baseline);
  if (fclose(f) || rename(temporary,path)) {LOG("MODE_ACK_ERROR commit");return false;}
  return true;
}
// ARM64 android::sp<T> returns indirectly because its destructor is
// non-trivial.
struct Sp {
  void *ptr;
  ~Sp() {
    if (ptr) {
      void **vt = *(void ***)ptr;
      ptrdiff_t offset = ((ptrdiff_t *)vt)[-3];
      void *lib = dlopen("libutils.so", RTLD_NOW);
      auto dec = (void (*)(void *, const void *))dlsym(
          lib, "_ZNK7android7RefBase9decStrongEPKv");
      if (dec)
        dec((char *)ptr + offset, this);
    }
  }
};
static void *run(void *) {
  void *lib = dlopen("/system/lib64/libtrackingclient.so", RTLD_NOW);
  if (!lib) {
    LOG("ERROR %s", dlerror());
    running = false;
    return nullptr;
  }
  auto get = (Sp(*)())dlsym(
      lib, "_ZN7android3yvr25TrackingManagerClientImpl11getInstanceEv");
  auto update = (void (*)(void *, uint64_t))dlsym(
      lib, "_ZN7android3yvr25TrackingManagerClientImpl17updateInputDeviceEm");
  auto device = (int (*)(uint64_t *))dlsym(lib, "_Z21GetCurrentInputDevicePm");
  auto connected = (int (*)(void *))dlsym(
      lib, "_Z26GetControllerConnectedInfoP26ControllerConnectedInfoTA_");
  if (!get || !update || !device || !connected) {
    LOG("ERROR symbols");
    running = false;
    return nullptr;
  }
  Sp client = get();
  uint64_t baseline = 0;
  if (!client.ptr || device(&baseline) != 0) {
    LOG("ERROR baseline");
    running = false;
    return nullptr;
  }
  unsigned char c[8] = {0};
  if (connected(c) != 0 || !c[1]) {
    LOG("ERROR no producer");
    running = false;
    return nullptr;
  }
  LOG("START pid=%d baseline=%llu", getpid(), (unsigned long long)baseline);
  bool home = home_process();
  // A game agent lives as long as a right controller is connected, and a
  // physical one resting on its charger stays connected after our session
  // ends. The session names itself in this property and changes it when it
  // stops or when the next one starts; the agent then restores and exits.
  char session_token[PROP_VALUE_MAX] = {0}, current_token[PROP_VALUE_MAX] = {0};
  if (!home) __system_property_get("debug.pfdm.agent", session_token);
  if (session_token[0]) LOG("SESSION token=%s", session_token);
  char home_id[33]={0}, selected[16]={0}, acknowledged[16]={0};
  uint64_t acknowledged_input=~uint64_t(0);
  unsigned tick = 0;
  while (connected(c) == 0 && c[1]) {
    // The Home cursor may run while physical controllers remain connected.
    // Removing our acquired configuration ends our Home override independently
    // of their connection, then acknowledges restoration of the saved device.
    if (home && tick % 4 == 0 && !home_mode(home_id,selected) && home_id[0])
      break;
    if (session_token[0] && tick % 4 == 0) {
      current_token[0] = 0;
      __system_property_get("debug.pfdm.agent", current_token);
      if (strcmp(current_token, session_token)) {
        LOG("SESSION_ENDED token=%s now=%s", session_token, current_token);
        break;
      }
    }
    uint64_t actual = 0;
    if (device(&actual) != 0)
      break;
    uint64_t wanted = enabled.load() ? 1 : baseline;
    if (actual != wanted)
      update(client.ptr, wanted);
    if (home && home_id[0] && device(&actual)==0 && actual==wanted &&
        (actual!=acknowledged_input || strcmp(selected,acknowledged))) {
      if (home_ack(home_id,selected,actual,baseline)) {
        strcpy(acknowledged,selected);acknowledged_input=actual;
      }
    }
    if (tick++ % 40 == 0) {
      device(&actual);
      LOG("ACTIVE input=%llu right=%d", (unsigned long long)actual, c[1]);
    }
    usleep(50000);
  }
  uint64_t actual = 0;
  if (device(&actual) == 0 && actual == 1)
    update(client.ptr, baseline);
  device(&actual);
  if (home && home_id[0]) home_ack(home_id,"restored",actual,baseline);
  LOG("RESTORED input=%llu baseline=%llu", (unsigned long long)actual,
      (unsigned long long)baseline);
  running = false;
  return nullptr;
}
static bool start() {
  if (running.exchange(true))
    return true;
  pthread_t t;
  int rc = pthread_create(&t, nullptr, run, nullptr);
  if (rc) {
    running = false;
    LOG("ERROR thread=%d", rc);
    return false;
  }
  pthread_detach(t);
  return true;
}
extern "C" JNIEXPORT jint JNI_OnLoad(JavaVM *, void *) {
  return start() ? JNI_VERSION_1_6 : JNI_ERR;
}
extern "C" JNIEXPORT jint Agent_OnAttach(JavaVM *, char *, void *) {
  return start() ? JNI_OK : JNI_ERR;
}
// Our Home widget uses this to yield to its existing cursor implementation.
// The producer remains connected, so changing mode does not end the session.
extern "C" __attribute__((visibility("default"))) int
pfdm_bridge_enable(int value) {
  if (value != 0 && value != 1)
    return -1;
  enabled = value != 0;
  return start() ? 0 : -1;
}

// Invoked by our own host DEX through the Home-retained DexClassLoader. Unity
// handles the Java/JNI call; the dynamically loaded widget declares no P/Invoke.
extern "C" JNIEXPORT jint JNICALL
Java_pt_pfdm_standaloneinput_HomeBridge_nativeEnable(JNIEnv *, jclass, jint value) {
  int result = pfdm_bridge_enable(value);
  LOG("HOME_JAVA_ENABLE value=%d result=%d", value, result);
  return result;
}
