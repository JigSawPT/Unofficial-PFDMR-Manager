"""Offline TCP input transport. Import/CLI never opens a socket or device.

The coordinator supplies an already identity/nonce-bound connection. This module
does not install a reverse route or reconnect. No STORED receipt is used.
"""
import hashlib,math,re,socket,struct,time
MAX_LINE=512
# Maximum age of the image a gesture was made on; must match MailboxV11.MaxAgeMs and the
# producer of the images.
MAX_AGE_MS=1000
GEOMETRY='D2_7104x3840_C3552x3840_T2_L_H43_EXPERIMENTAL'
class UnsubmittedDrop(RuntimeError):
    """Zero bytes submitted; coordinator may consume ONLY the original pending input."""
class ConnectionLost(RuntimeError):
    """No replay: native EOF/2s deadman must neutralize; outcome remains unconfirmed."""
def parse_packet(payload,nonce,last_sequence):
    if type(payload)is not bytes or not 0<len(payload)<=MAX_LINE or not payload.endswith(b'\n'):raise ValueError('Bounded LF packet')
    raw=payload[:-1]
    if not re.fullmatch(rb'[A-Za-z0-9_|.~-]+',raw):raise ValueError('ASCII packet whitelist')
    if raw.startswith(b'PFDMC1|'):
        f=raw.decode('ascii').split('|')
        if len(f)!=5 or f[1]!=nonce or not re.fullmatch('[0-9a-f]{32}',nonce)or not re.fullmatch('[0-9]{1,9}',f[2])or not last_sequence<int(f[2])<=999999999 or f[3]not in('pause','stop')or f[4]!=GEOMETRY:raise ValueError('Neutral control context/order')
        return {'kind':'control','fields':[f],'first_wire':int(f[2]),'last_wire':int(f[2]),'max_age_ms':0}
    parts=raw.split(b'~')
    if len(parts)not in(1,2):raise ValueError('One neutral/wheel or one original pair')
    fields=[];sequence=last_sequence;ages=[]
    if not re.fullmatch('[0-9a-f]{32}',nonce):raise ValueError('Nonce')
    for part in parts:
        f=part.decode('ascii').split('|');wheel=len(f)==16 and f[0]=='PFDMW1';nav=len(f)==16 and f[0]=='PFDMN1'
        if(not wheel and not nav and(len(f)!=15 or f[0]!='PFDM12'))or f[1]!=nonce:raise ValueError('Packet kind/session')
        for at in(2,6,7,8,9,10,13,14):
            if not re.fullmatch('[0-9]{1,9}',f[at]):raise ValueError('Bounded integer')
        n=int(f[2])
        if not sequence<n<=999999999:raise ValueError('Wire sequence regression/replay')
        sequence=n
        if f[4]!='1'or f[5]not in('0','1')or f[9:13]!=['1280','1184',GEOMETRY,'1']:raise ValueError('Geometry/valid/permit')
        if not all(0<=int(f[at])<1000000 for at in(6,7))or int(f[8])<=0:raise ValueError('Original frame/coordinates')
        ages.append(int(f[13]))
        if nav:
            if f[3]not in('back','home')or f[5]!='0'or int(f[14])<=0 or f[15]!=('4'if f[3]=='back'else'3'):raise ValueError('Original navigation')
        elif wheel:
            if f[3]!='wheel'or f[5]!='0'or int(f[14])<=0 or not re.fullmatch(r'-?[0-9]{1,5}',f[15])or int(f[15])==0 or not -32768<=int(f[15])<=32767:raise ValueError('Original wheel')
        elif(f[3]not in('move','heartbeat','down','up')or(f[3]=='down'and f[5]!='1')or(f[3]=='up'and f[5]!='0')or(f[3]in('move','heartbeat')and f[5]!='0')or((f[3]in('down','up'))!=(int(f[14])>0))):raise ValueError('Original button/event state')
        fields.append(f)
    if len(fields)==2:
        down,up=fields
        if down[0]!='PFDM12'or up[0]!='PFDM12'or down[3]!='down'or up[3]!='up'or int(up[2])!=int(down[2])+1 or int(up[14])<=int(down[14])or down[6:8]!=up[6:8]:raise ValueError('Complete immutable original pair')
        kind='pair'
    else:
        if fields[0][3]not in('move','heartbeat','wheel','back','home'):raise ValueError('Single button edge forbidden')
        kind='wheel'if fields[0][3]=='wheel'else'nav'if fields[0][3]in('back','home')else'hover'
    if max(ages)>MAX_AGE_MS:raise UnsubmittedDrop('Original age already exceeds '+str(MAX_AGE_MS)+'ms')
    return {'kind':kind,'fields':fields,'first_wire':int(fields[0][2]),'last_wire':sequence,'max_age_ms':max(ages)}
class BoundedLines:
    def __init__(self):self.partial=bytearray()
    def feed(self,chunk):
        if type(chunk)is not bytes or any(v>127 or v==0 for v in chunk):raise ValueError('ACK ASCII')
        self.partial.extend(chunk);lines=[]
        while b'\n'in self.partial:
            end=self.partial.index(10)+1
            if end>MAX_LINE:raise ValueError('ACK line cap')
            lines.append(bytes(self.partial[:end]));del self.partial[:end]
        if len(self.partial)>MAX_LINE-1:raise ValueError('ACK partial cap')
        return lines
class GestureLedger:
    """Exact originals plus callback/provider/negative receipts; never byte ACKs.

    The native code must write these lines at the existing readback points.
    There is one outstanding original gesture, at most two original edges.
    """
    INPUT_MARKERS={'DOWN_APPLIED':('DOWN','applied'),'UP_APPLIED':('UP','applied'),'OEM_PROVIDER_READ_DOWN':('DOWN','provider-read'),'OEM_PROVIDER_READ_UP':('UP','provider-read')}
    WHEEL_MARKERS={'SCROLL_APPLIED','OEM_WHEEL_DISPATCH_QUEUED','OEM_WHEEL_PROVIDER_READ'}
    def __init__(self,nonce):self.nonce=nonce;self.pending={};self.kind=None;self.down=None;self.completed={};self.last_completed_wire=0;self.abandoned={}
    def register(self,parsed):
        if parsed['kind']in('hover','control'):return
        if self.pending:raise ValueError('Gesture overlaps outstanding originals')
        self.pending={int(f[2]):tuple(f)for f in parsed['fields']};self.kind=parsed['kind'];self.down=None
    @staticmethod
    def integer(value,positive=False):
        if not re.fullmatch(r'-?[0-9]{1,10}',value):raise ValueError('ACK integer')
        n=int(value)
        if positive and n<=0:raise ValueError('ACK positive integer')
        return n
    def _original(self,wire,edge,event):
        f=self.pending.get(wire)
        if f is None or f[1]!=self.nonce or int(f[14])!=edge or f[3]!=event:raise ValueError('ACK not an outstanding exact original')
        return f
    def accept(self,line):
        if type(line)is not bytes or not 0<len(line)<=MAX_LINE or not line.endswith(b'\n')or not re.fullmatch(rb'[A-Za-z0-9_|.\-]+\n',line):raise ValueError('ACK ASCII/LF/length')
        fingerprint=hashlib.sha256(line).hexdigest()
        if fingerprint in self.completed:return None # Exact already-validated duplicate, no re-ACK/replay.
        fields=line[:-1].decode('ascii').split('|')
        if len(fields)<3 or fields[0]!='PFDM_ACK1'or fields[2]!=self.nonce:raise ValueError('ACK marker/session')
        marker=fields[1];v=fields[2:]
        if len(v)>1 and v[1].isdigit() and int(v[1])in self.abandoned:return None
        if marker in self.INPUT_MARKERS:
            if len(v)!=6:raise ValueError('Input receipt six original values')
            action,disposition=self.INPUT_MARKERS[marker];wire,edge,pointer,target,frame=[self.integer(x)for x in v[1:]]
            if wire<=0 or edge<=0 or pointer<0 or target==0 or frame<=0:raise ValueError('Input receipt identity')
            self._original(wire,edge,action.lower())
            receipt={'action':action,'source':marker,'session':self.nonce,'wire_seq':wire,'edge_seq':edge,'pointer_id':pointer,'target_root_id':target,'ui_frame':frame,'disposition':disposition,'input_applied':disposition=='applied'}
            if action=='DOWN':
                if self.kind!='pair'or self.down is not None:raise ValueError('Duplicate or unpaired actual DOWN')
                self.down=receipt
            else:
                if self.down is None or self.down['disposition']!=disposition or any(self.down[k]!=receipt[k]for k in('session','pointer_id','target_root_id'))or self.down['ui_frame']>=frame:raise ValueError('UP differs from preceding actual DOWN')
                self.pending.clear();self.kind=None;self.down=None;self.last_completed_wire=wire
        elif marker in self.WHEEL_MARKERS:
            if len(v)!=10:raise ValueError('Wheel receipt ten original values')
            wire,edge,pointer,target,frame,raw=[self.integer(x)for x in v[1:7]]
            original=self._original(wire,edge,'wheel')
            if self.kind!='wheel'or pointer<0 or target==0 or frame<=0 or raw!=int(original[15]):raise ValueError('Wheel receipt original identity/delta')
            receipt={'action':'SCROLL','source':marker,'session':self.nonce,'wire_seq':wire,'edge_seq':edge,'pointer_id':pointer,'target_root_id':target,'ui_frame':frame,'scroll_delta120':raw,'input_applied':marker=='SCROLL_APPLIED'}
            if marker=='SCROLL_APPLIED':
                x,y,multiplier=map(float,v[7:])
                # Exactly one axis: vertical for normal Home lists, horizontal for the paged app grid.
                if not all(math.isfinite(a)for a in(x,y,multiplier))or (x==0)==(y==0) or multiplier==0:raise ValueError('Normal OnScroll effective values')
                f32=lambda n:struct.unpack('<f',struct.pack('<f',n))[0]
                expected=f32(f32(raw/120.0)*f32(multiplier))
                # The paged grid receives the wheel inverted on x (wheel down = next page).
                if abs((y if y else -x)-expected)>max(abs(expected)*.000002,.000001):raise ValueError('Normal OnScroll original delta mismatch')
                receipt.update(disposition='applied',effective_scroll_x=x,effective_scroll_y=y,tracked_multiplier=multiplier)
            else:
                count=self.integer(v[7]);start_y,end_y=map(float,v[8:])
                if count!=3 or not all(math.isfinite(a)for a in(start_y,end_y))or start_y==end_y:raise ValueError('OEM wheel cycle/dispatch identity')
                provider=marker=='OEM_WHEEL_PROVIDER_READ';receipt.update(disposition='provider-cycle-read'if provider else'dispatch-queued',start_pixel_y=start_y,end_pixel_y=end_y)
                receipt['phase_count'if provider else'action_count']=count
            self.pending.clear();self.kind=None;self.last_completed_wire=wire
        elif marker in('PAIR_REJECTED','EXPIRED_UNSUBMITTED'):
            if len(v)!=9:raise ValueError('Negative receipt nine original values')
            fw,fe,lw,le=[self.integer(x,True)for x in v[1:5]];reason=v[5];frame,pointer,hit=[self.integer(x)for x in v[6:]]
            if self.down is not None or frame<=0 or pointer<0:raise ValueError('Negative after actual input or malformed identity')
            if marker=='PAIR_REJECTED':
                if reason not in('EMPTY','NO_NORMAL_PRESS_HANDLER')or self.kind!='pair':raise ValueError('Unknown native pair rejection')
                kind='pair';disposition='rejected-unapplied'
            else:
                if reason not in('pair','wheel','nav')or reason!=self.kind:raise ValueError('Unknown native original expiration')
                kind=reason;disposition='expired-native-unapplied'
            event=self.pending.get(fw,('','','',''))[3];self._original(fw,fe,'down'if kind=='pair'else'wheel'if kind=='wheel'else event);self._original(lw,le,'up'if kind=='pair'else'wheel'if kind=='wheel'else event)
            if(kind=='pair'and(lw!=fw+1 or le<=fe))or(kind=='wheel'and(fw!=lw or fe!=le)):raise ValueError('Negative exact original pair/wheel IDs')
            receipt={'action':'PAIR'if kind=='pair'else'SCROLL','source':marker,'session':self.nonce,'wire_seq':lw,'edge_seq':le,'first_wire':fw,'first_edge':fe,'reason':reason,'ui_frame':frame,'pointer_id':pointer,'target_root_id':hit,'disposition':disposition,'input_applied':False}
            self.pending.clear();self.kind=None;self.last_completed_wire=lw
        else:raise ValueError('Unknown native receipt marker; no STORED/hover ACK')
        self.completed[fingerprint]=True
        if len(self.completed)>128:del self.completed[next(iter(self.completed))]
        return receipt
class TcpInput:
    """Single socket, one write attempt. Hover has no ACK and is never replayed.

    There is deliberately no retransmission or reconnect method. A nonblocking
    would-block with zero bytes drops neutral input; a gesture gets a typed
    unsubmitted disposition. Any partial write closes the connection.
    """
    def __init__(self,connection,nonce,identity_guard,clock=time.monotonic):
        if not re.fullmatch('[0-9a-f]{32}',nonce):raise ValueError('Bound input nonce')
        self.connection=connection;self.nonce=nonce;self.guard=identity_guard;self.clock=clock;self.last_sequence=0;self.closed=False;self.lines=BoundedLines();self.ledger=GestureLedger(nonce);self.counts={'hover_sent':0,'control_sent':0,'gesture_sent':0,'hover_dropped':0,'gesture_unsubmitted':0,'received_lines':0};self.records=[]
        connection.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1);connection.setblocking(False)
    def _remember(self,value):
        self.records.append(value)
        if len(self.records)>128:del self.records[:-128]
    def send(self,payload,prepared_monotonic):
        if self.closed:raise ConnectionLost('Closed TCP input connection; no reconnect/replay')
        self.guard();parsed=parse_packet(payload,self.nonce,self.last_sequence);waiting=self.clock()-prepared_monotonic
        if parsed['kind']!='hover'and self.ledger.pending:raise ValueError('Cannot send another gesture before original native receipt')
        if parsed['kind']=='hover'and self.ledger.pending:self.counts['hover_dropped']+=1;return None
        if waiting<0:raise ValueError('Original preparation clock regression')
        if parsed['max_age_ms']+waiting*1000>MAX_AGE_MS:
            if parsed['kind']=='hover':self.counts['hover_dropped']+=1;return None
            self.counts['gesture_unsubmitted']+=1;raise UnsubmittedDrop('Original frame expired before any socket write')
        record={'kind':parsed['kind'],'first_wire':parsed['first_wire'],'last_wire':parsed['last_wire'],'payload_sha256':hashlib.sha256(payload).hexdigest().upper(),'attempted_monotonic':self.clock(),'frame_age_ms_at_write':parsed['max_age_ms']+waiting*1000,'input_applied':False,'write_attempts':1}
        try:accepted=self.connection.send(payload)
        except BlockingIOError as error:
            record.update({'accepted_bytes':0,'disposition':'unsubmitted-transient'});self._remember(record)
            if parsed['kind']=='hover':self.counts['hover_dropped']+=1;return None
            self.counts['gesture_unsubmitted']+=1;raise UnsubmittedDrop('No gesture bytes accepted by TCP')from error
        except OSError as error:self.close();raise ConnectionLost('TCP write failed; no replay')from error
        record['accepted_bytes']=accepted
        if accepted!=len(payload):
            self._remember(record);self.close();raise ConnectionLost('Partial or zero TCP write; EOF/deadman, never replay')
        self.ledger.register(parsed);self.last_sequence=parsed['last_wire'];record['written_monotonic']=self.clock();record['disposition']='written-no-application-ack';self._remember(record)
        self.counts['hover_sent'if parsed['kind']=='hover'else'control_sent'if parsed['kind']=='control'else'gesture_sent']+=1
        return record
    def poll(self):
        if self.closed:raise ConnectionLost('Closed TCP input connection')
        try:chunk=self.connection.recv(4096)
        except (BlockingIOError,InterruptedError):return []
        except OSError as error:self.close();raise ConnectionLost('TCP receive failed')from error
        if not chunk:self.close();raise ConnectionLost('Native TCP EOF; retain unconfirmed gesture, no replay')
        try:lines=self.lines.feed(chunk)
        except ValueError:self.close();raise
        if len(lines)>32:self.close();raise ValueError('Bounded ACK batch')
        self.counts['received_lines']+=len(lines);return lines
    def poll_receipts(self):
        try:
            receipts=[]
            for line in self.poll():
                receipt=self.ledger.accept(line)
                if receipt is not None:receipts.append(receipt)
            return receipts
        except (ValueError,ConnectionLost):self.close();raise
    def close(self):
        if self.closed:return
        self.closed=True
        try:self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:pass
        self.connection.close()
if __name__=='__main__':
    print('PLAN_ONLY_TCP_ADAPTER; no sockets/device/input; coordinator and native ACK contract require review')
