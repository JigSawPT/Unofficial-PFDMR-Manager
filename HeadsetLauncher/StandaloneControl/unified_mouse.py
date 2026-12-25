"""One launcher entry: retain an open supported game or use the Home controller.

Import/plan are inert. Device inspection happens only with --execute. This is
an entry dispatcher; the live session it starts follows Home and native apps.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from session import APPS,ROOT,NO_WINDOW,Session
from stereo_view import SECTION_SIZES,section_size
import picture_choice

HOME='com.yvr.spatialhome'

def positive_integer(text):
    value=int(text)
    if value<=0:raise argparse.ArgumentTypeError('Use a positive integer.')
    return value

def session_volume(text):
    value=float(text)
    if not 0<=value<=1:raise argparse.ArgumentTypeError('Use a volume from 0 to 1.')
    return value

def foreground(text):
    # Android windows in the Home run on secondary displays. Their keyboard
    # focus must not replace the primary VR task when choosing the backend.
    primary=re.search(r'(?ms)^Display #0 .*?(?=^Display #\d+ |\Z)',text)
    packages=[]
    if primary:
        packages=re.findall(r'(?m)^\s*(?:topResumedActivity=|Resumed: )ActivityRecord\{\S+ u\d+ ([\w.]+)/',primary[0])
    if not packages:
        packages=re.findall(r'(?m)^\s*topResumedActivity=ActivityRecord\{\S+ u\d+ ([\w.]+)/',text)
    if not packages:
        # A sleeping headset has no topResumedActivity. ActivityTaskManager
        # still identifies its single last resumed activity; the owner wakes
        # that same task before attaching, without resetting the Home.
        packages=re.findall(r'(?m)^\s*ResumedActivity: ActivityRecord\{\S+ u\d+ ([\w.]+)/',text)
    if len(set(packages))!=1:
        raise RuntimeError('Cannot identify one foreground headset app; no app was changed.')
    return packages[0]

def route(package):
    for key,(_,name,_) in APPS.items():
        if package==name:return key
    if package in (HOME,'com.yvr.main'):return 'home'
    raise RuntimeError('Control is not available for '+package+'. The open app was left as it was.')

def live_options(selected, package):
    # Home and existing debugger bridges retain their established route. Native
    # observation uses the guarded service-connected publisher. DeoVR can fall
    # back to its separate payload-only physical route after a clean refusal.
    # native_route lets Home and native apps share that one simulated session;
    # with physical controllers connected each entry keeps its former route.
    return {'live':True,'initial_package':package,'simulated':selected=='observe',
            'native_route':selected in ('home','observe')}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--live',action='store_true',help='Candidate: follow foreground and allow Home cursor/motion controllers switching.')
    parser.add_argument('--session')
    parser.add_argument('--stop-file',type=Path)
    parser.add_argument('--mode',choices=['cursor','controllers','view'],default='controllers',help='Mode the control window opens in; view is the picture only, with control switched on later in the same window (needs --live).')
    parser.add_argument('--video-view',choices=['2d','half_sbs'],default='2d',help=argparse.SUPPRESS)
    parser.add_argument('--mirror',choices=['standard','clean'],default='clean',help='Mirror chosen in section 1: standard (a copy of the headset screen) or clean (the straight picture the headset draws of the eye).')
    parser.add_argument('--fullscreen',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--tracking',choices=['3dof','6dof'],default='6dof',help='Tracking chosen in section 1: the view-only state uses it, and switching control off returns to it.')
    parser.add_argument('--test-input',action='store_true',help='Opt-in session-local Tk regression input; never captures the Windows cursor.')
    parser.add_argument('--sandbox-folder',type=Path,help='Opt-in session-local IPC for the isolated Sandbox client.')
    parser.add_argument('--sandbox-parent',type=int,help=argparse.SUPPRESS)
    parser.add_argument('--launcher-parent',type=positive_integer,help=argparse.SUPPRESS)
    parser.add_argument('--max-fps',type=int,choices=range(30,91),metavar='30..90',help='Frame rate chosen in section 1.')
    parser.add_argument('--max-size',type=section_size,choices=SECTION_SIZES,help='Capture quality chosen in section 1.')
    parser.add_argument('--panels-off',action='store_true',help='Keep the headset displays off during the session.')
    parser.add_argument('--audio',action='store_true',help='Headset sound on this PC; needs --live. Off by default.')
    parser.add_argument('--audio-codec',choices=['raw','opus','aac','flac'],default='raw',help='Audio codec; raw (no compression) is the default.')
    parser.add_argument('--audio-bit-rate',type=positive_integer,metavar='bits/s',help='Requested Opus/AAC bitrate; ignored for RAW/FLAC.')
    parser.add_argument('--audio-buffer-ms',type=positive_integer,default=50,metavar='ms',help='Audio queue in milliseconds; 50 by default.')
    parser.add_argument('--audio-duplicate',action=argparse.BooleanOptionalAction,default=True,help='Also keep sound playing in the headset when audio is enabled.')
    parser.add_argument('--audio-volume',type=session_volume,metavar='0..1',help='Initial volume of this PC audio session only; otherwise preserve its value.')
    parser.add_argument('--audio-mute',action=argparse.BooleanOptionalAction,default=None,help='Initial mute state of this PC audio session only; otherwise preserve its value.')
    parser.add_argument('--home-cpu-level',type=int,choices=range(0,5),metavar='0..4',help='Trial only: ask Home to hold this CPU level for the session (restored at the end).')
    parser.add_argument('--home-gpu-level',type=int,choices=range(0,6),metavar='0..5',help='Trial only, with --home-cpu-level: ask Home to hold this GPU level.')
    parser.add_argument('--home-gpu-cap',type=int,metavar='Hz',help='Trial only, with --home-cpu-level: ask Home to hold this GPU maximum.')
    parser.add_argument('--home-render-scale',type=int,choices=range(50,101),metavar='50..100',help='Trial only, with --home-cpu-level: ask Home to hold its eye-texture scale at this percentage.')
    parser.add_argument('--home-perf-keep',action='store_true',help='Trial only: leave the CPU and GPU profile applied when the session ends.')
    parser.add_argument('--video-off-after',type=int,metavar='seconds',help='Trial only: stop the picture after this many seconds; the session stays.')
    parser.add_argument('--video-bit-rate',type=int,choices=range(2,25),metavar='2..24',help='Advanced: video bit rate of the headset picture in Mbit/s (8 when omitted).')
    parser.add_argument('--picture-queue',choices=['all','two','newest'],help='Advanced: which waiting pictures the window shows (two newest when omitted).')
    picture_choice.add_arguments(parser)
    parser.add_argument('--wifi',choices=['normal','session'],help='Advanced: normal leaves the headset Wi-Fi as it is; session keeps it in low latency while the session is open (default).')
    parser.add_argument('--home-cpu-cap',type=int,metavar='kHz',help='Trial only, with --home-cpu-level: ask Home to hold this CPU maximum for the session (restored at the end).')
    parser.add_argument('--connection',choices=['wifi','usb'],default='wifi',help='Connection chosen in section 1: usb keeps the whole session on the cable.')
    parser.add_argument('--guest-pcvr',type=Path,help='View-only Raw mirror joining an active PC VR Direct connection run folder.')
    parser.add_argument('--guest-host-stop',type=Path,help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.test_input and args.sandbox_folder is not None:parser.error('Choose Sandbox or test input, not both.')
    if args.connection=='usb':
        import os
        import transport
        # The window's own connection (picture, control) goes through the cable, and so does the session's owner
        # process (Mouse/owner.py): it resolves its own connection and inherits this.
        transport.MODE='USB'
        os.environ['PFDM_CONNECTION']='USB'
    if not args.execute:
        print(json.dumps({'inert':True,'entry':'Home or existing supported native game','live_mode_switch':args.live}))
        return 0
    if args.audio and not args.live:raise ValueError('Audio opt-in needs --live.')
    if not args.session or not re.fullmatch(r'[0-9a-f]{32}',args.session) or args.stop_file is None:
        raise ValueError('Launcher session and Stop file required.')
    if args.sandbox_folder is not None:
        expected=ROOT/'HeadsetLauncher/AndroidControl/runs'/args.session/'ipc'/args.session
        if args.sandbox_folder.is_symlink() or args.sandbox_folder.resolve()!=expected.resolve() or not expected.is_dir():
            raise ValueError('Sandbox IPC must be the existing folder of this launcher session.')
        if args.sandbox_parent is None:raise ValueError('The Sandbox wrapper parent is required.')
    elif args.sandbox_parent is not None:raise ValueError('A Sandbox parent requires its session IPC folder.')
    if args.launcher_parent is not None and (args.mode!='view' or args.sandbox_folder is not None):
        raise ValueError('A launcher parent requires the host mirroring session.')
    if args.mode=='view' and not args.live:
        raise ValueError('The view-only state needs --live.')
    if args.guest_host_stop is not None and args.guest_pcvr is None:
        raise ValueError('A PC VR Direct stop file requires --guest-pcvr.')
    guest_mode=args.guest_pcvr is not None
    if guest_mode:
        if args.mode!='view' or not args.live:
            raise ValueError('Guest mirroring during PC VR Direct is view-only (--live --mode view).')
        if args.sandbox_folder is not None:
            raise ValueError('Guest mirroring during PC VR Direct cannot use Windows Sandbox.')
        if args.panels_off:
            raise ValueError('Guest mirroring during PC VR Direct cannot turn off the headset displays.')
        if args.audio:
            raise ValueError('Guest mirroring during PC VR Direct does not stream headset audio.')
        if args.mirror!='clean':
            raise ValueError('Guest mirroring during PC VR Direct uses only the Raw mirror.')
    run=ROOT/'HeadsetLauncher/Mouse/runs'/args.session
    run.mkdir(parents=True,exist_ok=False)
    import startup_sampler;startup_sampler.start(run)  # off unless HeadsetLauncher/state/trace-startup exists
    parent_process=None;awake=None;touched_headset=False
    try:
        if args.stop_file.exists():return 0
        parent_pid=args.launcher_parent if args.sandbox_folder is None else args.sandbox_parent
        if parent_pid is not None:
            from parent_process import ParentProcess
            parent_process=ParentProcess(parent_pid)
        elif (args.live and args.mode in ('cursor', 'controllers') and args.sandbox_folder is None
              and args.stop_file.resolve() == (ROOT/'HeadsetLauncher/state'/('mouse-stop-'+args.session)).resolve()):
            # Older launchers send an explicit parent only for mirroring.
            from parent_process import retain_manager_parent
            parent_process=retain_manager_parent(ROOT/'HeadsetLauncher/PFDMHeadset.exe')
        if guest_mode:
            from session import guest_video_options,read_pcvr_host
            reservation_path=ROOT/'HeadsetLauncher/state/headset-reserva.json'
            host_info=read_pcvr_host(reservation_path,host_run=args.guest_pcvr,host_stop_file=args.guest_host_stop)
            (run/'dispatch.json').write_text(json.dumps({
                'guest_mirror':True,'route':'guest_pcvr','host_session':host_info['session'],
                'host_backend':host_info['backend'],'host_backend_name':host_info['backend_name'],
                'host_run':str(args.guest_pcvr),
            },indent=2),encoding='utf-8')
            import stay_awake;awake=stay_awake.StayAwake().start()
            from game_panel import play
            raw_video={name:value for name,value in (('max_fps',args.max_fps),('max_size',args.max_size),('video_bit_rate',args.video_bit_rate*1000000 if args.video_bit_rate else None),('queue',args.picture_queue)) if value is not None}
            video=guest_video_options(raw_video,view=args.video_view)
            guest_mirror={
                'host_run':args.guest_pcvr,'host_stop_file':args.guest_host_stop,'reservation':reservation_path,
                'host_session':host_info['session'],'host_backend':host_info['backend'],
                'host_backend_name':host_info['backend_name'],'endpoint':host_info.get('endpoint'),
            }
            touched_headset=True
            play('home',adopt=True,auto_start=True,stop_file=args.stop_file,run_folder=run,test_input=args.test_input,
                 sandbox_folder=None,parent_process=parent_process,initial_mode='view',video_view=args.video_view,
                 fullscreen=args.fullscreen,live=True,initial_package=None,simulated=False,native_route=False,
                 guest_mirror=guest_mirror,
                 session_options={'video_options':video,'video_engine':'clean','wifi_mode':'normal','panels_off':False})
            result=json.loads((run/'result.json').read_text(encoding='utf-8'))
            return 0 if result.get('clean') and not result.get('errors') else 1
        probe=Session('heresphere')
        identity=probe.identity()
        activities=probe.shell('dumpsys','activity','activities')
        (run/'activities-before.txt').write_text(activities,encoding='utf-8')
        package=foreground(activities)
        if args.live:
            from live_session import live_foreground
            package=live_foreground(activities,probe.shell('dumpsys','window'))
        try:selected=route(package)
        except RuntimeError:
            if not args.live:raise
            selected='observe'
        (run/'dispatch.json').write_text(json.dumps({'identity':identity,'package':package,'route':selected},indent=2),encoding='utf-8')
        if selected=='home' and not args.live:
            # root-control owns this directory's original creation contract. It is not in the packages;
            # the Manager, pfdm.ps1 and the Sandbox wrapper all pass --live.
            if not (ROOT/'HeadsetLauncher/Mouse/root-control.py').is_file():
                raise RuntimeError('The old diagnostic Home route is not part of this copy. Start the session with --live.')
            (run/'dispatch.json').unlink();(run/'activities-before.txt').unlink();run.rmdir()
            return subprocess.call([sys.executable,'-B',str(ROOT/'HeadsetLauncher/Mouse/root-control.py'),
                '--execute','--reset-home','--session',args.session,'--stop-file',str(args.stop_file)],creationflags=NO_WINDOW)
        # Windows does not sleep while the session runs (stay_awake.py); cleared in the finally below.
        import stay_awake;awake=stay_awake.StayAwake().start()
        from game_panel import play
        video={name:value for name,value in (('max_fps',args.max_fps),('max_size',args.max_size),('video_bit_rate',args.video_bit_rate*1000000 if args.video_bit_rate else None),('queue',args.picture_queue)) if value is not None}
        video.update(picture_choice.from_arguments(args))  # nothing unless one of its flags was given
        options=live_options(selected,package) if args.live else {}
        audio_options={'audio_options':dict(enabled=True,codec=args.audio_codec,bit_rate=args.audio_bit_rate,
            buffer_ms=args.audio_buffer_ms,duplicate=args.audio_duplicate,
            initial_volume=args.audio_volume,initial_mute=args.audio_mute)} if args.audio else {}
        # Switching control on from the view-only state always uses the one native route.
        if args.mode=='view':options['native_route']=True
        touched_headset=True
        play(selected,adopt=True,auto_start=True,stop_file=args.stop_file,run_folder=run,test_input=args.test_input,sandbox_folder=args.sandbox_folder,parent_process=parent_process,initial_mode=args.mode if args.live else None,video_view=args.video_view,fullscreen=args.fullscreen,
             session_options={'video_options':video,'video_engine':args.mirror,**({'wifi_mode':args.wifi} if args.wifi else {}),'panels_off':args.panels_off,'view_tracking':'1' if args.tracking=='6dof' else '0',**audio_options,**({'home_cpu_level':args.home_cpu_level} if args.home_cpu_level is not None else {}),**({'home_cpu_cap':args.home_cpu_cap} if args.home_cpu_cap is not None else {}),**({'video_off_after':args.video_off_after} if args.video_off_after is not None else {}),**({'home_gpu_level':args.home_gpu_level} if args.home_gpu_level is not None else {}),**({'home_gpu_cap':args.home_gpu_cap} if args.home_gpu_cap is not None else {}),**({'home_render_scale':args.home_render_scale} if args.home_render_scale is not None else {}),**({'home_perf_keep':True} if args.home_perf_keep else {})},**options)
        result=json.loads((run/'result.json').read_text(encoding='utf-8'))
        return 0 if result.get('clean') and not result.get('errors') else 1
    except Exception as exc:
        via={'input_via':'via Windows Sandbox'} if args.sandbox_folder is not None else {'input_via':'via canal de teste'} if args.test_input else {}
        guest_meta={'guest_mirror':True} if guest_mode else {}
        (run/'status.json').write_text(json.dumps({'phase':'failed','error':str(exc),**guest_meta,**via}),encoding='utf-8')
        (run/'result.json').write_text(json.dumps({'clean':not touched_headset,'errors':[str(exc)],**guest_meta,**via}),encoding='utf-8')
        print(str(exc),file=sys.stderr)
        return 1
    finally:
        if awake is not None:awake.stop()
        if parent_process is not None:parent_process.close()

if __name__=='__main__':raise SystemExit(main())
