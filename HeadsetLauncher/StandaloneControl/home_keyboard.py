"""Window-local Home keyboard, preserving the existing Android text mapping."""
from window_dump import current_windows
import base64
import json
import queue
import re
import shlex
import subprocess
import threading
import time
import unicodedata
import uuid
from pathlib import Path
import session_resources

# The live view's helper also pastes one piece of text and exits (euro, emoji: no Android key map types them).
PASTE_JAR=Path(__file__).resolve().parent/'build'/'pfdm-winstream.jar'

# What is said when a typing command did not end: its own error holds the text (a password included).
NO_ANSWER='The headset did not answer while typing. Check the field before typing again.'
MEDIA={'volume_up':24,'volume_down':25,'play_pause':85,'stop':86,'next':87,'previous':88,'rewind':89,'forward':90}
DEAD_KEYS={'́':'KEYCODE_E','̀':'KEYCODE_GRAVE','̂':'KEYCODE_I','̃':'KEYCODE_N','̈':'KEYCODE_U'}

def dead_keys(char):
    # Same generic Android key map proved by the original Home mouse host.
    if char in 'çÇ':return ['keycombination KEYCODE_ALT_RIGHT '+('KEYCODE_SHIFT_LEFT ' if char=='Ç' else '')+'KEYCODE_C']
    parts=unicodedata.normalize('NFD',char)
    if len(parts)!=2 or parts[1] not in DEAD_KEYS or not parts[0].isascii() or not parts[0].isalpha():return None
    base='KEYCODE_'+parts[0].upper()
    return ['keycombination KEYCODE_ALT_RIGHT '+DEAD_KEYS[parts[1]],'keycombination KEYCODE_SHIFT_LEFT '+base if parts[0].isupper() else 'keyevent '+base]

def text_commands(items):
    """Shell input commands; characters no Android key map types become ('paste', text) items (for example
    the euro in an Android window)."""
    commands=[];text='';unsupported=[]
    def flush():
        nonlocal text
        if text:
            # Split between literal '%' and 's' so Android's `input text` never decodes literal '%s' as a space.
            for part in re.split(r'(?<=%)(?=s)',text):
                commands.append('text '+shlex.quote(part.replace(' ','%s')))
            text=''
    for kind,value in items:
        if kind=='text':
            if value.isascii():text+=value;continue
            flush();keys=dead_keys(value)
            if keys:commands+=keys
            elif commands and isinstance(commands[-1],tuple):commands[-1]=('paste',commands[-1][1]+value)
            else:commands.append(('paste',value))
        elif kind=='key':
            if value not in (61,66,67,112):raise ValueError('Unsupported Home editing key.')
            flush();commands.append('keyevent '+str(value))
        else:raise ValueError('Unknown text event.')
    flush();return commands,unsupported

def focused_display(activities,windows):
    windows=current_windows(windows)
    activities=activities.split('\nActivityTaskSupervisor state:',1)[0]
    focused=re.findall(r'(?m)^\s*mTopFocusedDisplayId=(\d+)\s*$',windows)
    if len(focused)!=1 or focused[0]=='0':raise ValueError('Text needs an Android window with its own display.')
    matches=[]
    for block in re.split(r'(?m)(?=^Display #\d+ \(activities)',activities):
        header=re.match(r'Display #(\d+) \(activities',block)
        if header and header[1]==focused[0]:
            packages=re.findall(r'(?m)^\s+\* Hist\s+#\d+: ActivityRecord\{[^\n]*\bu0 ([\w.]+)/',block)
            if packages and packages[0]!='com.yvr.spatialhome':matches.append(int(header[1]))
    if len(matches)!=1:raise ValueError('First focus a field in an Android window.')
    return matches[0]

IME_SHOWN=re.compile(r'(?m)^\s*mInputShown=true\b')

class HomeKeyboard:
    # Letters sent while the headset keyboard was still opening were lost ("beat" arrived as "at"). The keyboard
    # sometimes opens 2-3 s after the click, so a 2 s wait still dropped the word.
    IME_WAIT=5.0;TYPING_PAUSE=2.0

    def __init__(self,session,widget,folder):
        self.s=session;self.widget=widget;self.folder=folder;self.last_text=0
        self.events=queue.Queue(maxsize=512);self.end=threading.Event();self.thread=None
        self.report={'batches':[],'discarded':[]};self.closed=False

    def start(self):
        self.thread=threading.Thread(target=self._run,daemon=True);self.thread.start();return self

    def submit(self,kind,value=None):
        if self.closed:return
        if kind not in ('text','key','media','home'):raise ValueError('Unknown Home keyboard event.')
        try:self.events.put_nowait((kind,value,self.s.input_generation))
        except queue.Full:self.s.status('Text discarded: keyboard queue full.')

    def _guard(self,generation):
        if self.end.is_set() or self.s.closed or not self.s.input_ready or self.s.mode!='cursor' or generation!=self.s.input_generation:
            raise ValueError('Focus changed; keyboard batch discarded without retry.')
        self.s.identity()

    def _field_waiting(self):
        try:
            return (not self.s.closed and self.s.input_ready and self.s.mode=='cursor'
                    and bool(IME_SHOWN.search(self.s.shell('dumpsys','input_method',timeout=3) or '')))
        except Exception:
            return False

    def _wait_for_keyboard(self):
        """The first letters after a pause go only once the headset keyboard is shown, for up to IME_WAIT."""
        until=time.monotonic()+self.IME_WAIT
        while True:
            try:
                if IME_SHOWN.search(self.s.shell('dumpsys','input_method',timeout=3) or ''):return True
            except (subprocess.TimeoutExpired,TimeoutError):
                pass
            if time.monotonic()>=until or self.end.wait(.2):return False

    def _run(self):
        last=0
        while not self.end.is_set():
            try:first=self.events.get(timeout=.05)
            except queue.Empty:continue
            self.end.wait(max(0,.15-(time.monotonic()-last)))
            items=[first]
            while len(items)<16:
                try:items.append(self.events.get_nowait())
                except queue.Empty:break
            try:
                generation=first[2];accepted={generation}
                if generation!=self.s.input_generation and self._field_waiting():
                    # The session followed the app in front while a text field there has the headset keyboard
                    # open (for example «b» arrived and «eat» was dropped): the letters belong to that field.
                    generation=self.s.input_generation;accepted.add(generation)
                self._guard(generation)
                if any(g not in accepted for _,_,g in items):raise ValueError('Batch from another generation discarded.')
                typed=[]
                for kind,value,_ in items:
                    if kind in ('text','key'):typed.append((kind,value))
                    elif kind=='home':self.widget.broadcast('grid')
                    else:
                        if value not in MEDIA:raise ValueError('Unknown media key.')
                        self.s.shell('input','keyevent',MEDIA[value],timeout=3)
                if typed:
                    activities=self.s.shell('dumpsys','activity','activities',timeout=3)
                    windows=current_windows(self.s.shell('dumpsys','window',timeout=3))
                    home=(re.search(r'(?m)^\s*mTopFocusedDisplayId=2\s*$',windows) and
                          re.search(r'(?m)^\s*mCurrentFocus=Window\{[^\n]* com\.yvr\.spatialhome/',windows))
                    if home:
                        self._guard(generation)
                        self.report['batches'].append(self.widget.type_home(typed))
                        continue
                    display=focused_display(activities,windows)
                    commands,unsupported=text_commands(typed)
                    if any(k=='text' for k,_ in typed) and time.monotonic()-self.last_text>self.TYPING_PAUSE:
                        shown=self._wait_for_keyboard()
                        if not shown:self.s.status('Click the text field in the picture first, then type.')
                        if not self.end.is_set() and not self.s.closed and self.s.input_ready and self.s.mode=='cursor':
                            # The click that opened the keyboard can also move the session on to the app in front
                            # (a new input generation); the letters were typed for that field, so they follow it.
                            generation=self.s.input_generation
                            display=focused_display(self.s.shell('dumpsys','activity','activities',timeout=3),
                                                    current_windows(self.s.shell('dumpsys','window',timeout=3)))
                    self._guard(generation)
                    self._send(display,commands)
                    if any(k=='text' for k,_ in typed):self.last_text=time.monotonic()
                    self.report['batches'].append({'chars':sum(len(v) for k,v in typed if k=='text'),'keys':sum(k=='key' for k,_ in typed),'display':display,'unsupported_count':len(unsupported)})
                    if unsupported:self.s.status('Some characters have no Android keyboard mapping.')
            except Exception as exc:
                # A command that did not end tells itself whole, and what was typed is in it.
                said=NO_ANSWER if isinstance(exc,subprocess.TimeoutExpired) else str(exc)
                self.report['discarded'].append(said);self.s.status('Keyboard: '+said)
            last=time.monotonic()

    def _send(self,display,commands):
        """Runs of key commands in one shell call; each ('paste', text) through the clipboard helper, in order."""
        keys=[]
        def flush():
            if keys:self.s.shell(' ; '.join('input -d '+str(display)+' '+c for c in keys),timeout=5+len(keys));keys.clear()
        for command in commands:
            if isinstance(command,tuple):flush();self._paste(display,command[1])
            else:keys.append(command)
        flush()

    def _paste(self,display,text):
        token='0'+uuid.uuid4().hex[:7]
        remote='/data/local/tmp/pfdm-window-'+token+'.jar'
        receipt=session_resources.begin(self.s,'window',token,[PASTE_JAR])
        try:
            self.s.adb_run('push',str(PASTE_JAR),remote)
            reply=self.s.shell('CLASSPATH=%s app_process / pfdm.WinStream paste %d %s resource=%s'
                               %(remote,int(display),base64.b64encode(text.encode('utf-8')).decode('ascii'),token),timeout=15)
        finally:
            if receipt is not None:session_resources.finish(self.s,receipt)
            else:self.s.shell('rm','-f',remote,check=False)
        if 'WINSTREAM_PASTE_OK' not in (reply or ''):raise ValueError('The headset did not take the pasted characters.')

    def close(self):
        if self.closed:return
        self.closed=True;self.end.set()
        # One bounded original Android batch may be in flight. Finish it before
        # restoring the owner; queued input is never delivered after Stop.
        if self.thread and self.thread is not threading.current_thread():self.thread.join()
        (self.folder/'keyboard.json').write_text(json.dumps(self.report,indent=2),encoding='utf-8')
