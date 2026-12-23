"""Standalone VR control: inspect, console, or local control panel."""
from pathlib import Path
import argparse
import io
import json
import math
import queue
import subprocess
import sys
import threading
import time
from session import APPS, ROOT, Session, verify_build

def panel(initial_app='heresphere'):
    import tkinter as tk
    from tkinter import ttk
    from PIL import Image, ImageTk
    window = tk.Tk()
    window.title('PFDM · Standalone VR')
    window.geometry('1120x820')
    window.minsize(850, 650)
    window.configure(bg='#101824')
    style = ttk.Style()
    style.theme_use('clam')
    style.configure('TFrame', background='#101824')
    style.configure('TLabel', background='#101824', foreground='#e7edf5', font=('Segoe UI', 11))
    style.configure('TButton', font=('Segoe UI', 11), padding=(12, 8))
    style.configure('Title.TLabel', font=('Segoe UI', 22, 'bold'))
    style.configure('Muted.TLabel', foreground='#9eafc1', font=('Segoe UI', 10))
    style.configure('TCheckbutton', background='#101824', foreground='#e7edf5', font=('Segoe UI', 10))
    outer = ttk.Frame(window, padding=22)
    outer.pack(fill='both', expand=True)
    ttk.Label(outer, text='Standalone VR', style='Title.TLabel').pack(anchor='w')
    ttk.Label(outer, text='Experimental · right controller · no root · original game APK', style='Muted.TLabel').pack(anchor='w', pady=(4, 16))
    bar = ttk.Frame(outer)
    bar.pack(fill='x')
    choice = tk.StringVar(value=APPS[initial_app][0])
    combo = ttk.Combobox(bar, textvariable=choice, values=[v[0] for v in APPS.values()], state='readonly', width=24)
    combo.pack(side='left')
    messages = queue.Queue()
    state = {'session': None, 'busy': False, 'closing': False, 'stop_requested': False, 'image': None, 'seq': 0,
             'capture': None, 'photo': None, 'frame_time': None, 'snapshot_busy': False,
             'image_box': None, 'preview_error_reported': False}
    status = tk.StringVar(value='Choose a game, then Start. Physical controllers must be off.')
    ttk.Label(outer, textvariable=status, style='Muted.TLabel', wraplength=1000).pack(anchor='w', pady=(12, 10))
    screen = tk.Canvas(outer, bg='#080e17', highlightthickness=1, highlightbackground='#29415c', cursor='crosshair')
    screen.pack(fill='both', expand=True)
    screen.create_text(430, 210, text='Your headset view appears here', fill='#9eafc1', font=('Segoe UI', 16), tags='placeholder')
    footer = ttk.Frame(outer)
    footer.pack(fill='x', pady=(12, 0))
    yaw = tk.DoubleVar(value=0)
    pitch = tk.DoubleVar(value=0)
    pointing = tk.BooleanVar(value=False)
    def background(fn):
        def work():
            try: fn()
            except Exception as exc: messages.put(('status', str(exc)))
        threading.Thread(target=work, daemon=True).start()
    def session():
        s = state['session']
        if s is None or s.closed or 'ready' not in s.report:
            raise RuntimeError('Start a session first.')
        return s
    def start():
        if state['busy'] or (state['session'] is not None and not state['session'].closed): return
        state['busy'] = True
        state['stop_requested'] = False
        combo.configure(state='disabled')
        key = next(k for k, v in APPS.items() if v[0] == choice.get())
        def work():
            s = Session(key, status=lambda text: messages.put(('status', text)))
            state['session'] = s
            try:
                s.start()
                messages.put(('started', None))
            except Exception:
                s.close()
                messages.put(('start_failed', None))
                raise
            finally:
                state['busy'] = False
                if state['stop_requested']: stop()
        background(work)
    def stop():
        if state['busy']:
            state['stop_requested'] = True
            status.set('Stopping after the current operation · headset will be restored')
            return
        state['busy'] = True
        def work():
            capture = state['capture']
            if capture is not None:
                capture.stop()
                state['capture'] = None
            s = state['session']
            errors = s.close() if s else []
            messages.put(('stopped', errors))
            state['busy'] = False
        background(work)
    ttk.Button(bar, text='Start', command=start).pack(side='left', padx=8)
    ttk.Button(bar, text='Stop & restore', command=stop).pack(side='left')
    inputs = queue.Queue()
    pose_generation = [0]
    def input_worker():
        while True:
            target, kind, pose, generation = inputs.get()
            try:
                if target.closed or state['session'] is not target: continue
                if kind == 'pose' and generation != pose_generation[0]: continue
                target.send(*pose)
                if kind != 'pose':
                    target.pulse(trigger=1 if kind == 'trigger' else 0,
                                 buttons={'a': 1, 'b': 2}.get(kind, 0))
            except Exception as exc: messages.put(('status', str(exc)))
    threading.Thread(target=input_worker, daemon=True).start()
    def pulse(kind):
        try:
            target = session()
            inputs.put((target, kind, (float(yaw.get()), float(pitch.get())), pose_generation[0]))
        except Exception as exc: messages.put(('status', str(exc)))
    ttk.Button(footer, text='Trigger', command=lambda: pulse('trigger')).pack(side='left')
    ttk.Button(footer, text='A', command=lambda: pulse('a')).pack(side='left', padx=7)
    ttk.Button(footer, text='B', command=lambda: pulse('b')).pack(side='left')
    ttk.Checkbutton(footer, text='Point with mouse', variable=pointing).pack(side='left', padx=15)
    def move(*unused):
        s = state['session']
        if s is not None and not s.closed and 'ready' in s.report and not any(s.held):
            pose_generation[0] += 1
            inputs.put((s, 'pose', (float(yaw.get()), float(pitch.get())), pose_generation[0]))
    trim = ttk.Frame(outer)
    trim.pack(fill='x', pady=(8, 0))
    ttk.Label(trim, text='Yaw').pack(side='left')
    ttk.Scale(trim, variable=yaw, from_=-90, to=90, command=move).pack(side='left', fill='x', expand=True, padx=10)
    ttk.Spinbox(trim, textvariable=yaw, from_=-90, to=90, increment=1, width=6, command=move).pack(side='left')
    ttk.Label(trim, text='Pitch').pack(side='left')
    ttk.Scale(trim, variable=pitch, from_=-120, to=120, command=move).pack(side='left', fill='x', expand=True, padx=10)
    ttk.Spinbox(trim, textvariable=pitch, from_=-120, to=120, increment=1, width=6, command=move).pack(side='left')
    def centre():
        yaw.set(0);pitch.set(0);move()
    ttk.Button(trim, text='Centre', command=centre).pack(side='right')
    def mouse(event):
        box = state['image_box']
        if not pointing.get() or box is None: return False
        x, y, w, h = box
        u, v = (event.x-x)/w, (event.y-y)/h
        if not (0 <= u <= 1 and 0 <= v <= 1): return False
        yaw.set(math.degrees(math.atan((.5-u)*2*math.tan(math.radians(50)))))
        pitch.set(math.degrees(math.atan((.5-v)*2)))
        move()
        return True
    screen.bind('<Motion>', mouse)
    screen.bind('<Button-1>', lambda event: pulse('trigger') if mouse(event) else None)
    ttk.Label(outer, text='Gameplay remains experimental. Stop restores the headset.',
              style='Muted.TLabel', wraplength=1000).pack(anchor='w', pady=(10, 0))
    def draw(jpeg, timestamp):
        image = Image.open(io.BytesIO(jpeg))
        image.thumbnail((max(100, screen.winfo_width()), max(100, screen.winfo_height())))
        photo = ImageTk.PhotoImage(image)
        state['photo'] = photo
        screen.delete('all')
        cx, cy = screen.winfo_width() // 2, screen.winfo_height() // 2
        screen.create_image(cx, cy, image=photo)
        state['image_box'] = (cx-image.width/2, cy-image.height/2, image.width, image.height)
        state['frame_time'] = timestamp
    def live():
        def work():
            from preview import PreviewStream
            s = session()
            old = state['capture']
            if old is not None: old.stop()
            state['capture'] = PreviewStream(s).start()
            state['seq'] = 0
            state['preview_error_reported'] = False
            messages.put(('status', 'Ready · live headset preview · right controller'))
        background(work)
    def snapshot():
        if state['snapshot_busy']: return
        state['snapshot_busy'] = True
        def work():
            try:
                s = session()
                p = subprocess.run([str(s.adb), '-s', s.endpoint, 'exec-out', 'screencap', '-p'], capture_output=True,
                                   timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=True)
                stamp = time.monotonic()
                name = 'snapshot-' + str(time.time_ns())
                (s.output / (name + '-raw.png')).write_bytes(p.stdout)
                im = Image.open(io.BytesIO(p.stdout))
                if im.size != (7104, 3840): raise RuntimeError('Unexpected headset raster.')
                im = im.crop((0, 0, 3552, 3840)).transpose(Image.Transpose.ROTATE_90)
                data = io.BytesIO();im.save(data, format='JPEG', quality=85)
                (s.output / (name + '.json')).write_text(json.dumps({'source': 'Android display 0 screencap',
                    'raw': name + '-raw.png', 'crop': [0, 0, 3552, 3840], 'rotation': '90 CCW', 'resized_in_panel': True}), encoding='utf-8')
                messages.put(('image', (data.getvalue(), stamp)))
                messages.put(('status', 'Full original screenshot saved in the session folder'))
            finally: state['snapshot_busy'] = False
        background(work)
    ttk.Button(footer, text='Save screenshot', command=snapshot).pack(side='right')
    ttk.Button(footer, text='Live view', command=live).pack(side='right', padx=7)
    def tick():
        while not messages.empty():
            kind, value = messages.get()
            if kind == 'status': status.set(value)
            elif kind == 'started': live()
            elif kind == 'start_failed': combo.configure(state='readonly')
            elif kind == 'image': draw(*value)
            elif kind == 'stopped':
                status.set('Stopped · headset restored' if not value else 'Check cleanup: ' + '; '.join(value))
                combo.configure(state='readonly')
                if state['closing']: window.destroy();return
        capture = state['capture']
        if capture is not None:
            frame = capture.latest()
            if frame is not None and frame[0] != state['seq']:
                state['seq'] = frame[0]
                draw(frame[2], frame[1])
            if capture.error and not state['preview_error_reported']:
                state['preview_error_reported'] = True
                status.set('Live preview paused · use Live view to retry; controls remain active')
        if state['frame_time'] is not None:
            age = time.monotonic() - state['frame_time']
            window.title(f'PFDM · Standalone VR · image {age:.1f}s old')
        if state['session'] is not None and state['session'].closed and not state['busy']:
            combo.configure(state='readonly')
        window.after(100, tick)
    def close():
        state['closing'] = True
        stop()
    window.protocol('WM_DELETE_WINDOW', close)
    window.after(100, tick)
    window.mainloop()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['inspect', 'console', 'panel', 'play', 'self-check'])
    parser.add_argument('--app', choices=APPS, default='heresphere')
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--test-input', action='store_true',help='Enable session-local input for regressions without the Windows cursor.')
    parser.add_argument('--run-folder',type=Path)
    args = parser.parse_args()
    if args.action == 'self-check':
        receipt = verify_build()
        print(json.dumps({'build_verified': True, 'candidate': True, 'firmware': receipt['firmware'], 'device_contacted': False}))
        return
    if args.action == 'inspect':
        print(json.dumps(Session(args.app).inspect(), indent=2));return
    if not args.execute:
        parser.error('Explicit --execute required for headset control.')
    if args.action == 'panel': panel(args.app);return
    if args.action == 'play':
        if args.test_input and args.run_folder is None:parser.error('--test-input requires --run-folder for this session.')
        from game_panel import play
        play(args.app,run_folder=args.run_folder,test_input=args.test_input);return
    s = Session(args.app, status=print)
    try:
        s.start()
        print('Commands: pose YAW PITCH | a | b | trigger | quit')
        while not s.closed:
            text = input('standalone> ').strip().lower().split()
            if not text: continue
            if text == ['quit']: break
            if text[0] == 'pose' and len(text) == 3: s.send(float(text[1]), float(text[2]))
            elif text == ['a']: s.pulse(buttons=1)
            elif text == ['b']: s.pulse(buttons=2)
            elif text == ['trigger']: s.pulse(trigger=1)
            else: print('Unknown command; nothing sent.')
    finally:
        errors = s.close()
        print(json.dumps({'session': str(s.output), 'cleanup_errors': errors}))

if __name__ == '__main__': main()
