"""One display-0 H.264 stream across Home, Android windows and native apps.

Mode changes gate input until a subsequently captured frame arrives; they do
not restart the encoder or substitute periodic screenshots for cursor video.

With follow_display, the stream is reopened on session.video_display whenever
that changes (Home on display 2, immersive apps on display 0).

The picture comes from one of two mirrors (session.video_engine): 'standard', a copy of the headset screen
(DirectVideo), or 'clean', the headset's own straight picture of the eye (CleanVideo). The Raw mirror
falls back to the Standard one by itself when it cannot start, after it stopped and could not come back, and while
the Home shows the room in 3DoF with immersion 0, which the Clean mirror draws black.
"""
import json
import re
import subprocess
import threading
import time
from direct_video import DirectVideo
from media_components import VideoComponentMissing
from stereo_view import checked_view

ENGINES = ('standard', 'clean')
# Anyone who never chose a mirror gets the Clean one. Standard stays a choice,
# the picture around the Home when the room is wanted, and the fallback when the Clean mirror's service fails.
DEFAULT_ENGINE = 'clean'


def engine_from_options(options):
    """The mirror a session's options ask for; Clean when they hold no choice."""
    engine = (options or {}).get('video_engine')
    return engine if engine in ENGINES else DEFAULT_ENGINE
HOME_PACKAGES = ('com.yvr.spatialhome', 'com.yvr.main')
ROOM_CHECK_SECONDS = 5.0
RETRIES = 3              # the Clean mirror reopens this many times after it stops, then the Standard mirror takes over
RETRY_WINDOW = 60.0
RETIRE_WAIT_SECONDS = 15.0   # a new Clean picture waits this long at most for an old one still stopping
CALM_RETRY_SECONDS = 300.0   # after giving up, the Clean mirror is tried again once things have been calm this long
AWAKE_CHECK_SECONDS = 5.0
STILL_SECONDS = 8.0          # the Standard mirror with no new picture: ask whether the headset sleeps
NATIVE_CHECK_SECONDS = 5.0
# A Clean mirror that shows only black for this long, in its first minute and with the headset awake, is linked again by
# itself (after a headset restart the runtime kept drawing black until the person switched Standard -> Clean).
# At most BLACK_RELINKS times in a row; a picture that shows anything gives the budget back.
BLACK_SECONDS = 6.0
BLACK_WINDOW_SECONDS = 60.0
BLACK_RELINKS = 2
BLACK_RETRY = 'The Raw mirror showed only black; trying again…'
# The headset can stay in its camera view across app exit and sleep. Leave that choice to the wearer.
BLACK_EXPLAINED = ('The Raw mirror still shows only black. If you switched to the cameras with the top button, '
                   'double-press it again to return. Face the menus or choose Standard mirror to see the camera view.')
# The headset can go to sleep during a session (Pause apps if I take the headset off was ticked and it had been worn
# and set down); the window used to keep an old picture with no word.
ASLEEP_NOTICE = ('The headset went to sleep, so the picture stopped. Wake it with the "Wake headset" button in the main window, '
                 'or put it on.')
AWAKE_AGAIN = 'The headset is awake again; the picture is back.'
# The headset gives its clean picture to one program at a time. ADBora and the headset's own casting take it from us.
TAKEN_NOTICE = ('Another program is mirroring or casting the headset and took the picture, so the Standard mirror is shown. '
                'The Raw mirror comes back when the other one stops.')
TAKEN_GUEST_NOTICE = 'Another program is mirroring or casting the headset and took the picture. Stop it to see the picture here.'
TAKEN_OVER = 'The other program stopped, so the Raw mirror is back.'
TAKEN_CHECK_SECONDS = 3.0
ON_PICTURE_SECONDS = 12.0   # a notice over the picture goes away by itself: the picture under it is in use
# The headset fell behind with the pictures asked (steady_picture): the Raw mirror asks for fewer, and for the usual number
# again once the app in front runs at full speed. When even the fewest are too many, Standard is shown.
SLOWER_NOTICE = 'The headset is busy, so the mirror asks it for fewer pictures.'
BUSY_NOTICE = ('The headset is too busy for the Raw mirror, so the Standard mirror is shown. '
               'The Raw mirror is tried again in a while.')
FASTER_SECONDS = 60.0        # how often that is looked at; twice as long each time it was too soon
KEEPS_UP = .9                # the app's pictures a second against the headset's refresh rate
FASTER_LONGEST_SECONDS = 900.0


def room_needs_standard(tracking, immersion, foreground):
    """True when the Raw mirror would draw the Home's room black: 3DoF, immersion 0 and the Home in front."""
    return tracking == '0' and immersion in ('0', 'null', '') and foreground in HOME_PACKAGES


def front_package(activities):
    """The package in front on the headset's primary display, or None when that is not one package."""
    primary = re.search(r'(?ms)^Display #0 .*?(?=^Display #\d+ |\Z)', activities)
    packages = set(re.findall(r'(?m)^\s*(?:topResumedActivity=|Resumed: )ActivityRecord\{\S+ u\d+ ([\w.]+)/', primary[0])) if primary else set()
    return packages.pop() if len(packages) == 1 else None


class FollowingVideo:
    def __init__(self,session,*,follow_display=False,view='2d',engine=None):
        self.session=session;self.inner=None;self.error=None
        self.follow_display=follow_display;self.display=0
        self.view=checked_view(view);self.pair_requested=(self.view=='half_sbs');self.capture_pair=False
        self.closed=False;self.sequence=0;self._latest=None;self.seen=None;self.polled=0.0
        self.lock=threading.RLock();self.end=threading.Event();self.thread=None
        self.report={'streams':[]}
        self.reopen_requested=False
        engine=engine or getattr(session,'video_engine',None) or DEFAULT_ENGINE
        if engine not in ENGINES:raise ValueError('Unknown mirror: '+repr(engine))
        if self._clean_only() and engine!='clean':raise ValueError('Guest mirroring during PC VR Direct uses only the Raw mirror.')
        # The mirror chosen in section 1, and the one showing now (it differs after a fallback).
        self.chosen=engine;self.engine=engine
        self.room_standard=False;self.room_checked=0.0;self.room_clear=0
        self.taken=False;self.taken_checked=0.0   # another program has the headset's clean picture
        self.least_divider=1;self.too_busy=False           # see _ask_less
        self.slower_at=None;self.slower_package=None;self.keeps_up_checked=0.0;self.faster_seconds=FASTER_SECONDS
        self.steady_before=None     # what the mirror that fell behind knew about its two views
        self.on_picture=None      # (text, until): a notice shown over the picture for a while
        self.failures=[];self.gave_up=False
        # (first sequence, picture -> Home cursor mapping) for every stream, so a click maps with its own picture's geometry.
        self.projections=[]
        # The latest note for the window's status line (text, monotonic time); the window shows it once.
        self.notice=None
        # A mirror change asked from the window, timed from the click to the new mirror's first picture.
        self.switching=None;self.last_picture_at=None;self.retiring=[]
        self.gave_up_at=None;self.starting=None;self.awake_checked=0.0;self.report_dirty=False
        self.first_open=True   # the session's first picture: the headset was woken a moment ago
        self.black_relinks=0;self.black_checked=0.0;self.black_explained=False
        self.asleep_said=False   # ASLEEP_NOTICE was said and the picture has not come back since
        self.native_texture=None;self.native_checked=0.0;self.native_package=None

    def _clean_only(self):
        return bool(getattr(self.session,'guest',False))

    def _want_pair(self):
        if self.engine=='clean':return self.view=='half_sbs'
        return self.display==0 or self.pair_requested

    def reopen(self):
        """Start the stream again with the session's current video options (the window lowers the frame rate this way)."""
        self.native_texture=None;self.native_checked=0.0
        self.reopen_requested=True

    def _say(self,text):
        with self.lock:
            self.notice=(text,time.monotonic())
            self.report.setdefault('notices',[]).append({'at':time.time(),'text':text})

    def _say_on_picture(self,text):
        """Said in the status line and, for a while, over the picture: the side panels can be closed."""
        self._say(text)
        self.on_picture=(text,time.monotonic()+ON_PICTURE_SECONDS)

    def _failure(self,record):
        with self.lock:self.failures.append(record)

    def _write_report(self):
        """following-video.json. The report is changed by several threads (the follower, the window's pulls, the retiring
        of an old mirror): it is serialized under the lock, and the file is written outside it."""
        with self.lock:text=json.dumps(self.report,indent=2)
        (self.session.output/'following-video.json').write_text(text,encoding='utf-8')

    def _new_stream(self):
        if self.engine=='clean':
            from clean_video import CleanVideo
            view='half_sbs' if self.capture_pair else '2d'
            if self._clean_only():
                from session import guest_video_options
                opts=guest_video_options(getattr(self.session,'video_options',None),view=view)
                return CleanVideo(self.session,view=view,max_size=opts['max_size'])
            if self._is_native() and self.native_texture is not None:
                return CleanVideo(self.session,view=view,app_texture=self.native_texture,least_divider=self.least_divider,before=self.steady_before)
            return CleanVideo(self.session,view=view,least_divider=self.least_divider,before=self.steady_before)
        if self._clean_only():
            raise RuntimeError('Guest mirroring during PC VR Direct uses only the Raw mirror.')
        options={'capture_pair':True,'view':self.view} if self.capture_pair else {'capture_pair':False}
        return DirectVideo(self.session,display_id=self.display,**options)

    def _open(self):
        # The slow stop/start runs outside the lock: the window polls latest().
        with self.lock:
            previous=self.inner
            self.display=self.session.video_display if self.follow_display else 0
            engine=self._engine_now()
            # A change of mirror opens the new one beside the old one, which keeps the window's picture until the new
            # one has its own (the two run together). Two Clean pictures cannot: the
            # runtime draws into one surface, so a Clean mirror reopening, and any Standard change, stop first.
            overlap=(previous is not None and previous.engine!=engine and not previous.error and not previous.closed
                     and getattr(previous,'engine',None) in ENGINES)
            before=(self.engine,self.capture_pair)
            self.engine=engine;self.capture_pair=self._want_pair()
            if not overlap:
                self.session.video_ready=False
                self.inner=None;self._latest=None;self.seen=None
        switch=self.switching
        if switch is not None:switch.update(overlap=overlap,opening_at=time.monotonic())
        if previous and not overlap:previous.stop()
        current=self._new_stream()
        with self.lock:self.starting=current
        try:
            # The runtime draws one Clean picture: an old one still stopping (a quick Clean -> Standard -> Clean) ends first.
            if current.engine=='clean':self._wait_retiring_clean()
            first_open,self.first_open=self.first_open,False
            try:current.start()
            except Exception as first:
                # Started right after the headset wakes, the Clean mirror can send no picture in its 8 s; one more attempt
                # before the Standard mirror takes over. Only for the session's first picture: a Clean mirror with no picture of its
                # own (loading, no 6DoF) falls back in 8 s, not 16.
                if isinstance(first,VideoComponentMissing) or current.engine!='clean' or not first_open or 'sent no clean picture' not in str(first) or self.closed:raise
                self._failure({'at':time.time(),'stage':'start','engine':'clean','error':str(first),'retried':True})
                current=self._new_stream()
                with self.lock:self.starting=current
                self._wait_retiring_clean()
                current.start()
        except Exception as exc:
            with self.lock:self.starting=None
            if self.closed:return
            # PyAV is not on this PC: no mirror can start, so the Standard one is not tried and the person is told why.
            if isinstance(exc,VideoComponentMissing):raise
            if self._clean_only():
                self._failure({'at':time.time(),'stage':'start','engine':current.engine,'error':str(exc)})
                raise
            if current.engine!='clean' and not overlap:raise
            self._failure({'at':time.time(),'stage':'start','engine':current.engine,'error':str(exc)})
            if current.engine=='clean':
                # The Clean mirror did not start: the Standard mirror shows the headset instead.
                self.gave_up=True;self.gave_up_at=time.monotonic()
                self._say('The Raw mirror could not start, so the Standard mirror is shown.')
            else:
                self._say('The Standard mirror could not start; the Raw mirror stays.')
            if overlap:
                # The old mirror is still running: it stays.
                with self.lock:
                    self.engine,self.capture_pair=before
                    if switch is not None:
                        switch.update(failed=str(exc))
                        if self.switching is switch:self.switching=None
                return
            with self.lock:self.engine='standard';self.capture_pair=self._want_pair()
            current=self._new_stream()
            with self.lock:self.starting=current
            current.start()
        with self.lock:
            self.starting=None
            # The session stopped while this mirror started: it never becomes the picture.
            closing=self.closed
        if closing:
            current.stop()
            if overlap and previous is not None:previous.stop()
            return
        with self.lock:
            if self.capture_pair and current.engine!='clean':current.set_view(self.view)
            self.inner=current;self.error=None;self.seen=None
            # Input waits for the new mirror's first picture; the window keeps showing the last one until then.
            self.session.video_ready=False
            self.projections.append((self.sequence+1,current.home_point))
            del self.projections[:-8]
            if switch is not None:switch['swapped_at']=time.monotonic()
        if overlap:
            stopper=threading.Thread(target=self._retire,args=(previous,),daemon=True)
            self.retiring.append((stopper,previous));stopper.start()
        showing='clean' if current.engine=='clean' else 'standard'
        with self.lock:
            self.report['streams'].append({'display_id':self.display,'token':current.token,'engine':showing,
                'source':'SingleEyeCast H.264' if showing=='clean' else 'scrcpy H.264','capture_pair':self.capture_pair,'started':time.time()})
            self.report.update(chosen=self.chosen,engine=showing,failures=self.failures)
        if isinstance(getattr(self.session,'report',None),dict):self.session.report['mirror']={'chosen':self.chosen,'showing':showing}
        self._write_report()

    def _wait_retiring_clean(self):
        deadline=time.monotonic()+RETIRE_WAIT_SECONDS
        for stopper,stream in list(self.retiring):
            if getattr(stream,'engine',None)=='clean' and stopper.is_alive():
                stopper.join(timeout=max(0,deadline-time.monotonic()))
                if stopper.is_alive():raise RuntimeError('The previous Raw mirror is still stopping.')

    def _retire(self,stream):
        error=None
        try:clean=stream.stop()
        except Exception as exc:clean=False;error=str(exc)
        with self.lock:
            if error:self.report.setdefault('retire_errors',[]).append(error)
            self.report.setdefault('retired',[]).append({'token':stream.token,'engine':stream.engine,'clean':bool(clean),'at':time.time()})
            if not clean:self.report.setdefault('retire_errors',[]).append('Mirror %s did not confirm its stop.'%stream.token)

    def set_engine(self,engine):
        """The control window's mirror choice: Standard or Clean, changed while the session runs."""
        if engine not in ENGINES:raise ValueError('Unknown mirror: '+repr(engine))
        if self._clean_only() and engine!='clean':raise ValueError('Guest mirroring during PC VR Direct uses only the Raw mirror.')
        with self.lock:
            if engine==self.chosen and not self.gave_up and not self.taken and not self.too_busy and not self.room_standard:return False
            if engine=='standard' and self.engine=='standard':
                # Standard is already showing (the Clean one gave up, or the Home is in 3DoF): nothing to reopen.
                self.chosen=engine;self.gave_up=False;self.taken=False;self.too_busy=False;self.room_standard=False;self.session.video_engine=engine
                return False
            self.chosen=engine;self.gave_up=False;self.taken=False;self.too_busy=False;self.room_standard=False;self.room_clear=0;self.room_checked=0.0
            self.native_texture=None;self.native_checked=0.0
            self.session.video_engine=engine
            self.switching={'to':engine,'from':self.engine,'asked_at':time.monotonic()}
            self.reopen_requested=True
        return True

    def _engine_now(self):
        if self._clean_only():return 'clean'
        if self.chosen!='clean' or self.gave_up or self.taken or self.too_busy or self.room_standard:return 'standard'
        return 'clean'

    def start(self):
        self.session.previews.append(self)
        # The Home cursor maps each click with the mirror that drew the clicked picture.
        self.session.cursor_projection=self.home_point
        self._open()
        self.thread=threading.Thread(target=self._run,daemon=True);self.thread.start()
        return self

    def _read_room(self):
        """One cheap read of tracking and immersion; the foreground only when both are 0. Straight to adb, not the
        session's shell, so a slow reply never holds the controls."""
        s=self.session
        def shell(command,timeout=6):
            return subprocess.run([str(s.adb),'-s',s.endpoint,'shell',command],capture_output=True,text=True,
                encoding='utf-8',errors='replace',timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout
        values=shell('settings get system vr_tracking_enabled; settings get system SpatialHome_ImmersiveLeve').split()
        if len(values)!=2:return None
        tracking,immersion=values
        if tracking!='0' or immersion not in ('0','null'):return False
        return room_needs_standard(tracking,immersion,front_package(shell('dumpsys activity activities',timeout=8)))

    def _check_room(self):
        if self._clean_only():return
        # Tracking can be 3DoF only in a session that chose 3DoF in section 1: no reading otherwise. Once control is on in
        # such a session the reading goes on and finds 6DoF (control holds it), until control is off again.
        if getattr(self.session,'view_tracking','1')!='0' and not self.room_standard:return
        if self.chosen!='clean' or self.gave_up or time.monotonic()-self.room_checked<ROOM_CHECK_SECONDS:return
        self.room_checked=time.monotonic()
        try:needs=self._read_room()
        except Exception:return
        if needs is None:return
        if needs and not self.room_standard:
            self.room_standard=True;self.room_clear=0
            self._say('Showing the Standard mirror: in 3DoF the Raw mirror cannot show the room behind the Home.')
            self.reopen_requested=True
        elif not needs and self.room_standard:
            # Two readings in a row before going back, so a passing state does not swap the mirror twice.
            self.room_clear+=1
            if self.room_clear>=2:
                self.room_standard=False;self.room_clear=0
                self._say('Back to the Raw mirror.')
                self.reopen_requested=True

    def _taken_by_another(self,inner=None):
        """True when another program has the headset's clean picture, False when none has, None when that was not read.
        `inner` is our own Raw mirror, whose number does not count."""
        from clean_video import PROPERTY
        s=self.session
        try:
            reply=subprocess.run([str(s.adb),'-s',s.endpoint,'shell','echo PFDM=$(getprop '+PROPERTY+')=$(settings get system cast_flv)'],
                capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=5,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout
        except Exception:return None
        found=re.search(r'PFDM=(-?\d*)=(\w*)',reply)
        if not found:return None
        if found[2]=='true':return True
        return found[1] not in ('','-1',str(getattr(inner,'display','')))

    def _picture_taken(self,inner):
        """Our Raw mirror went silent because another program took the picture: say so, and show Standard meanwhile."""
        if self._taken_by_another(inner) is not True:return False
        self._failure({'at':time.time(),'stage':'taken','engine':'clean','error':'Another program has the clean picture.'})
        self.report_dirty=True
        if self._clean_only():
            self._say_on_picture(TAKEN_GUEST_NOTICE);return False      # only the Raw mirror there: it goes on trying
        self.taken=True;self.taken_checked=time.monotonic()
        self._say_on_picture(TAKEN_NOTICE)
        self._open()
        return True

    def _check_taken(self):
        if not self.taken or time.monotonic()-self.taken_checked<TAKEN_CHECK_SECONDS:return
        self.taken_checked=time.monotonic()
        if self._taken_by_another() is False:
            self.taken=False
            self._say(TAKEN_OVER)
            self.reopen_requested=True

    def _ask_less(self,inner):
        """True when the mirror is opened again for another number of pictures: fewer when the headset fell behind, the
        usual number after a while or with another app in front."""
        now=time.monotonic()
        job=getattr(inner,'record_job',None)
        if job is not None and not job.done.is_set():return False      # a recording is not cut short for this
        if getattr(getattr(inner,'steady',None),'behind',False) is True:
            from clean_video import calmer_divider
            if self.least_divider==1 and self.slower_at is not None and now-self.slower_at<FASTER_SECONDS:
                self.faster_seconds=min(2*self.faster_seconds,FASTER_LONGEST_SECONDS)     # asked for more too soon
            divider=calmer_divider(inner.divider,inner.steady.rate)
            self._failure({'at':time.time(),'stage':'busy','engine':'clean','divider':inner.divider,
                           'pictures_a_second':round(inner.steady.rate,1),'next_divider':divider})
            self.steady_before=inner.steady
            self.slower_at=now;self.slower_package=getattr(self.session,'active_package',None);self.report_dirty=True
            if divider is None:
                self.too_busy=True;self._say_on_picture(BUSY_NOTICE)
            else:
                self.least_divider=divider;self._say(SLOWER_NOTICE)
            self._open()
            return True
        return self._ask_more()

    def _keeps_up(self):
        """True when the app in front draws a picture for (nearly) every refresh of the headset, by the runtime's own count
        each second; None when it does not say."""
        s=self.session
        try:
            log=subprocess.run([str(s.adb),'-s',s.endpoint,'shell',"logcat -d -t 2500 | grep 'CompositorMonitor: fps' | tail -3"],
                capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=8,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout
        except Exception:return None
        counts=[(float(fps),float(rate)) for fps,rate in re.findall(r'CompositorMonitor: fps:([\d.]+),.*?\bdrr:([\d.]+)',log)]
        return all(fps>=KEEPS_UP*rate for fps,rate in counts) if counts else None

    def _ask_more(self):
        if self.slower_at is None or not (self.too_busy or self.least_divider>1):return False
        other_app=getattr(self.session,'active_package',None)!=self.slower_package
        now=time.monotonic()
        if not other_app:
            if now-self.slower_at<self.faster_seconds or now-self.keeps_up_checked<FASTER_SECONDS:return False
            self.keeps_up_checked=now
            if self._keeps_up() is not True:return False      # asking for more would only bring the gaps back
        else:self.faster_seconds=FASTER_SECONDS
        self.too_busy=False;self.least_divider=1;self.slower_at=now
        with self.lock:self.steady_before=getattr(self.inner,'steady',None) or self.steady_before
        self._open()
        return True

    def _stream_lost(self,why):
        """The Raw mirror stopped (its helper ended, or no picture for a while): open it again, up to RETRIES."""
        now=time.monotonic()
        self._failure({'at':time.time(),'stage':'running','error':why})
        recent=[f for f in self.failures if f['stage']=='running' and f['at']>time.time()-RETRY_WINDOW]
        if len(recent)>RETRIES:
            if self._clean_only():
                self.error='The Raw mirror stopped during PC VR Direct ('+str(why)+').'
                self.session.video_ready=False
                self._say('The Raw mirror stopped; close and start mirroring again to retry.')
                self.report_dirty=True
                return
            self.gave_up=True;self.gave_up_at=time.monotonic()
            self._say('The Raw mirror kept stopping, so the Standard mirror is shown.')
        else:
            self._say('The Raw mirror stopped; opening it again…')
        self._open()
        if self.engine=='clean':self._say('The Raw mirror is back.')

    def _awake(self):
        s=self.session
        reply=subprocess.run([str(s.adb),'-s',s.endpoint,'shell','dumpsys power | grep mWakefulness='],capture_output=True,text=True,
            encoding='utf-8',errors='replace',timeout=8,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout
        if 'mWakefulness=' not in reply:raise RuntimeError('The headset did not say whether it is awake.')   # Wi-Fi gone is not asleep
        return 'Awake' in reply

    def _silent_is_lost(self,inner):
        """A Raw mirror with no picture for a while is lost only while the headset is awake: asleep it slows to a few
        pictures a second or stops, and comes back by itself or is reopened once the headset wakes."""
        if inner.silent_for()<=inner.silence_limit():
            if self.asleep_said:
                self.asleep_said=False;self._say(AWAKE_AGAIN);self.report_dirty=True
            return False
        if time.monotonic()-self.awake_checked<AWAKE_CHECK_SECONDS:return False
        self.awake_checked=time.monotonic()
        try:awake=self._awake()
        except Exception:return False
        if not awake and not self.asleep_said:
            # Say once why the picture stopped; it comes back by itself when the headset wakes.
            self.asleep_said=True;self._say(ASLEEP_NOTICE);self.report_dirty=True
        return awake

    def _explain_still(self,inner):
        """The Standard mirror has no picture from a sleeping headset either, and just stood still. It is only said: the stream comes
        back by itself, so nothing is opened again from here. A still picture of an awake headset is normal and says nothing."""
        now=time.monotonic();since=self.last_picture_at
        if since is None:return
        if now-since<STILL_SECONDS:
            if self.asleep_said:
                self.asleep_said=False;self._say(AWAKE_AGAIN);self.report_dirty=True
            return
        if self.asleep_said or now-self.awake_checked<AWAKE_CHECK_SECONDS:return
        self.awake_checked=now
        try:awake=self._awake()
        except Exception:return
        if not awake:
            self.asleep_said=True;self._say(ASLEEP_NOTICE);self.report_dirty=True

    def _black_is_stuck(self,inner):
        """True when the Raw mirror's pictures have been black for BLACK_SECONDS in its first BLACK_WINDOW_SECONDS, the
        headset is awake and the relink budget is not used up. A picture that shows anything gives the budget back."""
        try:
            dark=float(inner.dark_for());age=float(inner.age())
        except (TypeError,ValueError,AttributeError):return False
        if dark<=0:
            if getattr(inner,'bright_seen',False) is True:
                if self.black_explained or (self.black_relinks and self.notice and self.notice[0] == BLACK_RETRY):
                    self._say('The Raw mirror is showing a picture again.')
                self.black_relinks=0
                self.black_explained=False
            return False
        if dark<BLACK_SECONDS or age>BLACK_WINDOW_SECONDS or self.black_relinks>=BLACK_RELINKS:return False
        if time.monotonic()-self.black_checked<AWAKE_CHECK_SECONDS:return False
        self.black_checked=time.monotonic()
        try:return self._awake()
        except Exception:return False

    def _relink_black(self,inner):
        # The decoder can receive a picture while the headset answers the power query.
        dark=inner.dark_for()
        if dark<BLACK_SECONDS:return
        self.black_relinks+=1
        self._failure({'at':time.time(),'stage':'black','engine':'clean','relink':self.black_relinks,
                       'error':'Only black pictures for %.1f s; linking the Raw mirror again (%d of %d).'%(dark,self.black_relinks,BLACK_RELINKS)})
        self._say(BLACK_RETRY)
        self.report_dirty=True
        self._open()

    def _explain_black(self,inner):
        """Once the relinks are used up and the picture is still black for BLACK_SECONDS, say why it can be right."""
        if self.black_explained or self.black_relinks<BLACK_RELINKS:return
        try:
            if float(inner.dark_for())<BLACK_SECONDS:return
        except (TypeError,ValueError,AttributeError):return
        self.black_explained=True
        self._say('The Raw mirror still shows only black. It shows what the headset draws while PC VR Direct is running.'
                  if self._clean_only() else BLACK_EXPLAINED)

    def _is_native(self):
        return (getattr(self.session,'video_options',None) or {}).get('max_size') in (0,'native')

    def _check_native_texture(self,inner):
        if self._clean_only() or self.engine!='clean' or not self._is_native():return
        pkg=getattr(self.session,'active_package',None)
        now=time.monotonic()
        if pkg==self.native_package and now-self.native_checked<NATIVE_CHECK_SECONDS:return
        self.native_package=pkg;self.native_checked=now
        import clean_video
        tex=clean_video.read_app_texture(self.session)
        if tex is None:return
        wanted=clean_video.picture_size('half_sbs' if self.capture_pair else '2d',0,app_texture=tex)
        if wanted!=(getattr(inner,'width',None),getattr(inner,'height',None)):
            self.native_texture=tex
            self.reopen_requested=True

    def _calm_retry(self):
        if (self.gave_up and self.chosen=='clean' and self.gave_up_at is not None
                and time.monotonic()-self.gave_up_at>CALM_RETRY_SECONDS):
            self.gave_up=False;self.gave_up_at=None;self._failure({'at':time.time(),'stage':'calm retry'})
            self.reopen_requested=True

    def _run(self):
        while not self.end.wait(.025) and not self.session.closed:
            try:
                if self.report_dirty:
                    self.report_dirty=False
                    self._write_report()
                self._calm_retry()
                self._check_room()
                self._check_taken()
                # One attempt per display change; a failed one stays reported.
                if self.reopen_requested:
                    self.reopen_requested=False;self._open()
                elif self.follow_display and self.display!=self.session.video_display:self._open()
                elif self.capture_pair!=self._want_pair():self._open()
                with self.lock:inner=self.inner
                if inner is not None and inner.engine=='clean' and not inner.closed:
                    if inner.error:
                        self._stream_lost(inner.error);continue
                    if inner.process is not None and inner.process.poll() is not None:
                        self._stream_lost('The Raw mirror helper ended: '+repr(inner.rows[-3:]));continue
                    if self._silent_is_lost(inner):
                        if self._picture_taken(inner):continue
                        self._stream_lost('No clean picture for %.1f s with the headset awake.'%inner.silent_for());continue
                    if self._black_is_stuck(inner):
                        self._relink_black(inner);continue
                    self._explain_black(inner)
                    if not self._clean_only() and self._ask_less(inner):continue
                    self._check_native_texture(inner)
                elif inner is not None and not getattr(inner,'error',None):
                    if self.too_busy and self._ask_more():continue
                    self._explain_still(inner)
                with self.lock:
                    if self.inner is None:continue
                    if self.inner.error:
                        self.error=self.inner.error;self.session.video_ready=False
                        continue
                    # The window pulls pictures itself, in order. This thread pulls only when no window is asking.
                    if time.monotonic()-self.polled>.5:self._pull()
            except Exception as exc:
                self.error=str(exc);self.session.video_ready=False

    def _pull(self):
        if self.capture_pair!=self._want_pair():return
        # Called with the lock held. Pictures arrive over Wi-Fi in bursts; shown strictly in order, the last of a burst
        # waited 33 to 64 ms (median) in this queue. Keeping only the two newest cut that to 11 to 14 ms and painted
        # about 24 pictures a second instead of 30 (measured over eight sessions).
        # A source without a queue (the test doubles, or a plain capture) gives its newest picture instead.
        # Advanced settings may choose every picture in order ('all') or only the newest ('newest').
        queue=(getattr(self.session,'video_options',None) or {}).get('queue','two')
        if queue!='all' and hasattr(type(self.inner),'take_recent'):frame=self.inner.take_recent(1 if queue=='newest' else 2)
        else:frame=self.inner.take() if hasattr(type(self.inner),'take') else self.inner.latest()
        if frame and frame[0]!=self.seen:
            self.seen=frame[0];self.sequence+=1
            self._latest=(self.sequence,frame[1],frame[2])
            now=time.monotonic()
            switch=self.switching
            if switch is not None and 'swapped_at' in switch:
                # The new mirror's first picture: how long from the click, and how long the window had no new picture.
                switch.update(first_picture_at=now,click_to_picture_s=round(now-switch['asked_at'],3),
                    still_picture_s=round(now-(self.last_picture_at or switch['asked_at']),3),engine=self.inner.engine)
                self.report.setdefault('switches',[]).append({k:v for k,v in switch.items() if not k.endswith('_at')})
                self.switching=None;self.report_dirty=True
                self._say('Raw mirror.' if self.inner.engine=='clean' else 'Standard mirror.')
            self.last_picture_at=now
            if frame[1]>=getattr(self.session,'input_changed_at',float('-inf')):
                self.session.video_ready=True

    def latest(self):
        with self.lock:
            self.polled=time.monotonic()
            if self.inner is not None and not self.inner.error:self._pull()
            return self._latest

    def home_point(self,sequence,u,v):
        """The Home cursor's (u, v) for a point of the picture with this sequence, with that picture's own mirror.
        None when the picture is from a stream that is no longer known."""
        with self.lock:
            projection=None
            for first,mapping in self.projections:
                if first<=sequence:projection=mapping
            if projection is None or sequence>self.sequence:return None
        return projection(u,v)

    def set_view(self,view):
        """Upgrade the one stream once; later 2D/SBS switches are client-only (the Raw mirror reopens: its 2D is a square eye)."""
        view=checked_view(view)
        with self.lock:
            if view==self.view:return
            self.view=view
            if view=='half_sbs':self.pair_requested=True
            self.session.video_ready=False;self._latest=None;self.seen=None
            if self.inner is not None and self.capture_pair and self.inner.engine!='clean':self.inner.set_view(view)

    def capture_source(self):
        with self.lock:
            if self.closed or self.inner is None:raise RuntimeError('Video is changing displays.')
            return self.inner.capture_source()

    def start_recording(self,stem,*,seconds=10):
        # Attach to this exact stream. A display replacement closes its clip;
        # recordings never silently join different source tokens.
        with self.lock:
            if self.closed or self.inner is None:raise RuntimeError('Video is changing displays.')
            return self.inner.start_recording(stem,seconds=seconds)

    def save_snapshot(self,stem):
        with self.lock:
            if self.inner is None:raise RuntimeError('Video is changing displays.')
            return self.inner.save_snapshot(stem)

    def stop(self):
        if self.closed:return True
        self.closed=True;self.end.set()
        if self.thread and self.thread is not threading.current_thread():self.thread.join(timeout=20)
        with self.lock:
            clean=self.inner.stop() if self.inner else True
            starting=self.starting
        # A mirror still starting when the session stopped (its start can outlast the join above).
        if starting is not None and starting.stop() is False:clean=False
        for stopper,_ in self.retiring:stopper.join(timeout=20)
        if self.report.get('retire_errors') or any(t.is_alive() for t,_ in self.retiring):clean=False
        try:self._write_report()
        except Exception:pass
        return bool(clean and (not self.thread or not self.thread.is_alive()))
