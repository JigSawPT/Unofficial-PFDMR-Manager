"""Which code reads, decodes and draws the headset picture.

With no choice made, today's code runs alone: fast_picture.py and gpu_surface.py are not even loaded. The choice comes
from section 1 ("Picture drawn by"), from the flags below, or from PFDM_VIDEO_GPU (1 or 0) when no flag was given.
A Windows Sandbox session and a mirror beside PC VR Direct always use today's code.
"""
import os

DECODERS = ('auto', 'cpu', 'd3d11va', 'cuda')


def _switch(value):
    if value is None or isinstance(value, bool):
        return value
    return {'1': True, 'on': True, 'true': True, 'yes': True,
            '0': False, 'off': False, 'false': False, 'no': False}.get(str(value).strip().lower())


def choice(video_options=None, env=None):
    """(draw with the graphics card, decoder, whether the new code runs at all) for a session's video options."""
    options = video_options or {}
    everything = _switch((os.environ if env is None else env).get('PFDM_VIDEO_GPU'))
    surface = _switch(options.get('gpu_surface'))
    if surface is None:
        surface = bool(everything)
    decoder = options.get('hw_decoder')
    if decoder is None:
        decoder = 'auto' if everything else 'cpu'
    elif decoder not in DECODERS:
        raise ValueError('Unknown video decoder: ' + repr(decoder))
    return surface, decoder, bool(surface or decoder != 'cpu' or _switch(options.get('fast_picture')))


def new_picture(video_options=None, *, sandbox=False, guest=False, env=None):
    """True when the window is to use fast_picture.py for this session."""
    return not sandbox and not guest and choice(video_options, env)[2]


def add_arguments(parser):
    parser.add_argument('--gpu-surface', choices=['on', 'off'],
                        help='Draw the picture with the graphics card (off when omitted; PFDM_VIDEO_GPU=1 switches it on).')
    parser.add_argument('--hw-decoder', choices=DECODERS,
                        help='What decodes the picture: cpu when omitted, auto lets the graphics card do it when it can.')
    parser.add_argument('--fast-picture', choices=['on', 'off'],
                        help='Trial: the newer reading and drawing code with the processor alone (off when omitted).')


def from_arguments(args):
    """Only what was asked for: no flag gives an empty dictionary."""
    chosen = {'gpu_surface': _switch(getattr(args, 'gpu_surface', None)), 'hw_decoder': getattr(args, 'hw_decoder', None),
              'fast_picture': _switch(getattr(args, 'fast_picture', None))}
    return {name: value for name, value in chosen.items() if value is not None}
