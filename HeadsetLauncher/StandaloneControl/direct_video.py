"""scrcpy 5.0.1 framed H.264 -> PyAV, with optional packet-copy recording and a bounded display queue."""
import io
from collections import deque
import hashlib
import json
import re
import socket
import struct
import subprocess
import threading
import time
import uuid
import session_resources
from media_components import require_av
from fractions import Fraction
from session import ROOT,HERE,NO_WINDOW
from stereo_view import checked_view,compose_view,pair_max_size,side_limit,view_transform

def display_geometry(text):
    """The two SBS rasters have the same left-eye projection ratio."""
    match=re.fullmatch(r'Physical size: (\d+)x(\d+)\s*',text)
    if not match:raise RuntimeError('Could not confirm the headset capture geometry.')
    size=tuple(map(int,match.groups()))
    if size not in ((7104,3840),(5328,2880)):
        raise RuntimeError('Unexpected headset capture size: '+str(size))
    return size

def receive(sock,count):
    data=bytearray()
    while len(data)<count:
        part=sock.recv(count-len(data))
        if not part:raise EOFError('Video socket ended.')
        data.extend(part)
    return bytes(data)

def clock_anchor(read,now=time.monotonic,tries=5,good=.025):
    """Offset from the headset's monotonic clock to this PC's, and its record.

    The anchor is the PC time just before the request, so every age is overstated by up to the request's round
    trip (seen: 47 ms in one session, 203 ms in another). The shortest of a few readings bounds
    that error; the earlier side is kept. time.monotonic() on Windows with Python 3.12 is GetTickCount64 and moves
    in 15.6 ms steps, so 'before', 'after' and every later reading may each be up to 15.6 ms early: an age
    measured against this anchor is off by between -15.6 ms and window + 15.6 ms, and window_ms itself is a
    multiple of 15.6 ms. The video's ages stay on time.monotonic() because the input gates in other modules
    compare picture times with their own time.monotonic() readings; one clock everywhere matters more here."""
    readings=[]
    for attempt in range(tries):
        before=now();clock=read();after=now()
        match=re.fullmatch(r'CLOCK (\d+) (\d+)',clock)
        if not match:raise RuntimeError('Native monotonic clock readback failed.')
        readings.append((after-before,before,after,match))
        if after-before<good:break
    window,before,after,match=min(readings,key=lambda reading:reading[0])
    return before-int(match[1])/1e9,{'before':before,'after':after,'device_monotonic_ns':int(match[1]),'device_boottime_ns':int(match[2]),
                                     'window_ms':round(1000*window,1),'readings_ms':[round(1000*reading[0],1) for reading in readings]}


def queue_limit(session):
    """How many decoded pictures to convert. None means every one still waiting, in order.

    The window's default is the two newest. 'all' is preserved. Anything else keeps the two newest, matching the
    choice applied again after JPEG. Packets are not dropped here: H.264 pictures depend on the ones before them."""
    chosen=(getattr(session,'video_options',None) or {}).get('queue','two')
    if chosen=='all':return None
    if chosen=='newest':return 1
    return 2


def retain_frame(frame):
    """A private copy of a decoded picture, so a later screenshot is not the decoder's reused buffer.

    A decoded plane's stride is not the stride of a new frame, so the copy is row by row."""
    import numpy as np
    from av.video.frame import VideoFrame
    out=VideoFrame(frame.width,frame.height,frame.format.name)
    for src,dst in zip(frame.planes,out.planes):
        source=np.frombuffer(src,np.uint8).reshape(src.height,abs(src.line_size))
        dest=np.frombuffer(dst,np.uint8).reshape(dst.height,abs(dst.line_size))
        if src.line_size<0:source=source[::-1]
        if dst.line_size<0:dest=dest[::-1]
        dest[:,:src.width]=source[:,:src.width]
    out.colorspace=frame.colorspace;out.color_range=frame.color_range
    out.color_trc=frame.color_trc;out.color_primaries=frame.color_primaries
    return out


class ShownPicture:
    """Crop and scale in YUV, then convert only the pixels the window shows.

    Standard turns each eye 90 degrees counter-clockwise (ffmpeg transpose 2, the same turn as PIL ROTATE_90).
    Half SBS squeezes each eye in YUV after that turn, then converts. Flat colors match the old RGB scale; a text
    edge can differ, within the tolerance declared in the pixel tests. A clean single eye is already the whole
    picture: image() returns None and the caller converts it as before. Graphs are kept per size."""

    def __init__(self):
        self.graphs={}

    def image(self,frame,*,pair,view,rotate):
        fmt=getattr(getattr(frame,'format',None),'name',None)
        if fmt not in ('yuv420p','yuvj420p') or view not in ('2d','half_sbs'):return None
        width,height=frame.width,frame.height
        if width<2 or height<2 or width%2 or height%2:return None
        if view=='half_sbs' and not pair:return None
        if not pair and not rotate:return None
        if pair and (width//2)%2:return None
        if frame.time_base is None:frame.time_base=Fraction(1,1000000)
        from PIL import Image
        if view=='2d':
            return self._pull(frame,pair,view,rotate,0)
        if rotate:
            eye=width//2;split=height//2
            canvas=Image.new('RGB',(height,eye))
            canvas.paste(self._pull(frame,pair,view,rotate,0),(0,0))
            canvas.paste(self._pull(frame,pair,view,rotate,1),(split,0))
            return canvas
        half=width//2
        canvas=Image.new('RGB',(half,height))
        canvas.paste(self._pull(frame,pair,view,rotate,0),(0,0))
        canvas.paste(self._pull(frame,pair,view,rotate,1),(half//2,0))
        return canvas

    def _pull(self,frame,pair,view,rotate,eye):
        graph=self._graph(frame,pair,view,rotate,eye)
        graph.push(frame)
        return graph.pull().to_image()

    def _graph(self,frame,pair,view,rotate,eye):
        key=(frame.width,frame.height,frame.format.name,str(frame.time_base),pair,view,rotate,eye)
        graph=self.graphs.get(key)
        if graph is not None:return graph
        import av
        graph=av.filter.Graph()
        source=graph.add_buffer(template=frame)
        nodes=[source]
        for name,args in self._filters(frame.width,frame.height,pair,view,rotate,eye):
            nodes.append(graph.add(name,args))
        nodes.append(graph.add('buffersink'))
        graph.link_nodes(*nodes);graph.configure()
        self.graphs[key]=graph
        return graph

    def _filters(self,width,height,pair,view,rotate,eye):
        if view=='2d':
            chain=[]
            if pair:chain.append(('crop','%d:%d:0:0'%(width//2,height)))
            if rotate:chain.append(('transpose','2'))
            chain.append(('format','rgb24'))
            return chain
        if rotate:
            eye_w=width//2
            x=0 if eye==0 else eye_w
            crop_w=eye_w if eye==0 else width-eye_w
            split=height//2
            out_w=split if eye==0 else height-split
            return [('crop','%d:%d:%d:0'%(crop_w,height,x)),('transpose','2'),
                    ('scale','%d:%d:flags=bilinear'%(out_w,eye_w)),('format','rgb24')]
        half=width//2
        x=0 if eye==0 else half
        crop_w=half if eye==0 else width-half
        out_w=half//2 if eye==0 else half-half//2
        return [('crop','%d:%d:%d:0'%(crop_w,height,x)),
                ('scale','%d:%d:flags=bilinear'%(out_w,height)),('format','rgb24')]


class DirectVideo:
    engine='standard'
    report_name='direct-video-'

    def __init__(self,session,display_id=None,*,max_size=1280,capture_pair=None,view='2d'):
        self.session=session;self.token='0'+uuid.uuid4().hex[:7]
        self.display_id=getattr(session,'video_display',0) if display_id is None else display_id
        if self.display_id not in (0,2):raise ValueError('Supported video displays are 0 and 2.')
        # Display 0 (stereo SBS) captures the full eye pair without server-side crop= by default:
        # scrcpy's crop= triggers OpenGLRunner at full 7104x3840 (+301 MB VRAM) and halves compositor
        # FPS (80 -> ~40 fps in Home), whereas crop-free pair capture keeps 80 fps and cuts latency.
        if capture_pair is None:capture_pair=(self.display_id==0)
        self.max_fps=30 if self.display_id==2 else 60
        self.bit_rate=4000000 if self.display_id==2 else 8000000
        self.max_size=max_size
        # Section 1 of the launcher: frame rate and capture quality apply to the headset's own picture (display 0).
        chosen=getattr(session,'video_options',None) or {}
        if self.display_id==0:
            self.max_fps=chosen.get('max_fps',self.max_fps);self.max_size=chosen.get('max_size',self.max_size)
            self.bit_rate=chosen.get('video_bit_rate',self.bit_rate)
        self.capture_pair=bool(capture_pair);self.view=checked_view(view);self.view_generation=0
        if self.view=='half_sbs' and not self.capture_pair:raise ValueError('Half SBS needs both source eyes.')
        self.source_view=self.view;self.encoder_max_size=self.max_size
        self.source_dimensions=None;self.crop=None
        self.remote='/data/local/tmp/pfdm-play-video-'+self.token+'.jar'
        self.clock='/data/local/tmp/pfdm-play-clock-'+self.token
        self.resource_receipt=None
        self.transfer_started=False
        self.port=self.process=self.sock=self.thread=None
        self.closed=False;self.clean=None;self.error=None;self.sequence=0;self._latest=None;self._source=None
        self.lock=threading.Lock();self.stop_lock=threading.Lock()
        # The headset's pictures arrive over Wi-Fi in bursts of two or three. At most eight decoded pictures wait
        # here; anything older is counted as coalesced_frames. 'all' converts those eight in order. 'two' and 'newest'
        # drop older decoded pictures before the RGB conversion (the window's default is two, and it applies the same
        # choice again after JPEG). H.264 packets are still decoded in full: a later picture depends on them.
        self.rows=[];self.pending=deque(maxlen=8);self.ready=deque(maxlen=8);self.frame_ready=threading.Event();self.encoder=None
        self._shown=ShownPicture()
        self.metrics={'media_packets':0,'wire_bytes':0,'decoded_frames':0,'coalesced_frames':0,'conversion_dropped_frames':0}
        self.timings={name:deque(maxlen=2048) for name in ('decode_ms','rgb_ms','jpeg_ms','receive_age_ms','publish_age_ms','receive_interval_ms','capture_interval_ms')}
        self.record_job=None;self.record_config=b''
        self.first_received=self.last_received=None
        self.last_media_pts=None
        self.last_receive_counter=None
        self.report={'source':f'scrcpy 5.0.1 display {self.display_id} H.264, framed protocol','display_id':self.display_id,
          'crop':None,'rotation':'90 CCW per eye' if self.capture_pair else '90 CCW','max_size':self.max_size,'requested_max_fps':self.max_fps,'video_bit_rate':self.bit_rate,
          'control':False,'audio':False,'device_clock':'CLOCK_MONOTONIC','token':self.token,
          'window_transform':view_transform(pair=self.capture_pair,view=self.view)}

    def start(self):
        av=require_av()
        s=self.session;s.identity()
        # The picture needs the session's owner awake, not its controls: a start may open it while the controls are
        # still being prepared (owner_awake is set by the window once the owner has reported ready).
        if s.closed or not ('ready' in s.report or getattr(s,'owner_awake',False)):raise RuntimeError('Ready owned game session required.')
        s.previews.append(self)
        try:
            width,height=display_geometry(s.shell('wm','size','-d',str(self.display_id)))
            self.source_dimensions=[width,height]
            self.crop=None if self.capture_pair else [0,0,width//2,height]
            self.encoder_max_size=pair_max_size((width,height),self.max_size) if self.capture_pair else self.max_size
            self.report.update(display_dimensions=self.source_dimensions,crop=self.crop,encoder_max_size=self.encoder_max_size)
            clock_source=HERE/'build/controller'
            server_source=ROOT/'.tools/scrcpy-win64-v5.0.1/scrcpy-server'
            self.resource_receipt=session_resources.begin(s,'video',self.token,[clock_source,server_source])
            self.transfer_started=True
            s.adb_run('push',str(clock_source),self.clock);s.shell('chmod','755',self.clock)
            self.offset,self.report['clock_anchor']=clock_anchor(lambda:s.shell(self.clock,'--clock'))
            s.shell('rm',self.clock)
            s.adb_run('push',str(server_source),self.remote)
            self.port=s.adb_run('forward','tcp:0','localabstract:scrcpy_'+self.token)
            if not self.port.isdecimal():raise RuntimeError('Video forward was not allocated.')
            options=['scid='+self.token,'log_level=info','video=true','audio=false','control=false',
              'tunnel_forward=true','display_id='+str(self.display_id),'cleanup=false','power_on=false','send_device_meta=false',
              'send_dummy_byte=true','send_stream_meta=true','send_frame_meta=true','video_codec=h264',
              # Recording copies packets and needs a keyframe before its 10 s startup deadline.
              'video_codec_options=i-frame-interval=2',
              'max_size='+str(self.encoder_max_size),'max_fps='+str(self.max_fps),'video_bit_rate='+str(self.bit_rate)]
            if self.crop is not None:options.append('crop='+str(width//2)+':'+str(height)+':0:0')
            command='echo PFDM_VIDEO_PID=$$; CLASSPATH='+self.remote+' exec app_process / com.genymobile.scrcpy.Server 5.0.1 '+' '.join(options)
            self.process=subprocess.Popen([str(s.adb),'-s',s.endpoint,'shell','-T',command],stdin=subprocess.DEVNULL,
              stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',creationflags=NO_WINDOW)
            def logs():
                for line in self.process.stdout:
                    self.rows.append(line.rstrip())
            threading.Thread(target=logs,daemon=True).start()
            deadline=time.monotonic()+12
            while True:
                try:
                    self.sock=socket.create_connection(('127.0.0.1',int(self.port)),timeout=1)
                    if receive(self.sock,1)!=b'\0':raise ValueError('Invalid scrcpy forward handshake.')
                    break
                except (OSError,EOFError):
                    if self.sock:self.sock.close();self.sock=None
                    if time.monotonic()>deadline or self.process.poll() is not None:raise RuntimeError('Video server did not listen: '+repr(self.rows[-5:]))
                    time.sleep(.1)
            self.sock.settimeout(15)
            codec=struct.unpack('>I',receive(self.sock,4))[0]
            if codec!=0x68323634:raise ValueError('Expected H.264 video stream.')
            # A static Android display need not emit a new picture. Closing
            # this owned socket interrupts receive; inactivity is not EOF.
            self.sock.settimeout(None)
            self.decoder=av.CodecContext.create('h264','r');self.decoder.thread_count=1
            self.encoder=threading.Thread(target=self._encode,daemon=True);self.encoder.start()
            self.thread=threading.Thread(target=self._read,daemon=True);self.thread.start()
            # The headset's Wi-Fi sleeps between packets unless asked not to; that made pictures arrive in bursts.
            from wifi_latency import ensure as wifi_low_latency
            self.report['wifi_low_latency']=wifi_low_latency(s).report
            return self
        except Exception:
            self.stop();raise

    def _read(self):
        import av
        from PIL import Image
        try:
            while not self.closed:
                header=receive(self.sock,12)
                flags=struct.unpack_from('>I',header)[0]
                if flags&0x80000000:
                    _,width,height=struct.unpack('>III',header)
                    limit=side_limit(self.max_size) if isinstance(self.max_size,int) else 4096
                    if not (64<=width<=limit and 64<=height<=limit):raise ValueError('Invalid video dimensions.')
                    if self.report.get('encoded_dimensions') not in (None,[width,height]):self._end_recording('source_dimensions_changed')
                    self.report['encoded_dimensions']=[width,height];continue
                pts_flags,length=struct.unpack('>QI',header)
                if not 1<=length<=16*1024*1024:raise ValueError('Invalid H.264 packet length.')
                pts=pts_flags&((1<<61)-1);config=bool(pts_flags&(1<<62))
                payload=receive(self.sock,length)
                self.metrics['wire_bytes']+=12+length
                if config:
                    if self.record_config and self.record_config!=payload:self._end_recording('source_configuration_changed')
                    self.record_config=payload
                    self.config=payload
                    continue
                with self.lock:record_job=self.record_job
                if record_job:record_job.feed(payload,pts,bool(pts_flags&(1<<61)),self.record_config)
                payload=getattr(self,'config',b'')+payload;self.config=b''
                packet=av.Packet(payload)
                packet.pts=packet.dts=pts;packet.time_base=Fraction(1,1000000)
                received=time.monotonic();receive_counter=time.perf_counter()
                self.metrics['media_packets']+=1
                if self.first_received is None:self.first_received=received
                if self.last_receive_counter is not None:self.timings['receive_interval_ms'].append(1000*(receive_counter-self.last_receive_counter))
                if self.last_media_pts is not None:self.timings['capture_interval_ms'].append((pts-self.last_media_pts)/1000)
                self.last_received=received
                self.last_media_pts=pts
                self.last_receive_counter=receive_counter
                # Off by -15.6 ms to the anchor window + 15.6 ms (see clock_anchor).
                self.timings['receive_age_ms'].append(1000*(received-(pts/1000000+self.offset)))
                # Decode every packet. The queue may later skip a picture; it must not skip the packet it depends on.
                before=time.perf_counter();frames=self.decoder.decode(packet)
                self.timings['decode_ms'].append(1000*(time.perf_counter()-before))
                for frame in frames:
                    capture=(frame.pts/1000000+self.offset) if frame.pts is not None else (pts/1000000+self.offset)
                    if not self._keeps(frame,capture,frame.pts if frame.pts is not None else pts):continue
                    with self.lock:
                        self.metrics['decoded_frames']+=1
                        if len(self.pending)==self.pending.maxlen:self.metrics['coalesced_frames']+=1
                        self.pending.append((capture,frame))
                    self.frame_ready.set()
                    self.report['last_pts_us']=pts
        except Exception as exc:
            if not self.closed:
                self.error=str(exc)
                (self.session.output/(self.report_name+self.token+'-error.json')).write_text(json.dumps({'error':self.error,'report':self.report},indent=2),encoding='utf-8')

        finally:
            self._end_recording('source_closed' if self.closed else 'source_error')

    def _encode(self):
        try:self._encode_loop()
        except Exception as exc:
            if not self.closed:
                self.error='Video conversion: '+str(exc)
                (self.session.output/(self.report_name+self.token+'-error.json')).write_text(json.dumps({'error':self.error,'report':self.report},indent=2),encoding='utf-8')

    def _next_pending(self):
        """The next decoded picture to convert. 'two' and 'newest' drop older ones first; 'all' keeps order."""
        with self.lock:
            if not self.pending:return None
            limit=queue_limit(self.session)
            if limit is not None and len(self.pending)>limit:
                extra=len(self.pending)-limit
                for _ in range(extra):self.pending.popleft()
                self.metrics['conversion_dropped_frames']=self.metrics.get('conversion_dropped_frames',0)+extra
            return self.pending.popleft() if self.pending else None

    def _encode_loop(self):
        while not self.closed:
            pending=self._next_pending()
            if pending is None:
                self.frame_ready.wait(.2);self.frame_ready.clear();continue
            capture,frame=pending
            before=time.perf_counter()
            with self.lock:view=self.view;generation=self.view_generation
            image,original=self._presented(frame,view)
            self._note_picture(image)
            self.timings['rgb_ms'].append(1000*(time.perf_counter()-before))
            before=time.perf_counter()
            output=io.BytesIO();image.save(output,format='JPEG',quality=80)
            self.timings['jpeg_ms'].append(1000*(time.perf_counter()-before))
            with self.lock:
                # A presentation change discards its old conversion, rather
                # than dispatching input against a different eye geometry.
                if generation!=self.view_generation:continue
                self.sequence+=1;self._latest=(self.sequence,capture,output.getvalue());self.ready.append(self._latest)
                self._source=(self.sequence,capture,original);self.source_view=view
            # Same error range as receive_age_ms: -15.6 ms to the anchor window + 15.6 ms.
            self.report['last_age_seconds']=time.monotonic()-capture
            self.timings['publish_age_ms'].append(1000*self.report['last_age_seconds'])
            self.report.setdefault('first_published_capture',capture)
            self.report['last_published_capture']=capture

    def _keeps(self,frame,capture,pts):
        """Whether a decoded picture is shown; the Raw mirror keeps back the ones that came without the app."""
        return True

    def _note_picture(self,image):
        """Called for every converted picture; the Raw mirror watches for black here."""

    def _presented(self,frame,view):
        """(picture the window shows, decoded source from before the client rotation)."""
        if self.engine=='clean':
            from clean_video import present_frame
            shown=present_frame(self._shown,frame,pair=self.capture_pair,view=view)
        else:shown=self._shown.image(frame,pair=self.capture_pair,view=view,rotate=True)
        if shown is None:
            original=frame.to_image()
            return self._compose(original,view),original
        return shown,retain_frame(frame)

    def _compose(self,original,view):
        return compose_view(original,pair=self.capture_pair,view=view)

    def _transform(self,view):
        return view_transform(pair=self.capture_pair,view=view)

    def home_point(self,u,v):
        """The Home cursor's (u, v) for a point of this picture's left eye (Home cursor mode)."""
        from home_cursor_projection import home_cursor_point
        return home_cursor_point(u,v)

    def set_view(self,view):
        view=checked_view(view)
        if view=='half_sbs' and not self.capture_pair:raise ValueError('Half SBS needs both source eyes.')
        with self.lock:
            if view==self.view:return
            self.view=view;self.view_generation+=1;self.ready.clear();self._latest=None;self._source=None
            self.report['window_transform']=self._transform(view)

    def latest(self):
        with self.lock:return self._latest

    def take(self):
        """The oldest picture not yet shown, or None; the caller shows pictures in order, one per call."""
        with self.lock:return self.ready.popleft() if self.ready else None

    def take_recent(self,keep=1):
        """The oldest of the newest `keep` pictures not yet shown, or None; anything older still waiting is dropped and counted."""
        with self.lock:
            if not self.ready:return None
            extra=max(0,len(self.ready)-keep)
            for _ in range(extra):self.ready.popleft()
            self.metrics['presentation_dropped_frames']=self.metrics.get('presentation_dropped_frames',0)+extra
            return self.ready.popleft()

    def performance(self):
        result=dict(self.metrics)
        duration=(self.last_received-self.first_received) if self.first_received is not None else 0
        if duration>0:
            result['received_media_fps']=(result['media_packets']-1)/duration
            result['wire_mbps']=result['wire_bytes']*8/duration/1000000
        result['timings_last_2048_samples']={}
        for name,values in self.timings.items():
            values=sorted(values)
            if values:result['timings_last_2048_samples'][name]={'count':len(values),'p50':values[len(values)//2],'p95':values[min(len(values)-1,int(len(values)*.95))],'max':values[-1]}
        result['scope']='Host receive/decode/RGB/JPEG stages. Receive age combines device capture/encoding, transport and clock-anchor uncertainty; it does not separate headset GPU, encoder and Wi-Fi.'
        return result

    def capture_source(self):
        with self.lock:
            if self.closed or self.error:raise RuntimeError('The video stream is not running.')
            return self

    def start_recording(self,stem,*,seconds=10):
        from video_recording import VideoRecording
        with self.lock:
            if self.closed or self.error:raise RuntimeError('The video stream is not running.')
            if self.record_job is not None and not self.record_job.done.is_set():
                raise RuntimeError('A recording is already running.')
            self.record_job=VideoRecording(stem,self._recording_metadata(),seconds=seconds)
            return self.record_job

    def _recording_metadata(self):
        return {'source':self.report['source'],'session':self.session.id,'stream_token':self.token,
            'display_id':self.display_id,'server_transform':{'display_dimensions':self.source_dimensions,
            'crop':self.crop,'max_size':self.encoder_max_size,'per_eye_max_size':self.max_size},'clock_anchor':self.report.get('clock_anchor'),
            'recording_rotation_degrees_ccw':0 if self.capture_pair else 90,
            'client_transform':{'rotation':'none' if self.capture_pair else '90 CCW',
                'method':'encoded source pair unchanged; per-eye window composition is not baked into this MP4' if self.capture_pair else 'MP4 display matrix; encoded pixels unchanged'},
            'window_transform':self._transform(self.view)}

    def _wait_helper_exit(self):
        session_resources.wait_holder_exit(self.session.shell,'video',self.token)

    def _end_recording(self,reason):
        with self.lock:job=self.record_job
        # The disk worker never holds the display lock, and its failure does not
        # prevent stopping our socket/server or restoring the headset.
        if job:job.request_stop(reason)

    def save_snapshot(self,stem):
        """Preserve the exact decoded source before client rotation, plus its view."""
        from pathlib import Path
        with self.lock:source=self._source;view=self._latest;presentation=self.source_view
        if source is None:raise RuntimeError('No video frame has arrived.')
        from PIL import Image
        original_image=source[2] if isinstance(source[2],Image.Image) else source[2].to_image()
        stem=Path(stem);original=stem.with_name(stem.name+'-source.png');visible=stem.with_name(stem.name+'-view.jpg')
        original_image.save(original);visible.write_bytes(view[2])
        record={'source':'Decoded original frame: '+self.report['source'],'engine':self.engine,
          'session':self.session.id,'sequence':source[0],'capture_host_monotonic':source[1],
          'source_file':original.name,'source_dimensions':list(original_image.size),
          'source_sha256':hashlib.sha256(original.read_bytes()).hexdigest(),
          'server_transform':self._recording_metadata()['server_transform'],
          'client_transform':{**self._transform(presentation),'view_file':visible.name,'jpeg_quality':80},
          'view_sha256':hashlib.sha256(view[2]).hexdigest(),'clock_anchor':self.report.get('clock_anchor')}
        stem.with_suffix('.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
        return record

    def stop(self):
        with self.stop_lock:
            if self.closed:return self.clean
            self.closed=True;errors=[]
            self._end_recording('source_closed')
            if self.sock:
                try:self.sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
                self.sock.close()
            if self.process:
                try:self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        self.process.terminate();self.process.wait(timeout=5)
                        if self.resource_receipt is None:
                            self._wait_helper_exit()
                    except Exception as exc:errors.append(str(exc))
            try:
                self.session.identity()
                if self.resource_receipt is not None:
                    session_resources.finish(self.session,self.resource_receipt)
                elif self.transfer_started and not errors:
                    if self.port:self.session.adb_run('forward','--remove','tcp:'+self.port)
                    self.session.shell('rm','-f',self.remote,self.clock)
            except Exception as exc:errors.append(str(exc))
            if self.thread:self.thread.join(timeout=3)
            self.frame_ready.set()
            if self.encoder:self.encoder.join(timeout=3)
            if self.record_job:
                if not self.record_job.close('source_closed'):errors.append('Video recording worker did not finish.')
                self.report['recording']=dict(self.record_job.report,worker_finished=self.record_job.done.is_set())
            self.clean=not errors
            duration=self.report.get('last_published_capture',0)-self.report.get('first_published_capture',0)
            if duration>0:self.report['published_video_fps']=(self.sequence-1)/duration
            self.report.update({'frames':self.sequence,'error':self.error,'cleanup_errors':errors,'server_log':self.rows,
              'performance':self.performance(),
              'returncode':self.process.poll() if self.process else None,'remote_stop_confirmed':self.clean})
            (self.session.output/(self.report_name+self.token+'.json')).write_text(json.dumps(self.report,indent=2),encoding='utf-8')
            return self.clean
