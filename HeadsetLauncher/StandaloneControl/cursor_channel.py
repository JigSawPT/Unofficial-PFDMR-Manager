"""Cursor alternative using the existing Home widget and TCP receipt protocol.

No Windows input injection, window creation or headset owner is started here.
The caller supplies the frame actually displayed and the original user edges.
"""
import importlib.util
import hashlib
import json
import queue
import re
import socket
import threading
import time
import uuid
import session_resources
from session import ROOT
from home_cursor_projection import home_cursor_point

def load_transport():
    path=ROOT/'HeadsetLauncher/Mouse/tcp-input.py'
    spec=importlib.util.spec_from_file_location('live_cursor_transport',path)
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result

def target_displays(activities,package):
    activities=activities.split('\nActivityTaskSupervisor state:',1)[0]
    matches=[]
    for block in re.split(r'(?m)(?=^Display #\d+ \(activities)',activities):
        header=re.match(r'Display #(\d+) \(activities',block)
        if header and re.search(r'(?m)^\s+\* Hist\s+#\d+: ActivityRecord\{[^\n]*\bu0 '+re.escape(package)+r'/',block):
            matches.append(int(header[1]))
    return sorted(set(matches))

class CursorChannel:
    def __init__(self,session):
        self.s=session;self.widget=session.home_widget;self.nonce=uuid.uuid4().hex
        self.runtime=json.loads((ROOT/'HeadsetLauncher/Mouse/runtime.json').read_text(encoding='utf-8'))['nonce']
        self.io=load_transport();self.listener=self.connection=self.tcp=None
        self.reverse=False;self.reverse_target=None;self.closed=False;self.error=None;self.retiring=False
        # True once the Home reported this cursor session ended cleanly (PFDM_RETIRED1 ... |1), asked or not.
        self.retired_clean=False
        self.route_receipt=None
        self.end=threading.Event();self.thread=None;self.events=queue.Queue(maxsize=32)
        self.wire=0;self.edge=0;self.pointer=None;self.down=None;self.active=False
        self.move_lock=threading.Lock();self.latest_move=None
        self.receipts=[];self.discarded=[];self.receipt_waits=[];self.pending_at=None;self.lifecycle=[]
        self.folder=self.s.output/('cursor-'+self.nonce);self.folder.mkdir()
        self.keyboard=None

    def _guard(self):
        if self.s.closed or self.s.follow_stop.is_set():
            raise self.io.UnsubmittedDrop('Cursor session is stopping.')
        if not self.s.input_ready:
            raise self.io.UnsubmittedDrop('Input is changing apps; cursor gesture discarded.')
        if self.s.active_package!='com.yvr.spatialhome' and not getattr(self.s,'manual_cursor_override',False):
            raise RuntimeError('Cursor is available only in Home and its Android windows.')

    def _control(self,text):
        data=(text+'\n').encode('ascii')
        self.connection.settimeout(.2)
        try:
            if self.connection.send(data)!=len(data):raise RuntimeError('Partial cursor control write; no replay.')
        finally:self.connection.setblocking(False)

    def _wait(self,prefix,seconds=4):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            matched=False
            for line in self.tcp.poll():
                if line.rstrip(b'\n')==prefix.encode('ascii'):matched=True
                else:self._receive(line)
            if matched:
                if prefix=='PFDM_RETIRED1|'+self.runtime+'|'+self.nonce+'|1':self.retired_clean=True
                return
            time.sleep(.01)
        raise RuntimeError('Home cursor lifecycle unconfirmed: '+prefix)

    def start(self):
        self._guard();self.s.identity()
        routes=self.s.adb_run('reverse','--list')
        if re.search(r'\btcp:29741\b',routes):raise RuntimeError('Home cursor TCP route is already in use.')
        self.listener=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        self.listener.bind(('127.0.0.1',0));self.listener.listen(1);self.listener.settimeout(4)
        self.reverse_target='tcp:'+str(self.listener.getsockname()[1])
        try:
            self.route_receipt=session_resources.begin(self.s,'reverse',self.nonce,reverse_target=self.reverse_target)
            self.s.adb_run('reverse','--no-rebind','tcp:29741',self.reverse_target);self.reverse=True
            self.widget.set_mode('cursor',wait=False)
            self.connection,peer=self.listener.accept();self.listener.close();self.listener=None
            if peer[0]!='127.0.0.1':raise RuntimeError('Home cursor peer is not loopback.')
            self.connection.settimeout(2)
            binding='|'.join(['PFDM_TCP_BIND1',self.runtime,self.s.serial,'D3_4.7.0.190',self.s.boot,self.widget.home_pid])
            self.connection.sendall((binding+'\n').encode('ascii'))
            lines=self.io.BoundedLines();received=[]
            while not received:
                part=self.connection.recv(1024)
                if not part:raise EOFError('Home cursor closed before binding.')
                received=lines.feed(part)
            if received!=[(binding.replace('PFDM_TCP_BIND1','PFDM_TCP_READY1',1)+'\n').encode('ascii')] or lines.partial:
                raise RuntimeError('Home cursor identity handshake differs.')
            self.tcp=self.io.TcpInput(self.connection,self.nonce,self._guard)
            self._control('PFDM_BEGIN1|'+self.runtime+'|'+self.nonce)
            self._wait('PFDM_BEGUN1|'+self.runtime+'|'+self.nonce)
            self.widget.wait_ack('cursor')
            from home_keyboard import HomeKeyboard
            self.keyboard=HomeKeyboard(self.s,self.widget,self.folder).start()
            self.thread=threading.Thread(target=self._run,daemon=True);self.thread.start()
            return self
        except Exception:
            self.close();raise

    def submit(self,kind,u,v,frame,delta=0):
        if self.closed or self.retiring or self.error:return
        if kind not in ('move','down','up','wheel','back','home','cancel'):raise ValueError('Unknown cursor event.')
        if kind!='cancel' and (frame is None or not 0<=u<1 or not 0<=v<1):return
        if kind=='move':
            with self.move_lock:self.latest_move=(u,v,frame)
            return
        try:self.events.put_nowait((kind,u,v,frame,delta))
        except queue.Full:
            self.discarded.append({'event':kind,'reason':'cursor queue full; no replay'})

    def _packet(self,kind,u,v,frame,edge=0,delta=0):
        age=time.monotonic()-frame[1]
        if not 0<=age<=1:raise self.io.UnsubmittedDrop('the picture was more than a second behind. Try again.')
        # The picture's own mirror says where the Home cursor goes (the Standard and the Clean mirrors draw the eye
        # differently); without a mirror that knows, the Standard mirror's mapping.
        project=getattr(self.s,'cursor_projection',None)
        if project is None:u,v=home_cursor_point(u,v)
        else:
            mapped=project(frame[0],u,v)
            if mapped is None:raise self.io.UnsubmittedDrop('the picture changed. Try again.')
            u,v=mapped
        # A point near the top of the Clean mirror mapped above the Home cursor's area, the
        # packet check refused it, and the whole cursor stopped ("Cursor paused · Bounded integer"). Only that one goes now.
        if not (0<=u<1 and 0<=v<1):raise self.io.UnsubmittedDrop('the pointer cannot reach that part of the picture. Try again nearer the middle.')
        self.wire+=1
        code='PFDMW1' if kind=='wheel' else 'PFDMN1' if kind in ('back','home') else 'PFDM12'
        fields=[code,self.nonce,str(self.wire),kind,'1','1' if kind=='down' else '0',
                str(int(u*1000000)),str(int(v*1000000)),str(frame[0]),'1280','1184',self.io.GEOMETRY,'1',str(int(age*1000)),str(edge)]
        if code=='PFDMW1':fields.append(str(delta))
        if code=='PFDMN1':fields.append('4' if kind=='back' else '3')
        return '|'.join(fields)

    def _receive(self,line):
        if line.startswith(b'PFDM_ACK1|GESTURE_CANCELLED|'):
            self._cancelled(line)
        elif line.startswith(b'PFDM_ACK1|'):
            value=self.tcp.ledger.accept(line)
            if value:
                # How long the headset took to apply each press, from the moment it was sent.
                wire=value.get('wire_seq')
                sent=next((r.get('attempted_monotonic') for r in reversed(getattr(self.tcp,'records',None) or [])
                           if isinstance(wire,int) and r.get('first_wire',0)<=wire<=r.get('last_wire',0)),None)
                if sent is not None:value['applied_ms']=round((time.monotonic()-sent)*1000)
                self.receipts.append(value)
            if not self.tcp.ledger.pending:self.pending_at=None
        elif line.startswith((b'PFDM_ACTIVE1|',b'PFDM_RESUMED1|',b'PFDM_PAUSED1|')):
            self.active=not line.startswith(b'PFDM_PAUSED1|')
            self.lifecycle.append({'line':line.decode('ascii').strip(),'monotonic':time.monotonic()})
            self.lifecycle=self.lifecycle[-128:]
            (self.folder/'lifecycle.json').write_text(json.dumps({'active':self.active,'events':self.lifecycle}),encoding='utf-8')
        elif line.startswith((b'PFDM_TARGET1|',b'PFDM_NAVTARGET1|')):
            if self.closed:
                self.discarded.append({'reason':'target received during Stop; not applied'})
                self.tcp.ledger.pending.clear();self.pending_at=None
            else:
                try:self._target(line)
                except self.io.UnsubmittedDrop as error:self._discard('target', error)
        else:
            text=line.decode('ascii').strip()
            if text=='PFDM_RETIRED1|'+self.runtime+'|'+self.nonce+'|1':self.retired_clean=True
            self.receipts.append({'lifecycle':text})

    def _discard(self, kind, error):
        self.discarded.append({'event':kind,'reason':str(error)})
        if len(self.discarded)>128:del self.discarded[:-128]
        if self.s.closed or self.s.follow_stop.is_set():return  # retain the receipt, keep the Stop message visible
        self.s.status('That click or move was not sent: '+str(error) if 'Try again' in str(error) else 'Cursor gesture ignored · '+str(error))

    def _cancelled(self,line):
        ledger=self.tcp.ledger;fingerprint=hashlib.sha256(line).hexdigest()
        if fingerprint in ledger.completed:return
        if not re.fullmatch(rb'PFDM_ACK1\|GESTURE_CANCELLED\|[0-9a-f]{32}\|[0-9]+\|[0-9]+\|[A-Z_]+\|(True|False)\|[0-9]+\n',line):
            raise ValueError('Malformed native cancellation receipt.')
        f=line.decode('ascii').strip().split('|')
        wire,edge,frame=[ledger.integer(f[i],True) for i in (3,4,7)]
        original=ledger.pending.get(wire)
        if f[2]!=self.nonce or not ledger.pending or wire!=max(ledger.pending) or original is None or int(original[14])!=edge:
            raise ValueError('Cancellation differs from the outstanding original.')
        self.receipts.append({'action':'CANCEL','source':'GESTURE_CANCELLED','session':self.nonce,
            'wire_seq':wire,'edge_seq':edge,'ui_frame':frame,'reason':f[5],'was_pressed':f[6]=='True',
            'down_receipt':ledger.down,'input_applied':None,'click_confirmed':False,'disposition':'cancelled-native-no-replay'})
        # A cancelled original is never reused. Late readbacks can only name
        # these retired wire IDs; a fresh gesture gets increasing IDs.
        ledger.abandoned.update(ledger.pending)
        while len(ledger.abandoned)>128:del ledger.abandoned[next(iter(ledger.abandoned))]
        ledger.pending.clear();ledger.kind=None;ledger.down=None;ledger.last_completed_wire=wire
        ledger.completed[fingerprint]=True
        if len(ledger.completed)>128:del ledger.completed[next(iter(ledger.completed))]
        self.pending_at=None

    def _target(self,line):
        f=line.decode('ascii').strip().split('|')
        if len(f)!=15 or f[1]!=self.nonce:raise ValueError('Cursor target identity.')
        wire,edge,pointer,target,frame,raw,display,x,y,end,width,height=map(int,f[2:14]);package=f[14]
        original=self.tcp.ledger.pending.get(wire)
        if original is None:return # late result of an already discarded gesture
        if int(original[14])!=edge or int(original[15])!=raw:raise ValueError('Original cursor target changed.')
        self.tcp.ledger.pending.clear();self.tcp.ledger.kind=None;self.pending_at=None
        if not (0<=x<width and 0<=y<height and 0<=end<height):raise ValueError('Cursor target bounds.')
        # Native AppRenderer supplied the package; resolve its current display
        # afresh instead of trusting an old virtual-display number.
        self._guard();self.s.identity()
        activities=self.s.shell('dumpsys','activity','activities',timeout=4)
        displays=target_displays(activities,package)
        if len(set(displays))!=1:raise self.io.UnsubmittedDrop('Android cursor target display is ambiguous.')
        display=displays[0]
        if f[0]=='PFDM_NAVTARGET1':
            if raw!=4:raise ValueError('Unsupported native navigation target.')
            result=self.s.shell('input','-d',display,'keyevent','4',timeout=4)
        else:result=self.s.shell('input','-d',display,'swipe',x,y,x,end,'180',timeout=4)
        self.receipts.append({'target':f,'command_completed':True,'result':result,'input_applied':False})

    def _run(self):
        heartbeat=0;next_report=0
        try:
            while not self.end.wait(.01):
                for line in self.tcp.poll():self._receive(line)
                if time.monotonic()>=next_report:
                    next_report=time.monotonic()+1
                    try:(self.folder/'state.json').write_text(json.dumps({'active':self.active,'counts':self.tcp.counts,'lifecycle':self.lifecycle[-5:],'discarded':self.discarded[-3:]}),encoding='utf-8')
                    except OSError:pass     # the next one, a second later, replaces it
                if self.pending_at and time.monotonic()-self.pending_at>.65:
                    # The original may already be applied while its UP receipt
                    # is still in transit. Keep its identity until native
                    # completion/rejection; clearing it makes a late valid ACK
                    # fatal and can allow a second gesture to overlap it.
                    self.receipt_waits.append({'reason':'native receipt pending; no replay','pending':list(self.tcp.ledger.pending)})
                    self.pending_at=None
                try:kind,u,v,frame,delta=self.events.get_nowait()
                except queue.Empty:
                    with self.move_lock:point=self.latest_move
                    if point and time.monotonic()-heartbeat>.05:
                        u,v,frame=point;kind='move';delta=0
                    else:continue
                try:
                    if kind=='cancel':
                        self.down=None;self.pointer=None
                        with self.move_lock:self.latest_move=None
                        if not self.tcp.ledger.pending:
                            self.wire+=1
                            self.tcp.send(('PFDMC1|'+self.nonce+'|'+str(self.wire)+'|pause|'+self.io.GEOMETRY+'\n').encode('ascii'),time.monotonic())
                        continue
                    self.pointer=(u,v,frame)
                    if kind=='down':
                        self._guard()
                        if not self.tcp.ledger.pending:self.down=(u,v,frame)
                        continue
                    if kind=='up':
                        if self.down is None:continue
                        du,dv,before=self.down;self.down=None
                        resume_frame=None
                        # Retain these original two edges while a fresh MOVE
                        # arms the pointer. Neither frame age is renewed and
                        # the pair is written at most once before expiry.
                        while not self.active and not self.end.is_set() and max(time.monotonic()-before[1],time.monotonic()-frame[1])<1:
                            for line in self.tcp.poll():self._receive(line)
                            with self.move_lock:point=self.latest_move
                            if not self.active and point and point[2][0]!=resume_frame:
                                mu,mv,mf=point;resume_frame=mf[0]
                                if 0<=time.monotonic()-mf[1]<=1:
                                    self.tcp.send((self._packet('move',mu,mv,mf)+'\n').encode('ascii'),time.monotonic())
                            if not self.active:self.end.wait(.01)
                        if not self.active:raise self.io.UnsubmittedDrop('Cursor is waiting for a fresh move to become active.')
                        if self.tcp.ledger.pending:raise self.io.UnsubmittedDrop('Previous cursor gesture remains pending.')
                        self.edge+=1;a=self._packet('down',du,dv,before,self.edge)
                        self.edge+=1;b=self._packet('up',du,dv,frame,self.edge)
                        payload=(a+'~'+b+'\n').encode('ascii')
                    elif kind=='home':
                        self.widget.broadcast('grid');continue
                    elif kind in ('wheel','back'):
                        if not self.active:raise self.io.UnsubmittedDrop('Cursor is waiting for a fresh move to become active.')
                        if self.tcp.ledger.pending:raise self.io.UnsubmittedDrop('Previous cursor gesture remains pending.')
                        self.edge+=1;payload=(self._packet(kind,u,v,frame,self.edge,delta)+'\n').encode('ascii')
                    else:payload=(self._packet('move',u,v,frame)+'\n').encode('ascii')
                    record=self.tcp.send(payload,time.monotonic());heartbeat=time.monotonic()
                    if record and self.tcp.ledger.pending:self.pending_at=time.monotonic()
                except self.io.UnsubmittedDrop as exc:
                    if kind=='move':
                        with self.move_lock:
                            if self.latest_move is point:self.latest_move=None
                    else:self._discard(kind, exc)
        except Exception as exc:
            if not self.end.is_set():self.error=str(exc);self.s.status('The cursor lost its connection to the headset. Click the "Cursor mode" button again.' if 'Native TCP EOF' in str(exc) else 'Cursor paused · '+str(exc))

    def wait_retired(self, seconds=1.5):
        """Read what the Home sends for a moment, sending nothing. True once this cursor session has ended cleanly.
        Only for a retired channel, whose own reader thread has stopped."""
        until=time.monotonic()+seconds
        while not self.retired_clean and self.tcp and not self.tcp.closed and time.monotonic()<until:
            try:
                for line in self.tcp.poll():self._receive(line)
            except (self.io.ConnectionLost,OSError):
                # The Home destroyed our component with its connection; clean only if it said so first.
                if self.retired_clean:self.closed_by_home=True
                break
            time.sleep(.02)
        return self.retired_clean

    def retire(self):
        if self.closed or self.retiring:return
        self.retiring=True;self.end.set()
        if self.thread and self.thread is not threading.current_thread():self.thread.join(timeout=6)
        if self.keyboard:self.keyboard.close()
        if self.tcp and not self.tcp.closed:self._control('PFDM_END1|'+self.runtime+'|'+self.nonce)

    def close(self):
        if self.closed:return
        errors=[]
        try:self.retire()
        except Exception as exc:errors.append(str(exc))
        self.closed=True
        if self.tcp and not self.tcp.closed and getattr(self,'left_to_home',False):
            # A VR app in front keeps the Home paused, so it cannot answer now. Its component finds the connection
            # closed when the Home runs again, stops, and puts the Home's own pointer back (HomeCursorBootstrap).
            self.tcp.close()
        elif self.tcp and not self.tcp.closed:
            try:
                if not self.retired_clean:self._wait('PFDM_RETIRED1|'+self.runtime+'|'+self.nonce+'|1')
                self._control('PFDM_CLOSE1|'+self.runtime)
                self._wait('PFDM_CLOSED1|'+self.runtime)
            except (self.io.ConnectionLost,OSError) as exc:
                # When an app opens from the Home, the Home turns its input module off: our cursor component ends
                # its session cleanly by itself (RETIRED ... |1), then is destroyed with its connection, putting the
                # Home's own pointer back. Nothing is left to close then; only a connection lost before that is an error.
                if self.retired_clean:self.closed_by_home=True
                else:errors.append(str(exc))
            except Exception as exc:errors.append(str(exc))
            self.tcp.close()
        elif self.connection:self.connection.close()
        if self.listener:self.listener.close()
        if self.route_receipt is not None:
            try:session_resources.finish(self.s,self.route_receipt)
            except Exception as exc:errors.append(str(exc))
        elif self.reverse:
            try:
                routes=self.s.adb_run('reverse','--list')
                if not any('tcp:29741 '+self.reverse_target in line for line in routes.splitlines()):
                    raise RuntimeError('Cursor reverse route changed; left untouched.')
                self.s.adb_run('reverse','--remove','tcp:29741')
            except Exception as exc:errors.append(str(exc))
        report={'projection':'fw190 Home affine correction, normalized left eye 1280x1184','receipts':self.receipts,'lifecycle':self.lifecycle,'discarded':self.discarded,'receipt_waits':self.receipt_waits,'error':self.error,'closed_by_home':getattr(self,'closed_by_home',False),'left_to_home':getattr(self,'left_to_home',False),'cleanup_errors':errors}
        (self.folder/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        if errors:raise RuntimeError('; '.join(errors))
