"""Our temporary Home widget, under an existing standalone session owner."""
from window_dump import current_windows
import hashlib
import re
import json
import shlex
import subprocess
import time
import zipfile
import base64
import home_widget_support
from session import ROOT, HERE, HOST

PACKAGE = 'org.pdfm.pointer.3ae3a2bed5074e33b478e177b8a43bcb'
CONFIG = '/sdcard/Download/pfdm-home-input-mode.txt'
HOME = 'com.yvr.spatialhome'
SOURCE = HERE / 'home_widget_assets'
TOKEN_RE = re.compile(r'^[0-9a-f]{32}$')
LIBRARY_RE = re.compile(r'^/data/app/[A-Za-z0-9_~=+-]+/pt\.pfdm\.standaloneinput-[A-Za-z0-9_~=+-]+/lib/arm64/libpfdm_standalone\.so$')

READS_MODE_SECONDS = 10  # a resident Home whose widget answers names the session in its log within a second or two


class HomeAckTimeout(RuntimeError):
    pass

# Shown when the Home has to restart to take the Manager's controls (the first Cursor mode after the Home started).
TRACKING_REPAIR_GRACE_SECONDS = 20.0   # a tracking repair this recent may explain a resident Home's silence
HOME_RESTART_NOTICE = ("The headset's Home restarts once to take this PC's controls. Wait about 20 seconds; "
                       "open 2D windows come back.")


class HomeWidget:
    def __init__(self, session):
        self.s = session
        self.folder = session.output / 'home-widget'
        self.folder.mkdir()
        self.guards = home_widget_support
        self.home_pid = None
        self.stage = self.digest = self.config_digest = None
        self.installed = False
        self.staged = False   # stage_install() ran: the archive is on the headset and its installation was asked for
        self.version = None
        self.report = {'actions': []}
        self.library = None
        self.token = session.id.removeprefix('standalone-')
        if not TOKEN_RE.fullmatch(self.token):
            raise ValueError('Invalid Home widget session token.')
        self.ack_path = '/sdcard/Download/pfdm-home-input-' + self.token + '.ack'
        self.focus_path = '/sdcard/Download/pfdm-home-focus-' + self.token + '.ack'
        self.gpu_path = '/sdcard/Download/pfdm-home-gpu-' + self.token + '.txt'
        self.resident_path = ROOT / 'HeadsetLauncher/state/home-input-resident.json'
        self.focus_frame=None;self.focus_updated=0
        self.text_sequence=0

    def type_home(self, items):
        """One batch to the already focused Home field; never focus or replay."""
        self.s.identity()
        self.text_sequence+=1
        seq=self.text_sequence
        lines=['PFDM_HOME_TEXT1|'+self.token+'|'+str(seq)]
        mapping={61:9,66:13,67:8,112:127}
        for kind,value in items:
            if kind=='text' and len(value)<=256 and all(c.isprintable() for c in value):
                lines.append('text|'+base64.b64encode(value.encode('utf-8')).decode('ascii'))
            elif kind=='key' and value in mapping:lines.append('key|'+str(mapping[value]))
            else:raise ValueError('Unsupported Home text event.')
        if not 2<=len(lines)<=17:raise ValueError('Home text batch size.')
        local=self.folder/'text.pending'
        local.write_bytes(('\n'.join(lines)+'\n').encode('ascii'))
        remote='/sdcard/Download/pfdm-home-text-'+self.token
        try:
            self.s.adb_run('push',str(local),remote+'.tmp')
            self.s.shell('mv',remote+'.tmp',remote+'.cmd')
        finally:local.unlink(missing_ok=True)
        prefix='PFDM_HOME_TEXT_ACK1|'+self.token+'|'+str(seq)+'|'
        def receipt():
            raw=self.s.shell('cat',remote+'.ack',check=False)
            return raw.strip() if raw.startswith(prefix) else None
        try:ack=self.s._wait(receipt,4,'Home text outcome unknown; batch will not be repeated.')
        finally:self.s.shell('rm','-f',remote+'.cmd',remote+'.tmp',check=False)
        fields=ack.split('|')
        if len(fields)!=5 or fields[3]!='APPLIED':raise ValueError('Home text rejected: '+(fields[3] if len(fields)==5 else 'invalid receipt'))
        return {'route':'Home UITextField','frame':fields[4],'chars':sum(len(v) for k,v in items if k=='text'),'keys':sum(k=='key' for k,_ in items)}

    def command(self, *args):
        return self.s.shell(shlex.join([str(a) for a in args]))

    def log(self):
        return self.s.adb_run('logcat', '-d', '--pid=' + self.home_pid, '-s', 'Unity:I', 'Tuanjie:I', 'YUnity:I', 'PFDM_STANDALONE:I', timeout=8)

    def broadcast(self, action, *, wait_seconds=None, verify_identity=True):
        if verify_identity:
            self.s.identity()
        w = self.guards
        if action in ('install', 'remove'):
            raw = self.s.shell('dumpsys', 'activity', 'broadcasts', '|', 'sed', "'/Receiver Resolver Table:/q'", timeout=8)
            pid = int(self.s.shell('pidof', w.APPMGR)); w.receiver_guard(raw, pid)
            code = w.INSTALL_ACTION if action == 'install' else w.REMOVE_ACTION
            args = ['path', self.stage] if action == 'install' else ['pkg', PACKAGE]
            package = w.APPMGR
        else:
            code = w.CLOSE_ACTION if action == 'close' else w.OPEN_ACTION
            if wait_seconds is not None:
                self.wait_receiver(action=code, seconds=wait_seconds)
            if self.s.shell('pidof', HOME) != self.home_pid:
                raise RuntimeError('Home process changed before widget action.')
            if wait_seconds is None:
                raw = self.s.shell('dumpsys', 'activity', 'broadcasts', '|', 'sed', "'/Receiver Resolver Table:/q'", timeout=8)
                w.home_receiver_guard(raw, int(self.home_pid), code)
            args = ['pkg', PACKAGE] if action == 'close' else ['result', json.dumps({
                'packageName': 'com.yvr.homeview' if action == 'grid' else PACKAGE, 'uri': ''}, separators=(',', ':'))]
            package = HOME
        result = self.command('am', 'broadcast', '-a', code, '-p', package, '--es', *args)
        self.report['actions'].append({'action': action, 'result': result})
        self.save()
        return result

    def close_widget_window(self):
        self.broadcast('close', wait_seconds=15)
        # The library replaces our window only when the Home itself is in front; with an app window in front
        # (Cursor mode chosen over the App Store) or 2D windows about to be reopened after a cold
        # restart it would overlap the app window the person was using.
        front = getattr(self.s, 'observed_package', None) or getattr(self.s, 'active_package', None)
        if not getattr(self.s, 'reconnect_window', None) and not getattr(self, '_windows_before_restart', None) and front in (None, HOME, 'com.yvr.main'):
            self.broadcast('grid', wait_seconds=15)

    def save(self):
        (self.folder / 'widget.json').write_text(json.dumps(self.report, indent=2), encoding='utf-8')

    def wait_receiver(self, adopt=False, *, action=home_widget_support.OPEN_ACTION, seconds=None):
        # adopt: Home was just restarted with our widget installed. The restarted Home can
        # crash a few seconds later, and then Android starts a new Home process itself; that process loads the
        # installed widget too, so it is taken over instead of waiting for the dead one until the deadline.
        def ready():
            if adopt:
                current=self.s.shell('pidof',HOME,check=False)
                if current.isdecimal() and current!=self.home_pid:
                    self.report.setdefault('home_restarted_by_system',[]).append({'from':self.home_pid,'to':current})
                    self.home_pid=current;self.report['home_pid']=current;self.save()
            raw=self.s.shell('dumpsys','activity','broadcasts','|','sed',"'/Receiver Resolver Table:/q'",timeout=8)
            try:self.guards.home_receiver_guard(raw,int(self.home_pid),action)
            except RuntimeError:return False
            return True
        # A caller applying a profile to a throttled headset may allow more time; sessions keep 40 s.
        self.s._wait(ready,seconds if seconds is not None else getattr(self,'receiver_seconds',40),
                     'Home widget receiver did not become ready: '+action)

    def read_ack(self, mode=None):
        raw = self.s.shell('cat', self.ack_path, check=False)
        ack = parse_ack(raw, self.token, self.home_pid, mode)
        if ack:
            self.report['native_ack'] = ack
            self.save()
        return ack

    def answers(self, seconds):
        """True once this Home's log names this session: the widget read the mode file just written."""
        deadline = time.monotonic() + seconds
        while True:
            try:
                if 'session=' + self.token in (self.log() or ''):
                    return True
            except subprocess.TimeoutExpired:
                pass
            if time.monotonic() >= deadline:
                return False
            time.sleep(.5)

    def wait_ack(self, mode, seconds=8):
        return self.s._wait(lambda: self.read_ack(mode), seconds,
                            'Home native input did not confirm mode ' + mode, on_timeout=HomeAckTimeout)

    def confirm_open(self, mode):
        try:
            self.wait_ack(mode, 12)
        except HomeAckTimeout:
            # The registered Android receiver can arrive before the Home scene and widget.
            self.wait_receiver(adopt=True, seconds=10)
            self.broadcast('open')
            self.wait_ack(mode, 12)

    def read_focus(self):
        if not self.home_pid or self.s.shell('pidof',HOME,check=False)!=self.home_pid:return None
        raw=self.s.shell('cat',self.focus_path,check=False).strip().split('|')
        if len(raw) not in (5,7,8) or raw[:3]!=['PFDM_HOME_FOCUS1',self.token,self.home_pid] or raw[3] not in ('active','paused') or not raw[4].isdecimal():return None
        geometry={}
        if len(raw)>=7:
            if not all(value.isdecimal() for value in raw[5:7]):return None
            geometry={'camera_dimensions':list(map(int,raw[5:7]))}
            if len(raw)==8:geometry['xr_hands']=raw[7]
        if raw[4]!=self.focus_frame:self.focus_frame=raw[4];self.focus_updated=time.monotonic()
        state='paused' if time.monotonic()-self.focus_updated>2 else raw[3]
        self.report['home_ui_ack']={**geometry,'session':self.token,'pid':self.home_pid,'state':state,'frame':raw[4],
                                   'source':'Home XRUIInputModule; inactive or stopped heartbeat yields to native app'}
        return state

    def read_gpu(self):
        """Home's recent GPU clock samples for this session (newest last); [] while none were written."""
        return parse_gpu_samples(self.s.shell('cat', self.gpu_path, check=False), self.token)

    def finish_ack(self):
        # Called after the producer has stopped and native restoration ran.
        if self.home_pid is None:
            return None
        done = self.report.get('restored_ack')
        if done and done.get('pid') == self.home_pid:
            # Already confirmed, and its files removed, by an earlier clean-up of this session: a second clean-up
            # (control switched off, then the session stopped) must not wait for a file that is gone.
            return done
        try:
            ack = self.wait_ack('restored')
        except HomeAckTimeout:
            current = str(self.s.shell('pidof', HOME, check=False) or '')
            if not current.isdecimal() or current == self.home_pid:
                raise
            # The Home restarted in the middle of the session ("Clear it" does that to take a question away), and the one
            # that held our mode is gone with it: the new one started with its own. Before this was handled, Stop session then
            # ended with "live session cleanup: Home native input did not confirm mode restored".
            ack = {'mode': 'restored', 'pid': self.home_pid, 'home_restarted_as': current}
        self.report['restored_ack'] = ack
        text='/sdcard/Download/pfdm-home-text-'+self.token
        self.s.identity()
        self.s.shell('rm', '-f', self.ack_path, self.ack_path + '.tmp', self.focus_path, self.gpu_path,
                     text + '.cmd', text + '.tmp', text + '.ack')
        self.save()
        return ack

    def resident(self, pid):
        try:
            record=json.loads(self.resident_path.read_text(encoding='utf-8'))
        except (OSError,ValueError):return False
        return (record.get('serial')==self.s.serial and record.get('boot')==self.s.boot
                and record.get('pid')==pid and record.get('dll_sha256')==self.dll_digest())

    def dll_digest(self):
        return hashlib.sha256((HERE/'build/Pdfm.Pointer.Ead06388.dll').read_bytes()).hexdigest()

    def remember_resident(self):
        self.resident_path.write_text(json.dumps({'serial':self.s.serial,'boot':self.s.boot,
            'pid':self.home_pid,'dll_sha256':self.dll_digest(),'session':self.s.id},indent=2),encoding='utf-8')

    def resume(self,pid):
        self.home_pid=pid
        self.wait_receiver()
        self.set_mode('hand',wait=False)
        if not self.read_ack('hand'):self.broadcast('open')
        self.wait_ack('hand',20)
        self.close_widget_window()
        self.report['home_pid']=pid;self.save()

    def set_cpu_level(self, level, *, wait=True):
        """Hold Home at CPU level 0..4 for the session, or None to restore Home's own pair."""
        cpu_level_field(level)
        mode = self.report.get('mode')
        if mode is None:
            raise RuntimeError('Home widget has no mode yet; start it first.')
        self.s.home_cpu_level = level
        self.set_mode(mode, wait=wait)

    def perf_events(self):
        """PFDM_HOME_PERF lines our widget wrote to Home's log (BASELINE/APPLY/APPLIED/RESTORE/RESTORED/ERROR)."""
        return [line for line in self.log().splitlines() if 'PFDM_HOME_PERF ' in line]

    def set_mode(self, mode, *, wait=True):
        if mode not in ('hand', 'cursor', 'idle'):
            raise ValueError('Unknown Home input mode.')
        level = getattr(self.s, 'home_cpu_level', None)
        text = mode_text(self.s.serial, self.s.boot, self.s.id.removeprefix('standalone-'), mode, self.library, level,
                         getattr(self.s, 'home_cpu_cap', None), getattr(self.s, 'home_gpu_level', None), getattr(self.s, 'home_gpu_cap', None),
                         bool(getattr(self.s, 'home_perf_keep', False)), getattr(self.s, 'home_render_scale', None),
                         bool(getattr(self.s, 'home_read', False)), getattr(self.s, 'home_immersion', None))
        local = self.folder / 'mode.txt'; local.write_bytes(text.encode('ascii'))
        temporary = '/sdcard/Download/pfdm-home-input-' + self.s.id.removeprefix('standalone-') + '.tmp'
        self.s.adb_run('push', str(local), temporary)
        self.s.shell('mv', temporary, CONFIG)
        self.config_digest = hashlib.sha256(text.encode('ascii')).hexdigest()
        if self.s.shell('sha256sum', CONFIG).split()[0] != self.config_digest:
            raise RuntimeError('Home mode configuration was not preserved.')
        if wait:self.wait_ack(mode)
        if level is not None or 'cpu_level' in self.report:self.report['cpu_level'] = level
        self.report['mode'] = mode; self.save()

    def _snapshot_open_2d_windows(self):
        """Record open 2D app windows before a cold Home restart destroys their virtual displays."""
        from app_catalog import full_component
        from window_stream import open_windows
        try:
            rows = open_windows(self.s.shell)
        except Exception:
            return []
        saved, seen = [], set()
        for row in rows:
            pkg = row.get('package')
            if not pkg or pkg in seen or pkg in (HOME, 'com.yvr.main'):
                continue
            seen.add(pkg)
            try:
                resolved = [line.strip() for line in (self.s.shell(
                    'cmd', 'package', 'resolve-activity', '--brief',
                    '-c', 'android.intent.category.LAUNCHER', pkg,
                    timeout=10, check=False) or '').splitlines() if line.strip()]
                comp = full_component(resolved[-1]) if resolved and '/' in resolved[-1] else None
            except Exception:
                comp = None
            saved.append({'package': pkg, 'display': row.get('display'), 'component': comp})
        return saved

    def _wait_home_drawer_ready(self, seconds=25):
        """Wait for a freshly started Home to initialize its 2D panel host (YUnity app drawer)."""
        pid = self.home_pid
        if not pid or not str(pid).isdecimal():
            return False
        deadline = time.monotonic() + seconds
        while True:
            try:
                out = self.s.shell('logcat', '-d', '--pid=' + str(pid), '-s', 'YUnity:I', timeout=8, check=False) or ''
            except Exception:
                return False
            if 'app drawer init completed' in out:
                return True
            if time.monotonic() >= deadline:
                return False
            current = self.s.shell('pidof', HOME, check=False)
            if current.isdecimal() and current != str(pid):
                pid = current
                self.home_pid = current
            time.sleep(1)

    def _reopen_2d_windows(self):
        """Reopen 2D app windows that were open before _start_home restarted Home."""
        saved = getattr(self, '_windows_before_restart', None)
        if not saved:
            return
        from app_catalog import open_2d
        from window_stream import open_windows
        drawer_ready = self._wait_home_drawer_ready()
        if drawer_ready:
            time.sleep(1)
        results = []
        for entry in saved:
            pkg, comp = entry['package'], entry.get('component')
            item = {'package': pkg, 'component': comp, 'previous_display': entry.get('display'), 'reopened': False}
            if not comp:
                item['error'] = 'no launcher activity resolved'
                results.append(item)
                continue
            try:
                already = [w for w in open_windows(self.s.shell) if w.get('package') == pkg]
            except Exception:
                already = []
            if already:
                item['reopened'] = True
                item['already_open'] = True
                item['display'] = already[0].get('display')
                results.append(item)
                continue
            try:
                sent, reply = open_2d(self.s, comp)
            except Exception as exc:
                sent, reply = False, str(exc)[:200]
            item['open_2d'] = 'sent' if sent is True else ('unknown' if sent is None else 'failed')
            if sent is False:
                item['error'] = reply
                results.append(item)
                continue
            deadline = time.monotonic() + 8
            while True:
                try:
                    found = [w for w in open_windows(self.s.shell) if w.get('package') == pkg]
                except Exception:
                    found = []
                if found:
                    item['reopened'] = True
                    item['display'] = found[0].get('display')
                    break
                if time.monotonic() >= deadline:
                    item['error'] = 'window did not appear after open_2d'
                    break
                time.sleep(.5)
            results.append(item)
        self.report['reopened_2d_windows'] = results
        self.report['home_drawer_ready_for_reopen'] = drawer_ready
        if not any(item.get('reopened') for item in results):
            front = getattr(self.s, 'observed_package', None) or getattr(self.s, 'active_package', None)
            if not getattr(self.s, 'reconnect_window', None) and front in (None, HOME, 'com.yvr.main'):
                try:
                    self.broadcast('grid', wait_seconds=15)
                except Exception:
                    pass
        self.save()

    def _retry_after_tracking_repair(self, mode, confirm):
        """True when a resident Home that did not answer in time answers a second asking. Only right after a tracking
        repair of this session: the repair (tracking off for 1.5 s) landed in the 8 s
        this Home had to answer, and the cold start that followed restarted it."""
        repaired = getattr(self.s, '_last_tracking_repair', 0) or 0
        if not repaired or time.monotonic() - repaired > TRACKING_REPAIR_GRACE_SECONDS:
            return False
        self.report['resident_retry_after_tracking_repair'] = self.home_pid
        try:
            self.broadcast('open')
            if confirm is None:self.wait_ack(mode, 8)
            else:confirm()
        except HomeAckTimeout:
            return False
        return True

    def _start_home(self):
        # Cold Home must see the installed assembly on its next start.
        # Say it before it happens. Only here: a Home that already has our controls (the
        # resident record) is reused and never restarted.
        say = getattr(self.s, 'status', None)
        if say is not None:
            say(HOME_RESTART_NOTICE)
        changed = getattr(self.s, 'changed', None)
        if changed is not None:
            changed('changing_mode', HOME_RESTART_NOTICE)
        self.report['home_restart_notice'] = HOME_RESTART_NOTICE
        # The 10 s let the installed assembly settle before the Home starts again; they count from the install request,
        # so a Home that first had 8 s to answer waits only what is left. No signal that
        # the install finished is known yet, so the 10 s themselves stay.
        installed_at = getattr(self, 'installed_at', None)
        left = 10.0 if installed_at is None else max(0.0, 10.0 - (time.monotonic() - installed_at))
        self.report['home_restart_wait_seconds'] = round(left, 1)
        if left:
            time.sleep(left)
        if not getattr(self, '_windows_before_restart', None):
            self._windows_before_restart = self._snapshot_open_2d_windows()
        if self._windows_before_restart:
            self.report['open_2d_before_restart'] = list(self._windows_before_restart)
        self.s.shell('am', 'force-stop', HOME)
        self.s.shell('am', 'start', '-W', '-n', HOME + '/com.yvr.launchersdk.UnityPlayerActivity', timeout=25)
        self.home_pid = self.s._wait(lambda: self.s.shell('pidof', HOME), 15, 'Home did not start.')

    def start(self, mode='hand', confirm=None):
        # One reset at the start clears a previously loaded widget assembly.
        # No Home reset is needed for subsequent foreground or mode changes.
        # mode/confirm: the first mode written and how its effect is confirmed. The default waits for the
        # native 'hand' receipt, which needs a connected right controller; energy_profile.py uses 'idle'
        # and confirms from Home's own log instead.
        self._windows_before_restart = []
        self.s.status('Preparing Home cursor and motion controllers modes')
        if not self.staged:
            self._check_leftovers()
        path = self.s.shell('pm', 'path', HOST)
        if not path.startswith('package:/data/app/') or not path.endswith('/base.apk'):
            raise RuntimeError('Own input host path unavailable.')
        library = path[8:-len('/base.apk')] + '/lib/arm64/libpfdm_standalone.so'
        if not LIBRARY_RE.fullmatch(library):
            raise RuntimeError('Own input host path unavailable.')
        self.library = library
        self.set_mode(mode, wait=False)
        if not self.staged:
            self.stage_install()
        return self._after_install(mode, confirm, self.version)

    def _check_leftovers(self):
        existing = self.s.shell('test -e /sdcard/Download/pfdm-home-input-mode.txt && echo EXISTS || echo ABSENT')
        if existing != 'ABSENT':
            raise RuntimeError('Leftovers from a previous session are blocking a new one. '
                               'Click the "Take back headset control" button, then start again.')
        self.report['abandoned_acks_removed'] = self.guards.reap_abandoned_acks(self.s, CONFIG)

    def stage_install(self, *, check=False):
        """Build the widget archive, put it on the headset and ask for its installation. It needs no connected controller and
        does not touch the Home, so a session can run it while it waits for the person to switch the physical controllers
        off; the 10 s the Home waits before it restarts count from here."""
        if self.staged:
            return
        if check:
            self._check_leftovers()
        version = home_widget_support.allocate_version(ROOT / 'HeadsetLauncher/state/home-widget-allocations')
        manifest = json.loads((SOURCE / 'manifest.json').read_text(encoding='utf-8'))
        template = SOURCE / 'bootstrap.widget'
        if hashlib.sha256(template.read_bytes()).hexdigest() != manifest['sha256']:
            raise RuntimeError('Own Home widget template changed; restore the shipped asset.')
        with zipfile.ZipFile(template) as z:
            files = {name: z.read(name) for name in z.namelist()}
        original = files['Manifest.xml']
        files['Manifest.xml'] = original.replace(b'<versionCode>127</versionCode>', ('<versionCode>' + str(version) + '</versionCode>').encode())
        if files['Manifest.xml'] == original:
            raise RuntimeError('Own widget version template changed.')
        files['lib/Pdfm.Pointer.Ead06388.dll'] = (HERE / 'build/Pdfm.Pointer.Ead06388.dll').read_bytes()
        archive = self.folder / ('home-input-v' + str(version) + '.widget')
        with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items(): z.writestr(name, data)
        self.stage = '/sdcard/Download/pfdm-' + self.s.id + '.widget'
        self.digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.s.adb_run('push', str(archive), self.stage)
        if self.s.shell('sha256sum', self.stage).split()[0] != self.digest:
            raise RuntimeError('Own widget transport hash mismatch.')
        # Home discovers managed widget assemblies during startup. Install
        # first, then restart once, as in the established widget procedure.
        self.broadcast('install'); self.installed = True; self.installed_at = time.monotonic()
        self.version = version; self.staged = True
        self.report['staged_install'] = True

    def _after_install(self, mode, confirm, version):
        current=self.s.shell('pidof',HOME,check=False)
        reuse=current.isdecimal() and self.resident(current)
        if reuse:
            self.home_pid=current
        else:
            self._start_home()
        self.report['reused_resident']=reuse
        self.report['home_pid'] = self.home_pid; self.save()
        self.wait_receiver(adopt=True)
        windows=current_windows(self.s.shell('dumpsys','window',timeout=4))
        if 'mTopFocusedDisplayId=0' in windows and not getattr(self.s, 'reconnect_window', None):
            # Restarting Home while a native game is paused can yield VR focus
            # back to that game. The real Home key restores the Home overlay;
            # directly launching com.yvr.main instead opens it as a 2D app.
            self.s.shell('input','keyevent','3')
        self.broadcast('open')
        try:
            # A reused Home that answers does so at once; one that does not (left by a failed start) used to cost
            # about 34 s of waiting before the cold start below.
            if confirm is None and reuse:self.wait_ack(mode, 8)
            elif confirm is None:self.confirm_open(mode)
            else:
                # A caller with its own confirmation (an energy profile,
                # immersion, a Home read) never fell back to the cold start below, so a resident Home whose widget had
                # stopped answering cost 60 s and failed ("Home did not confirm the profile").
                if reuse and not self.answers(READS_MODE_SECONDS):
                    raise HomeAckTimeout('The resident Home did not read the new mode.')
                confirm()
        except HomeAckTimeout:
            # A Home process left by a failed Cursor start still matches the resident
            # record, and the old widget never acks the new mode. One cold start
            # replaces that process; the next start must not need a second try.
            if not reuse:
                raise
            if self._retry_after_tracking_repair(mode, confirm):
                self.remember_resident()
                self.report.update(home_pid=self.home_pid, version=version, library=self.library)
                self.close_widget_window()
                self.save()
                return self
            self.report['resident_reuse_failed']=self.home_pid
            self._start_home()
            self.report['home_pid']=self.home_pid
            self.save()
            self.wait_receiver(adopt=True)
            self.broadcast('open')
            if confirm is None:self.confirm_open(mode)
            else:confirm()
        self.remember_resident()
        self.report.update(home_pid=self.home_pid, version=version, library=self.library)
        self.close_widget_window()
        self._reopen_2d_windows()
        self.save()
        return self

    def close(self):
        # A second close finds nothing left to remove; it must not report the files it already removed as missing.
        if getattr(self, 'cleaned', False): return
        errors = []
        text = '/sdcard/Download/pfdm-home-text-' + self.token
        (self.folder / 'text.pending').unlink(missing_ok=True)
        try:
            self.s.identity()
        except Exception as exc:
            errors.append(str(exc))
            self.report['cleanup_errors'] = errors; self.save()
            raise RuntimeError('; '.join(errors))
        # Remove the text scratch files and verify/remove our stage and config files in one shell round-trip.
        # Removing CONFIG before the widget remove broadcast lets Home write its restored ack while the broadcast runs.
        checks = [(path, digest) for path, digest in ((self.stage, self.digest), (CONFIG, self.config_digest)) if digest]
        try:
            parts = ['rm -f ' + ' '.join(shlex.quote(text + ext) for ext in ('.cmd', '.tmp', '.ack'))]
            for path, digest in checks:
                qpath = shlex.quote(path)
                qdigest = shlex.quote(digest + ' ')
                parts.append(
                    f'h=$(sha256sum {qpath} 2>/dev/null); '
                    f'case "$h" in {qdigest}*) rm -- {qpath} && echo "PFDM_RM_OK {path}" || echo "PFDM_RM_ERR {path}" ;; '
                    f'*) echo "PFDM_HASH_MISMATCH {path}" ;; esac'
                )
            out = set((self.s.shell('\n'.join(parts)) or '').splitlines())
            for path, _digest in checks:
                if 'PFDM_RM_OK ' + path not in out:
                    if 'PFDM_HASH_MISMATCH ' + path in out:
                        errors.append('A file the Manager put on the headset was changed by another program, so it was left in place (' + path + ').')
                    else:
                        errors.append('Could not remove ' + path)
        except Exception as exc:
            errors.append('Home file cleanup: ' + str(exc))
        if self.installed:
            try: self.broadcast('remove', verify_identity=False)
            except Exception as exc: errors.append('widget remove: ' + str(exc))
        self.report['cleanup_errors'] = errors; self.save()
        if errors: raise RuntimeError('; '.join(errors))
        self.cleaned = True

def cpu_level_field(level):
    """None keeps today's six-field file; 0..4 is the held Home CPU level."""
    if level is None:
        return None
    if type(level) is not int or not 0 <= level <= 4:
        raise ValueError('Home CPU level must be an integer 0..4 or None.')
    return str(level)

CPU_CAPS = (691200, 960000, 1094400, 1228800, 1382400, 1516800, 1651200, 1920000, 2054400, 2208000, 2361600)


def mode_text(serial, boot, token, mode, library, cpu_level=None, cpu_cap=None, gpu_level=None, gpu_cap=None, keep=False, render_scale=None,
              read=False, immersion=None):
    import re as _re
    if not isinstance(token, str) or not _re.fullmatch(r'[0-9a-f]{32}', token):
        raise ValueError('Invalid Home session token.')
    if not isinstance(library, str) or not _re.fullmatch(r'/data/app/[A-Za-z0-9_~=+-]+/pt\.pfdm\.standaloneinput-[A-Za-z0-9_~=+-]+/lib/arm64/libpfdm_standalone\.so', library):
        raise ValueError('Invalid Home input library path.')
    fields = [serial, 'D3_4.7.0.190', boot, token, mode, library]
    if immersion is not None:
        # Immersion Adjustment set live through Home's own EnvironmentSystem (PFDM_HOME_IMMERSION SET); nothing else.
        if read or any(value is not None for value in (cpu_level, cpu_cap, gpu_level, gpu_cap, render_scale)) or keep:
            raise ValueError('An immersion request carries no other values.')
        if not (immersion == 'max' or (type(immersion) is int and 0 <= immersion <= 9)):
            raise ValueError('Immersion is a level 0..9 or max.')
        return '|'.join(fields + ['i' + str(immersion)]) + '\n'
    if read:
        # A read request: Home logs its GPU limits and eye picture once (PFDM_HOME_PERF READ) and applies nothing.
        if any(value is not None for value in (cpu_level, cpu_cap, gpu_level, gpu_cap, render_scale)) or keep:
            raise ValueError('A read request carries no values.')
        return '|'.join(fields + ['?']) + '\n'
    level = cpu_level_field(cpu_level)
    if gpu_level is not None:
        # Trial: the maker's GPU level 0..5, held and restored together with the CPU level.
        if level is None or type(gpu_level) is not int or not 0 <= gpu_level <= 5:
            raise ValueError('A GPU level needs a CPU level and must be an integer 0..5.')
        level += 'g' + str(gpu_level)
    if cpu_cap is not None:
        # Trial: a lower CPU maximum in kHz, held together with a level and restored with it.
        if level is None or type(cpu_cap) is not int or cpu_cap not in CPU_CAPS:
            raise ValueError('A CPU maximum needs a CPU level and one of the frequencies the headset lists.')
        level += '@' + str(cpu_cap)
    if gpu_cap is not None:
        # Trial: a lower GPU maximum in Hz, as the headset's own GPU files list it.
        if level is None or type(gpu_cap) is not int or not 10000000 <= gpu_cap <= 9999999999:
            raise ValueError('A GPU maximum needs a CPU level and a frequency in Hz.')
        level += '~' + str(gpu_cap)
    if render_scale is not None:
        # Trial: Home's eye-texture scale in percent (XRSettings.eyeTextureResolutionScale), held and restored with the level.
        if level is None or type(render_scale) is not int or not 50 <= render_scale <= 100:
            raise ValueError('A render scale needs a CPU level and must be an integer percentage 50..100.')
        level += '*' + str(render_scale)
    if keep:
        # Trial: leave the profile applied when the session ends.
        if level is None:
            raise ValueError('Keeping a profile needs a CPU level.')
        level += '!'
    if level is not None:
        fields.append(level)
    return '|'.join(fields) + '\n'

def parse_ack(raw, token, pid, mode=None):
    fields = raw.strip().split('|')
    if len(fields) not in (6,8) or fields[:3] != ['PFDM_HOME_MODE1', token, str(pid)]:
        return None
    selected, actual, baseline = fields[3:6]
    if selected not in ('hand', 'cursor', 'idle', 'restored') or (mode and selected != mode):
        return None
    if actual not in ('0','1','2') or baseline not in ('0','1','2'):
        return None
    if actual != ('1' if selected == 'hand' else baseline):
        return None
    extra={}
    if len(fields)==8:
        if not fields[6].lstrip('-').isdecimal() or fields[7] not in ('-1','0','1'):return None
        extra={'focus_pid':int(fields[6]),'panel_gained':int(fields[7])}
    return {**extra,'session': token, 'pid': str(pid), 'mode': selected,
            'actual': int(actual), 'baseline': int(baseline)}


def parse_gpu_samples(text, token):
    """PFDM_HOME_GPU1|token|ms,hz,busy;...|end -> [{'home_ms', 'hz', 'busy_percent'}]; partial or foreign files give []."""
    parts = text.strip().split('|')
    if len(parts) != 4 or parts[0] != 'PFDM_HOME_GPU1' or parts[1] != token or parts[3] != 'end':
        return []
    samples = []
    for item in filter(None, parts[2].split(';')):
        fields = item.split(',')
        if len(fields) != 3 or not fields[0].isdecimal():
            return []
        samples.append({'home_ms': int(fields[0]), 'hz': int(fields[1]) if fields[1].isdecimal() else None,
                        'busy_percent': int(fields[2]) if fields[2].isdecimal() else None})
    return samples
