"""The graphics card draws the headset picture: a Direct3D 11 surface inside the control window's canvas.

Loaded only when the graphics card was chosen (picture_choice.py). It uses the DLLs Windows already has. The surface is
a disabled child window below every label of the canvas: clicks, keys and the mouse pointer stay with the canvas.
"""
import ctypes
from ctypes import wintypes
from collections import deque
import math
import sys
import threading
from types import SimpleNamespace
import uuid
import weakref

from stereo_view import checked_view, eye_geometry

NAVY_RGB = (21, 23, 27)  # window_theme.NAVY


def view_dimensions(width, height, *, pair, view, rotate):
    """(width, height) of the whole view, before it is fitted to the window: the size of the picture JPEG had."""
    eye = width // 2 if pair else width
    return (height, eye) if rotate else (eye, height)


def canvas_layout(view_size, canvas_size, *, view='2d', top=0):
    """Where the picture goes in the canvas, by the same rules as today's painting (fit_image and eye_geometry)."""
    from control_layout import fit_image
    width, height = int(view_size[0]), int(view_size[1])
    canvas_width, canvas_height = int(canvas_size[0]), int(canvas_size[1])
    top = max(0, int(top))
    room = max(1, canvas_height - top)
    layout = {'view_size': (width, height), 'canvas_size': (canvas_width, canvas_height), 'top': top}
    if view == 'half_sbs':
        size, eyes = eye_geometry(SimpleNamespace(width=width, height=height), (canvas_width, room))
        layout.update(fitted_size=size, image_rect=(0, top, *size), local_eye_rects=eyes,
                      eye_rects={eye: (x, y + top, w, h) for eye, (x, y, w, h) in eyes.items()})
    else:
        fitted = fit_image((width, height), (canvas_width, room))
        layout.update(fitted_size=fitted, local_eye_rects=None, eye_rects=None,
                      image_rect=((canvas_width - fitted[0]) // 2, top + (room - fitted[1]) // 2, *fitted))
    return layout


_D3D11_HLSL = r"""
cbuffer Params : register(b0) {
    float4 left_rect;    // x, y, w, h in backbuffer pixels
    float4 right_rect;   // x, y, w, h in backbuffer pixels
    float4 flags;        // x: is_sbs, y: is_pair, z: is_rotate, w: mode (0=nv12, 1=yuv420p)
    float4 src_info;     // x: src_w, y: src_h, z: is_bt709, w: is_full_range
    float4 bg_color;     // r, g, b, roll_rad
    float4 roll_info;    // x: cos(roll), y: sin(roll), z: stretch, w: has_roll
    float4 taps;         // x, y: samples per pixel across and down (1 when the picture is not reduced)
};

Texture2D<float>  tex_y  : register(t0);
Texture2D<float2> tex_uv : register(t1);
Texture2D<float>  tex_u  : register(t2);
Texture2D<float>  tex_v  : register(t3);
SamplerState samp : register(s0);

struct VSOut {
    float4 pos : SV_Position;
};

VSOut VSMain(uint id : SV_VertexID) {
    VSOut o;
    float2 uv = float2((id << 1) & 2, id & 2);
    o.pos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
    return o;
}

float3 yuv_to_rgb(float y, float u, float v) {
    float yc, uc, vc;
    if (src_info.w > 0.5) {
        yc = y;
        uc = u - 128.0 / 255.0;
        vc = v - 128.0 / 255.0;
    } else {
        yc = (y - 16.0 / 255.0) * (255.0 / 219.0);
        uc = (u - 128.0 / 255.0) * (255.0 / 224.0);
        vc = (v - 128.0 / 255.0) * (255.0 / 224.0);
    }
    if (src_info.z > 0.5) {
        // BT.709
        return saturate(float3(
            yc + 1.5748   * vc,
            yc - 0.187324 * uc - 0.468124 * vc,
            yc + 1.8556   * uc
        ));
    }
    // BT.601 (matches FFmpeg swscale default for unspecified/bt470bg/smpte170m)
    return saturate(float3(
        yc + 1.402    * vc,
        yc - 0.344136 * uc - 0.714136 * vc,
        yc + 1.772    * uc
    ));
}

float4 sample_eye(float2 px, float4 rect, float eye_index) {
    float2 p = px;
    if (roll_info.w > 0.5) {
        float2 c = rect.xy + rect.zw * 0.5;
        float dx = (p.x - c.x) * roll_info.z;
        float dy = (p.y - c.y);
        float sx = c.x + (dx * roll_info.x - dy * roll_info.y) / roll_info.z;
        float sy = c.y + (dx * roll_info.y + dy * roll_info.x);
        if (sx < rect.x || sx >= rect.x + rect.z || sy < rect.y || sy >= rect.y + rect.w) {
            return float4(0.0, 0.0, 0.0, 1.0);
        }
        p = float2(sx, sy);
    }
    float2 euv = (p - rect.xy) / rect.zw;
    float2 suv = (flags.z > 0.5) ? float2(1.0 - euv.y, euv.x) : euv;

    float min_x = 0.5 / src_info.x;
    float max_x = 1.0 - min_x;
    float min_y = 0.5 / src_info.y;
    float max_y = 1.0 - min_y;

    if (flags.y > 0.5) {
        if (eye_index < 0.5) {
            suv.x = clamp(suv.x * 0.5, min_x, 0.5 - min_x);
        } else {
            suv.x = clamp(0.5 + suv.x * 0.5, 0.5 + min_x, max_x);
        }
    } else {
        suv.x = clamp(suv.x, min_x, max_x);
    }
    suv.y = clamp(suv.y, min_y, max_y);

    float y = tex_y.SampleLevel(samp, suv, 0);
    float u, v;
    if (flags.w < 0.5) {
        float2 uv = tex_uv.SampleLevel(samp, suv, 0);
        u = uv.x;
        v = uv.y;
    } else {
        u = tex_u.SampleLevel(samp, suv, 0);
        v = tex_v.SampleLevel(samp, suv, 0);
    }
    return float4(yuv_to_rgb(y, u, v), 1.0);
}

// A picture larger than its place on screen: every pixel averages what it covers, so small text stays readable.
float4 reduce_eye(float2 px, float4 rect, float eye_index) {
    int across = (int)taps.x, down = (int)taps.y;
    if (across * down <= 1) return sample_eye(px, rect, eye_index);
    float4 sum = 0.0;
    float total = 0.0;
    for (int j = 0; j < down; j++) {
        for (int i = 0; i < across; i++) {
            float2 o = float2((i + 0.5) / across, (j + 0.5) / down) * 2.0 - 1.0;
            float weight = (1.0 - abs(o.x)) * (1.0 - abs(o.y));
            sum += weight * sample_eye(px + o, rect, eye_index);
            total += weight;
        }
    }
    return sum / total;
}

float4 PSMain(VSOut inp) : SV_Target {
    float2 px = inp.pos.xy;
    if (px.x >= left_rect.x && px.x < left_rect.x + left_rect.z &&
        px.y >= left_rect.y && px.y < left_rect.y + left_rect.w) {
        return reduce_eye(px, left_rect, 0.0);
    }
    if (flags.x > 0.5 &&
        px.x >= right_rect.x && px.x < right_rect.x + right_rect.z &&
        px.y >= right_rect.y && px.y < right_rect.y + right_rect.w) {
        return reduce_eye(px, right_rect, 1.0);
    }
    return float4(bg_color.rgb, 1.0);
}
"""


class _GUID(ctypes.Structure):
    _fields_ = [
        ('Data1', wintypes.DWORD),
        ('Data2', wintypes.WORD),
        ('Data3', wintypes.WORD),
        ('Data4', ctypes.c_ubyte * 8),
    ]


def _make_guid(text):
    u = uuid.UUID(text)
    d4 = (ctypes.c_ubyte * 8)(*u.bytes[8:])
    return _GUID(u.time_low, u.time_mid, u.time_hi_version, d4)


class _DXGI_RATIONAL(ctypes.Structure):
    _fields_ = [('Numerator', wintypes.UINT), ('Denominator', wintypes.UINT)]


class _DXGI_MODE_DESC(ctypes.Structure):
    _fields_ = [
        ('Width', wintypes.UINT),
        ('Height', wintypes.UINT),
        ('RefreshRate', _DXGI_RATIONAL),
        ('Format', wintypes.UINT),
        ('ScanlineOrdering', wintypes.UINT),
        ('Scaling', wintypes.UINT),
    ]


class _DXGI_SAMPLE_DESC(ctypes.Structure):
    _fields_ = [('Count', wintypes.UINT), ('Quality', wintypes.UINT)]


class _DXGI_SWAP_CHAIN_DESC(ctypes.Structure):
    _fields_ = [
        ('BufferDesc', _DXGI_MODE_DESC),
        ('SampleDesc', _DXGI_SAMPLE_DESC),
        ('BufferUsage', wintypes.UINT),
        ('BufferCount', wintypes.UINT),
        ('OutputWindow', wintypes.HWND),
        ('Windowed', wintypes.BOOL),
        ('SwapEffect', wintypes.UINT),
        ('Flags', wintypes.UINT),
    ]


class _D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [
        ('Width', wintypes.UINT),
        ('Height', wintypes.UINT),
        ('MipLevels', wintypes.UINT),
        ('ArraySize', wintypes.UINT),
        ('Format', wintypes.UINT),
        ('SampleDesc', _DXGI_SAMPLE_DESC),
        ('Usage', wintypes.UINT),
        ('BindFlags', wintypes.UINT),
        ('CPUAccessFlags', wintypes.UINT),
        ('MiscFlags', wintypes.UINT),
    ]


class _D3D11_TEX2D_SRV(ctypes.Structure):
    _fields_ = [('MostDetailedMip', wintypes.UINT), ('MipLevels', wintypes.UINT)]


class _D3D11_SHADER_RESOURCE_VIEW_DESC(ctypes.Structure):
    _fields_ = [
        ('Format', wintypes.UINT),
        ('ViewDimension', wintypes.UINT),
        ('Texture2D', _D3D11_TEX2D_SRV),
        ('_pad', wintypes.UINT * 2),
    ]


class _D3D11_BUFFER_DESC(ctypes.Structure):
    _fields_ = [
        ('ByteWidth', wintypes.UINT),
        ('Usage', wintypes.UINT),
        ('BindFlags', wintypes.UINT),
        ('CPUAccessFlags', wintypes.UINT),
        ('MiscFlags', wintypes.UINT),
        ('StructureByteStride', wintypes.UINT),
    ]


class _D3D11_SAMPLER_DESC(ctypes.Structure):
    _fields_ = [
        ('Filter', wintypes.UINT),
        ('AddressU', wintypes.UINT),
        ('AddressV', wintypes.UINT),
        ('AddressW', wintypes.UINT),
        ('MipLODBias', ctypes.c_float),
        ('MaxAnisotropy', wintypes.UINT),
        ('ComparisonFunc', wintypes.UINT),
        ('BorderColor', ctypes.c_float * 4),
        ('MinLOD', ctypes.c_float),
        ('MaxLOD', ctypes.c_float),
    ]


class _D3D11_VIEWPORT(ctypes.Structure):
    _fields_ = [
        ('TopLeftX', ctypes.c_float),
        ('TopLeftY', ctypes.c_float),
        ('Width', ctypes.c_float),
        ('Height', ctypes.c_float),
        ('MinDepth', ctypes.c_float),
        ('MaxDepth', ctypes.c_float),
    ]


class _D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [
        ('pData', ctypes.c_void_p),
        ('RowPitch', wintypes.UINT),
        ('DepthPitch', wintypes.UINT),
    ]


class _D3D11_PARAMS(ctypes.Structure):
    _fields_ = [
        ('left_rect', ctypes.c_float * 4),
        ('right_rect', ctypes.c_float * 4),
        ('flags', ctypes.c_float * 4),
        ('src_info', ctypes.c_float * 4),
        ('bg_color', ctypes.c_float * 4),
        ('roll_info', ctypes.c_float * 4),
        ('taps', ctypes.c_float * 4),
    ]


def _taps(width, height, pair, rotate, rect):
    """Samples per screen pixel, across and down, for an eye of this size drawn in this place: one for every picture
    pixel it covers, 6 x 6 at most, and one alone when the picture is not reduced."""
    shown = view_dimensions(width, height, pair=pair, view='2d', rotate=rotate)
    ratios = [source / max(1, place) for source, place in zip(shown, rect[2:])]
    across, down = (min(6, math.ceil(2 * ratio)) if ratio > 1 else 1 for ratio in ratios)
    return float(across), float(down), 0.0, 0.0


class _DXGI_ADAPTER_DESC1(ctypes.Structure):
    _fields_ = [
        ('Description', ctypes.c_wchar * 128),
        ('VendorId', wintypes.UINT),
        ('DeviceId', wintypes.UINT),
        ('SubSysId', wintypes.UINT),
        ('Revision', wintypes.UINT),
        ('DedicatedVideoMemory', ctypes.c_size_t),
        ('DedicatedSystemMemory', ctypes.c_size_t),
        ('SharedSystemMemory', ctypes.c_size_t),
        ('AdapterLuid', ctypes.c_longlong),
        ('Flags', wintypes.UINT),
    ]


_IID_IDXGIFactory1 = _make_guid('770aae78-f26f-4dba-a829-253c83d1b387')
_IID_ID3D11Texture2D = _make_guid('6f15aaf2-d208-4e89-9ab4-489535d34f9c')
_IID_IDXGIDevice = _make_guid('54ec77fa-1377-44e6-8c32-88fd5f44c84c')
_IID_IDXGIFactory = _make_guid('7b7166ec-21c7-44ae-b21a-c9ae321ae369')
_IID_ID3D10Multithread = _make_guid('9b7e4e00-342c-4106-a19f-4f2704f689f0')

_DXGI_FORMAT_R8G8B8A8_UNORM = 28
_DXGI_FORMAT_R8G8_UNORM = 49
_DXGI_FORMAT_R8_UNORM = 61
_DXGI_FORMAT_B8G8R8A8_UNORM = 87
_DXGI_FORMAT_NV12 = 103
_DXGI_USAGE_RENDER_TARGET_OUTPUT = 0x20
_DXGI_SWAP_EFFECT_DISCARD = 0
_D3D11_SDK_VERSION = 7
_D3D_DRIVER_TYPE_UNKNOWN = 0   # with a graphics card named
_D3D_DRIVER_TYPE_HARDWARE = 1
_D3D11_USAGE_DEFAULT = 0
_D3D11_USAGE_DYNAMIC = 2
_D3D11_USAGE_STAGING = 3
_D3D11_BIND_CONSTANT_BUFFER = 0x4
_D3D11_BIND_SHADER_RESOURCE = 0x8
_D3D11_CPU_ACCESS_WRITE = 0x10000
_D3D11_CPU_ACCESS_READ = 0x20000
_D3D11_MAP_READ = 1
_D3D11_MAP_WRITE_DISCARD = 4
_D3D11_SRV_DIMENSION_TEXTURE2D = 4
_D3D11_FILTER_MIN_MAG_MIP_LINEAR = 0x15
_D3D11_TEXTURE_ADDRESS_CLAMP = 3
_D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST = 4

_WS_CHILD = 0x40000000
_WS_VISIBLE = 0x10000000
_WS_DISABLED = 0x08000000
_WS_CLIPSIBLINGS = 0x04000000
_HWND_BOTTOM = wintypes.HWND(1)
_SWP_NOACTIVATE = 0x0010
_SWP_SHOWWINDOW = 0x0040
_SWP_ASYNCWINDOWPOS = 0x4000
_SW_HIDE = 0
_SW_SHOWNA = 8
_WM_CLOSE = 0x0010
_WM_PAINT = 0x000F

_DXGI_DEVICE_LOST_HRS = {
    0x887A0005: 'DXGI_ERROR_DEVICE_REMOVED',
    0x887A0006: 'DXGI_ERROR_DEVICE_HUNG',
    0x887A0007: 'DXGI_ERROR_DEVICE_RESET',
    0x887A0020: 'DXGI_ERROR_DRIVER_INTERNAL_ERROR',
    0x887A0026: 'DXGI_ERROR_ACCESS_LOST',
}


class D3D11DeviceLostError(OSError):
    """Raised when DXGI/D3D11 reports a lost, hung, reset, or access-lost graphics device."""


_LIBRARIES = {}


def _library(name):
    """This module's own handle: setting argument types here never changes another module's calls."""
    if name not in _LIBRARIES:
        _LIBRARIES[name] = ctypes.WinDLL(name)
    return _LIBRARIES[name]


def _user32():
    return _library('user32')


def _check_hr(hr, action):
    """Validate a COM HRESULT: raise D3D11DeviceLostError on device loss, OSError on any negative HRESULT."""
    val = int(hr)
    if val == 0:
        return 0
    uhr = val & 0xFFFFFFFF
    if uhr in _DXGI_DEVICE_LOST_HRS:
        raise D3D11DeviceLostError('%s failed: %s (0x%08x)' % (action, _DXGI_DEVICE_LOST_HRS[uhr], uhr))
    if val < 0:
        raise OSError('%s failed: 0x%08x' % (action, uhr))
    # Positive non-zero HRESULTs (e.g. DXGI_STATUS_OCCLUDED = 0x087A0001) are non-fatal status codes.
    return val


def _com_call(ptr, slot, restype, *argtypes):
    if not ptr:
        raise ValueError('Null COM interface pointer')
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    if not vtable:
        raise ValueError('Null COM vtable pointer')
    fn_ptr = vtable[slot]
    if not fn_ptr:
        raise ValueError('Null COM vtable slot %d' % slot)
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(fn_ptr)


def _com_release(ptr):
    if ptr:
        try:
            _com_call(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass


def _com_addref(ptr):
    if ptr:
        _com_call(ptr, 1, ctypes.c_ulong)(ptr)


def _com_qi(ptr, iid):
    out = ctypes.c_void_p()
    hr = _com_call(ptr, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
        ptr, ctypes.byref(iid), ctypes.byref(out)
    )
    _check_hr(hr, 'QueryInterface')
    return out.value


_PAINT_REQUESTS = set()
_D3D11_CLASS_LOCK = threading.Lock()
_D3D11_CLASS_REGISTERED = False
_D3D11_WNDPROC = None
_D3D11_SHADER_CACHE = None


def _adapters():
    """[(pointer, name, its own memory)] in Windows' order, software ones left out as None. The caller releases them."""
    factory = ctypes.c_void_p()
    _check_hr(_library('dxgi').CreateDXGIFactory1(ctypes.byref(_IID_IDXGIFactory1), ctypes.byref(factory)), 'CreateDXGIFactory1')
    found = []
    try:
        while True:
            adapter = ctypes.c_void_p()
            if _com_call(factory.value, 12, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(
                    factory.value, len(found), ctypes.byref(adapter)) != 0:
                return found
            about = _DXGI_ADAPTER_DESC1()
            _com_call(adapter.value, 10, ctypes.c_long, ctypes.POINTER(_DXGI_ADAPTER_DESC1))(adapter.value, ctypes.byref(about))
            if about.Flags & 2:   # drawn by the processor
                _com_release(adapter.value)
                found.append(None)
            else:
                found.append((adapter.value, about.Description, about.DedicatedVideoMemory))
    finally:
        _com_release(factory.value)


def strongest_adapter():
    """(place in Windows' list, name) of the graphics card with the most memory of its own, or None.

    A PC with a graphics card and graphics in the processor can list the weaker one first."""
    try:
        found = _adapters()
    except Exception:
        return None
    best = max((index for index, item in enumerate(found) if item), key=lambda index: found[index][2], default=None)
    for item in found:
        if item:
            _com_release(item[0])
    return None if best is None else (best, found[best][1])


def _compile_d3d11_shaders():
    global _D3D11_SHADER_CACHE
    if _D3D11_SHADER_CACHE is not None:
        return _D3D11_SHADER_CACHE
    d3dc = _library('d3dcompiler_47')
    src = _D3D11_HLSL.encode('ascii')

    def _compile(entry, target):
        code = ctypes.c_void_p()
        err = ctypes.c_void_p()
        hr = d3dc.D3DCompile(
            src,
            len(src),
            None,
            None,
            None,
            entry.encode('ascii'),
            target.encode('ascii'),
            0,
            0,
            ctypes.byref(code),
            ctypes.byref(err),
        )
        if hr != 0:
            msg = ''
            if err.value:
                ptr = _com_call(err.value, 3, ctypes.c_void_p)(err.value)
                size = _com_call(err.value, 4, ctypes.c_size_t)(err.value)
                msg = ctypes.string_at(ptr, size).decode('utf-8', 'replace')
                _com_release(err.value)
            raise RuntimeError('HLSL compile failed (%s): %s' % (entry, msg))
        ptr = _com_call(code.value, 3, ctypes.c_void_p)(code.value)
        size = _com_call(code.value, 4, ctypes.c_size_t)(code.value)
        bytecode = ctypes.string_at(ptr, size)
        _com_release(code.value)
        return bytecode

    _D3D11_SHADER_CACHE = (_compile('VSMain', 'vs_5_0'), _compile('PSMain', 'ps_5_0'))
    return _D3D11_SHADER_CACHE


def _ensure_surface_wndclass():
    global _D3D11_CLASS_REGISTERED, _D3D11_WNDPROC
    with _D3D11_CLASS_LOCK:
        if _D3D11_CLASS_REGISTERED:
            return
        user32 = _library('user32')
        kernel32 = _library('kernel32')
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

        def _wndproc(hwnd, msg, wp, lp):
            if msg == _WM_PAINT:
                # A label over the picture went away, or the window came back: Windows wants this part drawn again.
                _PAINT_REQUESTS.add(hwnd)
            if msg == _WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        _D3D11_WNDPROC = WNDPROC(_wndproc)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ('style', wintypes.UINT),
                ('lpfnWndProc', WNDPROC),
                ('cbClsExtra', ctypes.c_int),
                ('cbWndExtra', ctypes.c_int),
                ('hInstance', wintypes.HINSTANCE),
                ('hIcon', wintypes.HANDLE),
                ('hCursor', wintypes.HANDLE),
                ('hbrBackground', wintypes.HANDLE),
                ('lpszMenuName', wintypes.LPCWSTR),
                ('lpszClassName', wintypes.LPCWSTR),
            ]

        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.style = 0x0020  # CS_OWNDC
        wc.lpfnWndProc = _D3D11_WNDPROC
        wc.hInstance = hinst
        wc.lpszClassName = 'PFDMVideoSurface'
        user32.RegisterClassW(ctypes.byref(wc))
        _D3D11_CLASS_REGISTERED = True


def d3d11_available():
    """True when Windows built-in D3D11/DXGI/D3DCompiler DLLs are loadable."""
    if sys.platform != 'win32':
        return False
    try:
        _ = _library('d3d11')
        _ = _library('dxgi')
        _ = _library('d3dcompiler_47')
        return True
    except Exception:
        return False


class GpuFrameSnapshot:
    """Immutable per-sequence source holder for a GPU-presented frame.

    Keeps a dedicated GPU NV12 texture while the surface is open (zero CPU readback on the hot path),
    and detaches automatically into a lightweight CPU NV12 VideoFrame before D3D11 teardown so
    save_snapshot() succeeds even after the surface closes or newer frames overwrite the display texture.
    """

    def __init__(self, surface, tex, width, height, colorspace=0, color_range=0):
        self._surface_ref = weakref.ref(surface)
        self._tex = tex
        self.width = int(width)
        self.height = int(height)
        self.colorspace = colorspace
        self.color_range = color_range
        self._cpu_frame = None

    def _detach_to_cpu_locked(self, surface):
        """Read back our private GPU texture into a CPU NV12 VideoFrame while surface._lock is held."""
        tex = self._tex
        if not tex:
            return
        if self._cpu_frame is None:
            try:
                self._cpu_frame = surface._readback_nv12_frame_locked(
                    tex, self.width, self.height, self.colorspace, self.color_range
                )
            except Exception:
                self._cpu_frame = None
        self._tex = None
        _com_release(tex)

    def to_frame(self):
        """The picture in this PC's memory (NV12), or None when the graphics card no longer has it."""
        if self._cpu_frame is not None:
            return self._cpu_frame
        surface = self._surface_ref()
        if surface is None:
            return None
        with surface._lock:
            if self._cpu_frame is None and self._tex and not surface.closed:
                self._cpu_frame = surface._readback_nv12_frame_locked(
                    self._tex, self.width, self.height, self.colorspace, self.color_range
                )
            return self._cpu_frame

    def to_image(self):
        frame = self.to_frame()
        return None if frame is None else frame.to_image()

    def __del__(self):
        tex = getattr(self, '_tex', None)
        if not tex:
            return
        self._tex = None
        surface = self._surface_ref() if getattr(self, '_surface_ref', None) is not None else None
        if surface is not None and not surface.closed:
            # Lock-free handoff back to surface pool (avoids deadlock if GC runs while _lock is held).
            surface._retired_snapshot_tex.append((tex, (self.width, self.height)))
        else:
            _com_release(tex)


BUSY = 'busy'  # redraw_last: the drawing thread holds the surface


class D3D11VideoSurface:
    """Native Direct3D 11 child window inside a Tk Canvas for GPU YUV->RGB + rotate + Half-SBS presentation.

    The child HWND uses WS_DISABLED (every mouse/keyboard event passes through to Tk Canvas) and stays at HWND_BOTTOM
    (every Tk overlay widget stays visible above the video). Works with BOTH zero-copy d3d11va GPU frames AND CPU
    yuv420p/nv12 frames via built-in Windows DLLs (zero extra portable-package dependencies).
    """

    def __init__(self, parent_hwnd, width, height, *, bg_rgb=NAVY_RGB):
        if not d3d11_available():
            raise RuntimeError('Direct3D 11 is not available on this system.')
        _ensure_surface_wndclass()
        self._lock = threading.Lock()
        self._owner_thread_id = threading.get_ident()
        self.parent_hwnd = int(parent_hwnd)
        self.width = max(2, int(width))
        self.height = max(2, int(height))
        self._target_size = (self.width, self.height)
        self.bg_rgb = tuple(bg_rgb)
        self.closed = False
        self.visible = True
        self.failed = False
        self.backend = 'd3d11'
        self.zero_copy = False
        self.error = None

        user32 = _library('user32')
        kernel32 = _library('kernel32')
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        hwnd = user32.CreateWindowExW(
            0,
            'PFDMVideoSurface',
            None,
            _WS_CHILD | _WS_VISIBLE | _WS_DISABLED | _WS_CLIPSIBLINGS,
            0,
            0,
            self.width,
            self.height,
            wintypes.HWND(self.parent_hwnd),
            None,
            kernel32.GetModuleHandleW(None),
            None,
        )
        if not hwnd:
            raise OSError('CreateWindowExW failed for D3D11 video surface.')
        self.hwnd = int(hwnd)
        user32.SetWindowPos(
            wintypes.HWND(self.hwnd),
            _HWND_BOTTOM,
            0,
            0,
            self.width,
            self.height,
            _SWP_NOACTIVATE | _SWP_SHOWWINDOW,
        )

        # Device & pipeline state (lazily created on first present so d3d11va can share FFmpeg's exact ID3D11Device)
        self._dev = None
        self._ctx = None
        self._mt = None
        self._sc = None
        self._rtv = None
        self._vs = None
        self._ps = None
        self._cb = None
        self._samp = None
        self._nv12_tex = None
        self._nv12_size = None
        self._nv12_srv_y = None
        self._nv12_srv_uv = None
        self._cpu_fmt = None
        self._cpu_size = None
        self._cpu_tex_y = None
        self._cpu_tex_u = None
        self._cpu_tex_v = None
        self._cpu_srv_y = None
        self._cpu_srv_u = None
        self._cpu_srv_v = None
        self._last_mode = None
        self._last_params = None
        self._last_src_meta = None
        self._last_present_meta = None
        self._live_snapshots = weakref.WeakSet()
        self._snapshot_pool = []
        self._retired_snapshot_tex = deque()

    def take_paint_request(self):
        """True once after Windows asked for the surface to be drawn again."""
        if self.hwnd in _PAINT_REQUESTS:
            _PAINT_REQUESTS.discard(self.hwnd)
            return True
        return False

    def set_bounds(self, width, height):
        """Update child HWND size from the Tk UI thread (never blocks on GPU lock)."""
        if self.closed or not self.hwnd:
            return
        w, h = max(2, int(width)), max(2, int(height))
        if (w, h) == self._target_size:
            return
        self._target_size = (w, h)
        try:
            _library('user32').SetWindowPos(
                wintypes.HWND(self.hwnd),
                _HWND_BOTTOM,
                0,
                0,
                w,
                h,
                _SWP_NOACTIVATE | _SWP_ASYNCWINDOWPOS,
            )
        except Exception:
            pass

    def set_visible(self, visible):
        """Show or hide the native surface without stealing focus (ShowWindowAsync when called cross-thread)."""
        if self.closed or not self.hwnd:
            return
        visible = bool(visible)
        if visible == self.visible:
            return
        self.visible = visible
        cmd = _SW_SHOWNA if visible else _SW_HIDE
        u32 = _user32()
        same_thread = threading.get_ident() == self._owner_thread_id
        try:
            if same_thread:
                u32.ShowWindow(wintypes.HWND(self.hwnd), cmd)
            else:
                # Never call synchronous ShowWindow cross-thread: it sends WM_SHOWWINDOW and can deadlock Tk.
                u32.ShowWindowAsync(wintypes.HWND(self.hwnd), cmd)
            if visible:
                u32.SetWindowPos(
                    wintypes.HWND(self.hwnd),
                    _HWND_BOTTOM,
                    0,
                    0,
                    self._target_size[0],
                    self._target_size[1],
                    _SWP_NOACTIVATE | _SWP_ASYNCWINDOWPOS,
                )
        except Exception:
            pass

    def _drain_retired_snapshots_locked(self):
        while self._retired_snapshot_tex:
            tex, size = self._retired_snapshot_tex.popleft()
            if not tex:
                continue
            if not self.closed and self._dev and size == self._nv12_size and len(self._snapshot_pool) < 2:
                self._snapshot_pool.append((tex, size))
            else:
                _com_release(tex)

    def _release_snapshot_pool_locked(self):
        self._drain_retired_snapshots_locked()
        while self._snapshot_pool:
            tex, _ = self._snapshot_pool.pop()
            _com_release(tex)

    def _detach_live_snapshots_locked(self):
        """Materialize any live per-sequence GPU snapshots to lightweight CPU NV12 before tearing down D3D11."""
        for snap in list(self._live_snapshots):
            try:
                snap._detach_to_cpu_locked(self)
            except Exception:
                pass

    def _release_textures_locked(self):
        self._detach_live_snapshots_locked()
        self._release_snapshot_pool_locked()
        for attr in (
            '_nv12_srv_y', '_nv12_srv_uv', '_nv12_tex',
            '_cpu_srv_y', '_cpu_srv_u', '_cpu_srv_v',
            '_cpu_tex_y', '_cpu_tex_u', '_cpu_tex_v',
        ):
            _com_release(getattr(self, attr))
            setattr(self, attr, None)
        self._nv12_size = None
        self._cpu_fmt = None
        self._cpu_size = None

    def _release_device_locked(self):
        self._release_textures_locked()
        for attr in ('_rtv', '_sc', '_cb', '_samp', '_vs', '_ps', '_mt', '_ctx', '_dev'):
            _com_release(getattr(self, attr))
            setattr(self, attr, None)

    def _mt_enter(self):
        if self._mt:
            _com_call(self._mt, 3, None)(self._mt)

    def _mt_leave(self):
        if self._mt:
            _com_call(self._mt, 4, None)(self._mt)

    def _init_device_locked(self, external_dev=None):
        self._release_device_locked()
        vs_bc, ps_bc = _compile_d3d11_shaders()
        if external_dev:
            _com_addref(external_dev)
            dev = external_dev
            ctx = ctypes.c_void_p()
            _com_call(dev, 40, None, ctypes.POINTER(ctypes.c_void_p))(dev, ctypes.byref(ctx))
            self._dev = dev
            self._ctx = ctx.value
        else:
            d3d11 = _library('d3d11')
            dev = ctypes.c_void_p()
            ctx = ctypes.c_void_p()
            fl = wintypes.UINT()
            best = strongest_adapter()
            listed = _adapters() if best else []
            hr = d3d11.D3D11CreateDevice(
                ctypes.c_void_p(listed[best[0]][0]) if best else None,
                _D3D_DRIVER_TYPE_UNKNOWN if best else _D3D_DRIVER_TYPE_HARDWARE,
                None,
                0,
                None,
                0,
                _D3D11_SDK_VERSION,
                ctypes.byref(dev),
                ctypes.byref(fl),
                ctypes.byref(ctx),
            )
            for item in listed:
                if item:
                    _com_release(item[0])
            if hr != 0:
                raise OSError('D3D11CreateDevice failed: 0x%08x' % (hr & 0xFFFFFFFF))
            self._dev = dev.value
            self._ctx = ctx.value

        try:
            mt = _com_qi(self._dev, _IID_ID3D10Multithread)
            _com_call(mt, 5, wintypes.BOOL, wintypes.BOOL)(mt, True)
            self._mt = mt
        except Exception:
            self._mt = None

        self._mt_enter()
        try:
            dxgi_dev = _com_qi(self._dev, _IID_IDXGIDevice)
            adapter = ctypes.c_void_p()
            hr = _com_call(dxgi_dev, 7, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(dxgi_dev, ctypes.byref(adapter))
            _com_release(dxgi_dev)
            if hr != 0:
                raise OSError('GetAdapter failed: 0x%08x' % (hr & 0xFFFFFFFF))
            factory = ctypes.c_void_p()
            hr = _com_call(adapter.value, 6, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
                adapter.value, ctypes.byref(_IID_IDXGIFactory), ctypes.byref(factory)
            )
            _com_release(adapter.value)
            if hr != 0:
                raise OSError('GetParent(IDXGIFactory) failed: 0x%08x' % (hr & 0xFFFFFFFF))

            w, h = self._target_size
            self.width, self.height = w, h
            scd = _DXGI_SWAP_CHAIN_DESC()
            scd.BufferDesc.Width = w
            scd.BufferDesc.Height = h
            scd.BufferDesc.Format = _DXGI_FORMAT_B8G8R8A8_UNORM
            scd.SampleDesc.Count = 1
            scd.BufferUsage = _DXGI_USAGE_RENDER_TARGET_OUTPUT
            scd.BufferCount = 2
            scd.OutputWindow = wintypes.HWND(self.hwnd)
            scd.Windowed = True
            scd.SwapEffect = _DXGI_SWAP_EFFECT_DISCARD

            sc = ctypes.c_void_p()
            hr = _com_call(
                factory.value,
                10,
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(_DXGI_SWAP_CHAIN_DESC),
                ctypes.POINTER(ctypes.c_void_p),
            )(factory.value, self._dev, ctypes.byref(scd), ctypes.byref(sc))
            # Disable DXGI Alt+Enter interception on this child window.
            try:
                _com_call(factory.value, 8, ctypes.c_long, wintypes.HWND, wintypes.UINT)(
                    factory.value, wintypes.HWND(self.hwnd), 1 | 2
                )
            except Exception:
                pass
            _com_release(factory.value)
            if hr != 0:
                raise OSError('CreateSwapChain failed: 0x%08x' % (hr & 0xFFFFFFFF))
            self._sc = sc.value
            self._create_rtv_locked()

            vs = ctypes.c_void_p()
            hr = _com_call(
                self._dev, 12, ctypes.c_long, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(self._dev, vs_bc, len(vs_bc), None, ctypes.byref(vs))
            if hr != 0:
                raise OSError('CreateVertexShader failed: 0x%08x' % (hr & 0xFFFFFFFF))
            self._vs = vs.value

            ps = ctypes.c_void_p()
            hr = _com_call(
                self._dev, 15, ctypes.c_long, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(self._dev, ps_bc, len(ps_bc), None, ctypes.byref(ps))
            if hr != 0:
                raise OSError('CreatePixelShader failed: 0x%08x' % (hr & 0xFFFFFFFF))
            self._ps = ps.value

            cb_desc = _D3D11_BUFFER_DESC(
                ByteWidth=ctypes.sizeof(_D3D11_PARAMS),
                Usage=_D3D11_USAGE_DEFAULT,
                BindFlags=_D3D11_BIND_CONSTANT_BUFFER,
            )
            cb = ctypes.c_void_p()
            hr = _com_call(
                self._dev, 3, ctypes.c_long, ctypes.POINTER(_D3D11_BUFFER_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(self._dev, ctypes.byref(cb_desc), None, ctypes.byref(cb))
            if hr != 0:
                raise OSError('CreateBuffer failed: 0x%08x' % (hr & 0xFFFFFFFF))
            self._cb = cb.value

            sdesc = _D3D11_SAMPLER_DESC(
                Filter=_D3D11_FILTER_MIN_MAG_MIP_LINEAR,
                AddressU=_D3D11_TEXTURE_ADDRESS_CLAMP,
                AddressV=_D3D11_TEXTURE_ADDRESS_CLAMP,
                AddressW=_D3D11_TEXTURE_ADDRESS_CLAMP,
                MaxAnisotropy=1,
                MaxLOD=3.4e38,
            )
            samp = ctypes.c_void_p()
            hr = _com_call(self._dev, 23, ctypes.c_long, ctypes.POINTER(_D3D11_SAMPLER_DESC), ctypes.POINTER(ctypes.c_void_p))(
                self._dev, ctypes.byref(sdesc), ctypes.byref(samp)
            )
            if hr != 0:
                raise OSError('CreateSamplerState failed: 0x%08x' % (hr & 0xFFFFFFFF))
            self._samp = samp.value
        finally:
            self._mt_leave()

    def _around(self, is_sbs):
        """What surrounds the picture: black in 3D, as today's painting, so that nothing bright stands beside it on a 3D monitor."""
        return (0.0, 0.0, 0.0) if is_sbs else tuple(part / 255.0 for part in self.bg_rgb)

    def _create_rtv_locked(self):
        _com_release(self._rtv)
        self._rtv = None
        bb = ctypes.c_void_p()
        hr = _com_call(self._sc, 9, ctypes.c_long, wintypes.UINT, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
            self._sc, 0, ctypes.byref(_IID_ID3D11Texture2D), ctypes.byref(bb)
        )
        _check_hr(hr, 'SwapChain::GetBuffer')
        rtv = ctypes.c_void_p()
        hr = _com_call(self._dev, 9, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
            self._dev, bb.value, None, ctypes.byref(rtv)
        )
        _com_release(bb.value)
        _check_hr(hr, 'CreateRenderTargetView')
        self._rtv = rtv.value

    def _maybe_resize_locked(self):
        tw, th = self._target_size
        if (tw, th) == (self.width, self.height):
            return
        _com_call(self._ctx, 33, None, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p)(self._ctx, 0, None, None)
        _com_release(self._rtv)
        self._rtv = None
        hr = _com_call(
            self._sc, 13, ctypes.c_long, wintypes.UINT, wintypes.UINT, wintypes.UINT, wintypes.UINT, wintypes.UINT
        )(self._sc, 0, tw, th, _DXGI_FORMAT_B8G8R8A8_UNORM, 0)
        _check_hr(hr, 'SwapChain::ResizeBuffers')
        self.width, self.height = tw, th
        self._create_rtv_locked()

    def _ensure_nv12_locked(self, w, h):
        if self._nv12_size == (w, h) and self._nv12_tex:
            return
        for attr in ('_nv12_srv_y', '_nv12_srv_uv', '_nv12_tex'):
            _com_release(getattr(self, attr))
            setattr(self, attr, None)
        td = _D3D11_TEXTURE2D_DESC(
            Width=w,
            Height=h,
            MipLevels=1,
            ArraySize=1,
            Format=_DXGI_FORMAT_NV12,
            SampleDesc=_DXGI_SAMPLE_DESC(1, 0),
            Usage=_D3D11_USAGE_DEFAULT,
            BindFlags=_D3D11_BIND_SHADER_RESOURCE,
        )
        tex = ctypes.c_void_p()
        hr = _com_call(self._dev, 5, ctypes.c_long, ctypes.POINTER(_D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
            self._dev, ctypes.byref(td), None, ctypes.byref(tex)
        )
        _check_hr(hr, 'CreateTexture2D(NV12)')
        self._nv12_tex = tex.value
        self._nv12_srv_y = self._create_srv_locked(self._nv12_tex, _DXGI_FORMAT_R8_UNORM)
        self._nv12_srv_uv = self._create_srv_locked(self._nv12_tex, _DXGI_FORMAT_R8G8_UNORM)
        self._nv12_size = (w, h)

    def _create_srv_locked(self, tex, fmt):
        sd = _D3D11_SHADER_RESOURCE_VIEW_DESC(
            Format=fmt,
            ViewDimension=_D3D11_SRV_DIMENSION_TEXTURE2D,
            Texture2D=_D3D11_TEX2D_SRV(0, 1),
        )
        srv = ctypes.c_void_p()
        hr = _com_call(
            self._dev, 7, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_D3D11_SHADER_RESOURCE_VIEW_DESC), ctypes.POINTER(ctypes.c_void_p)
        )(self._dev, tex, ctypes.byref(sd), ctypes.byref(srv))
        _check_hr(hr, 'CreateShaderResourceView')
        return srv.value

    def _create_dyn_tex_locked(self, w, h, fmt):
        td = _D3D11_TEXTURE2D_DESC(
            Width=w,
            Height=h,
            MipLevels=1,
            ArraySize=1,
            Format=fmt,
            SampleDesc=_DXGI_SAMPLE_DESC(1, 0),
            Usage=_D3D11_USAGE_DYNAMIC,
            BindFlags=_D3D11_BIND_SHADER_RESOURCE,
            CPUAccessFlags=_D3D11_CPU_ACCESS_WRITE,
        )
        tex = ctypes.c_void_p()
        hr = _com_call(self._dev, 5, ctypes.c_long, ctypes.POINTER(_D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
            self._dev, ctypes.byref(td), None, ctypes.byref(tex)
        )
        _check_hr(hr, 'CreateTexture2D(dynamic)')
        return tex.value

    def _ensure_cpu_textures_locked(self, w, h, fmt):
        if self._cpu_size == (w, h) and self._cpu_fmt == fmt and self._cpu_tex_y:
            return
        for attr in ('_cpu_srv_y', '_cpu_srv_u', '_cpu_srv_v', '_cpu_tex_y', '_cpu_tex_u', '_cpu_tex_v'):
            _com_release(getattr(self, attr))
            setattr(self, attr, None)
        self._cpu_tex_y = self._create_dyn_tex_locked(w, h, _DXGI_FORMAT_R8_UNORM)
        self._cpu_srv_y = self._create_srv_locked(self._cpu_tex_y, _DXGI_FORMAT_R8_UNORM)
        if fmt == 'nv12':
            self._cpu_tex_u = self._create_dyn_tex_locked(w // 2, h // 2, _DXGI_FORMAT_R8G8_UNORM)
            self._cpu_srv_u = self._create_srv_locked(self._cpu_tex_u, _DXGI_FORMAT_R8G8_UNORM)
        else:
            self._cpu_tex_u = self._create_dyn_tex_locked(w // 2, h // 2, _DXGI_FORMAT_R8_UNORM)
            self._cpu_tex_v = self._create_dyn_tex_locked(w // 2, h // 2, _DXGI_FORMAT_R8_UNORM)
            self._cpu_srv_u = self._create_srv_locked(self._cpu_tex_u, _DXGI_FORMAT_R8_UNORM)
            self._cpu_srv_v = self._create_srv_locked(self._cpu_tex_v, _DXGI_FORMAT_R8_UNORM)
        self._cpu_size = (w, h)
        self._cpu_fmt = fmt

    def _upload_plane_locked(self, tex, plane, row_bytes, height):
        mapped = _D3D11_MAPPED_SUBRESOURCE()
        hr = _com_call(
            self._ctx, 14, ctypes.c_long, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, wintypes.UINT, ctypes.POINTER(_D3D11_MAPPED_SUBRESOURCE)
        )(self._ctx, tex, 0, _D3D11_MAP_WRITE_DISCARD, 0, ctypes.byref(mapped))
        _check_hr(hr, 'Map(dynamic)')
        try:
            src_stride = plane.line_size
            dst_pitch = mapped.RowPitch
            if src_stride == dst_pitch and src_stride > 0:
                ctypes.memmove(mapped.pData, plane.buffer_ptr, src_stride * height)
            else:
                import numpy as np

                src = np.frombuffer(plane, np.uint8).reshape(height, abs(src_stride))
                if src_stride < 0:
                    src = src[::-1]
                dst_buf = (ctypes.c_ubyte * (dst_pitch * height)).from_address(mapped.pData)
                dst = np.frombuffer(dst_buf, np.uint8).reshape(height, dst_pitch)
                dst[:, :row_bytes] = src[:, :row_bytes]
        finally:
            _com_call(self._ctx, 15, None, ctypes.c_void_p, wintypes.UINT)(self._ctx, tex, 0)

    def _draw_locked(self, mode, params, srvs):
        _com_call(self._ctx, 48, None, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT)(
            self._ctx, self._cb, 0, None, ctypes.byref(params), 0, 0
        )
        vp = _D3D11_VIEWPORT(0.0, 0.0, float(self.width), float(self.height), 0.0, 1.0)
        _com_call(self._ctx, 44, None, wintypes.UINT, ctypes.POINTER(_D3D11_VIEWPORT))(self._ctx, 1, ctypes.byref(vp))
        rtvs = (ctypes.c_void_p * 1)(self._rtv)
        _com_call(self._ctx, 33, None, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p)(self._ctx, 1, rtvs, None)
        _com_call(self._ctx, 11, None, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT)(self._ctx, self._vs, None, 0)
        _com_call(self._ctx, 9, None, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT)(self._ctx, self._ps, None, 0)
        cbs = (ctypes.c_void_p * 1)(self._cb)
        _com_call(self._ctx, 16, None, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(self._ctx, 0, 1, cbs)
        samps = (ctypes.c_void_p * 1)(self._samp)
        _com_call(self._ctx, 10, None, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(self._ctx, 0, 1, samps)
        arr = (ctypes.c_void_p * 4)(*srvs)
        _com_call(self._ctx, 8, None, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(self._ctx, 0, 4, arr)
        _com_call(self._ctx, 24, None, wintypes.UINT)(self._ctx, _D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST)
        _com_call(self._ctx, 13, None, wintypes.UINT, wintypes.UINT)(self._ctx, 3, 0)
        nulls = (ctypes.c_void_p * 4)(0, 0, 0, 0)
        _com_call(self._ctx, 8, None, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(self._ctx, 0, 4, nulls)

    def _current_srvs_locked(self, mode):
        if mode == 'd3d11_nv12':
            return (self._nv12_srv_y, self._nv12_srv_uv, 0, 0)
        if mode == 'cpu_nv12':
            return (self._cpu_srv_y, self._cpu_srv_u, 0, 0)
        return (self._cpu_srv_y, 0, self._cpu_srv_u, self._cpu_srv_v)

    def present(self, frame, layout, *, pair, view, rotate, roll=0.0):
        """Render frame directly to the native D3D11 swapchain inside Tk Canvas.

        Accepts d3d11 (zero-copy GPU texture array slice), nv12, yuv420p, and yuvj420p VideoFrames.
        """
        fmt = getattr(getattr(frame, 'format', None), 'name', None)
        if fmt not in ('d3d11', 'nv12', 'yuv420p', 'yuvj420p'):
            raise ValueError('Unsupported frame format for D3D11 surface: ' + repr(fmt))

        with self._lock:
            if self.closed or self.failed:
                return None

            if fmt == 'd3d11':
                src_tex = frame.planes[0].buffer_ptr
                src_slice = frame.planes[1].buffer_ptr
                tex_dev = ctypes.c_void_p()
                _com_call(src_tex, 3, None, ctypes.POINTER(ctypes.c_void_p))(src_tex, ctypes.byref(tex_dev))
                try:
                    if self._dev != tex_dev.value:
                        self._init_device_locked(external_dev=tex_dev.value)
                finally:
                    _com_release(tex_dev.value)
                self.zero_copy = True
            else:
                if self._dev is None:
                    self._init_device_locked(external_dev=None)
                self.zero_copy = False

            self._mt_enter()
            left_mt = False
            try:
                self._maybe_resize_locked()

                # Recompute layout against the exact current swapchain dimensions so shader rects stay exact.
                vsize = view_dimensions(frame.width, frame.height, pair=pair, view=view, rotate=rotate)
                active_layout = canvas_layout(vsize, (self.width, self.height), view=view, top=layout.get('top', 0))

                if fmt == 'd3d11':
                    self._ensure_nv12_locked(frame.width, frame.height)
                    _com_call(
                        self._ctx, 46, None,
                        ctypes.c_void_p, wintypes.UINT, wintypes.UINT, wintypes.UINT, wintypes.UINT,
                        ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p,
                    )(self._ctx, self._nv12_tex, 0, 0, 0, 0, src_tex, int(src_slice), None)
                    mode = 'd3d11_nv12'
                    shader_mode = 0.0
                elif fmt == 'nv12':
                    self._ensure_cpu_textures_locked(frame.width, frame.height, 'nv12')
                    self._upload_plane_locked(self._cpu_tex_y, frame.planes[0], frame.width, frame.height)
                    self._upload_plane_locked(self._cpu_tex_u, frame.planes[1], frame.width, frame.height // 2)
                    mode = 'cpu_nv12'
                    shader_mode = 0.0
                else:
                    self._ensure_cpu_textures_locked(frame.width, frame.height, 'yuv420p')
                    self._upload_plane_locked(self._cpu_tex_y, frame.planes[0], frame.width, frame.height)
                    self._upload_plane_locked(self._cpu_tex_u, frame.planes[1], frame.width // 2, frame.height // 2)
                    self._upload_plane_locked(self._cpu_tex_v, frame.planes[2], frame.width // 2, frame.height // 2)
                    mode = 'cpu_yuv420p'
                    shader_mode = 1.0

                is_sbs = view == 'half_sbs'
                if is_sbs:
                    lr = active_layout['eye_rects']['left']
                    rr = active_layout['eye_rects']['right']
                else:
                    lr = active_layout['image_rect']
                    rr = (0, 0, 0, 0)

                colorspace = getattr(frame, 'colorspace', 0)
                color_range = getattr(frame, 'color_range', 0)
                is_bt709 = 1.0 if colorspace == 1 else 0.0
                is_full = 1.0 if (fmt == 'yuvj420p' or color_range == 2) else 0.0
                roll_deg = float(roll or 0.0)
                roll_rad = math.radians(roll_deg)

                params = _D3D11_PARAMS()
                params.left_rect[:] = (float(lr[0]), float(lr[1]), float(lr[2]), float(lr[3]))
                params.right_rect[:] = (float(rr[0]), float(rr[1]), float(rr[2]), float(rr[3]))
                params.flags[:] = (1.0 if is_sbs else 0.0, 1.0 if pair else 0.0, 1.0 if rotate else 0.0, shader_mode)
                params.src_info[:] = (float(frame.width), float(frame.height), is_bt709, is_full)
                params.bg_color[:] = (*self._around(is_sbs), roll_rad)
                params.roll_info[:] = (
                    math.cos(roll_rad),
                    math.sin(roll_rad),
                    2.0 if is_sbs else 1.0,
                    1.0 if abs(roll_deg) > 1e-4 else 0.0,
                )
                params.taps[:] = _taps(frame.width, frame.height, pair, rotate, lr)

                self._draw_locked(mode, params, self._current_srvs_locked(mode))
                hr = _com_call(self._sc, 8, ctypes.c_long, wintypes.UINT, wintypes.UINT)(self._sc, 0, 0)
                _check_hr(hr, 'SwapChain::Present')
                self._last_mode = mode
                self._last_params = params
                self._last_src_meta = (frame.width, frame.height, colorspace, color_range)
                self._last_present_meta = (
                    bool(pair),
                    view,
                    bool(rotate),
                    int(layout.get('top', 0)),
                    roll_deg,
                    vsize,
                )
                return active_layout
            except Exception as exc:
                self.failed = True
                self.error = str(exc)
                self._mt_leave()
                left_mt = True
                self._release_device_locked()
                raise
            finally:
                if not left_mt:
                    self._mt_leave()

    def redraw_last(self, width=None, height=None, *, top=None, roll=None, view=None):
        """Re-present the last cached frame using _last_params with recalculated layout (resize / restore / monitor change).

        Called by the window's thread, which must never wait for the drawing thread: BUSY means a picture is being
        drawn at this moment, and the caller asks again on its next turn."""
        if width is not None and height is not None:
            self.set_bounds(width, height)
        if not self._lock.acquire(timeout=.01):
            return BUSY
        try:
            if (
                self.closed
                or self.failed
                or not self._sc
                or self._last_mode is None
                or self._last_params is None
                or self._last_present_meta is None
            ):
                return None
            self._mt_enter()
            left_mt = False
            try:
                self._maybe_resize_locked()
                pair, last_view, rotate, last_top, last_roll, vsize = self._last_present_meta
                use_view = last_view if view is None else checked_view(view)
                if use_view == 'half_sbs' and not pair:
                    use_view = last_view  # one eye only: the 3D picture comes with the next stream
                use_top = last_top if top is None else max(0, int(top))
                use_roll = last_roll if roll is None else float(roll)
                if use_view != last_view and self._last_src_meta is not None:
                    vsize = view_dimensions(
                        self._last_src_meta[0],
                        self._last_src_meta[1],
                        pair=pair,
                        view=use_view,
                        rotate=rotate,
                    )
                active_layout = canvas_layout(vsize, (self.width, self.height), view=use_view, top=use_top)
                is_sbs = use_view == 'half_sbs'
                if is_sbs:
                    lr = active_layout['eye_rects']['left']
                    rr = active_layout['eye_rects']['right']
                else:
                    lr = active_layout['image_rect']
                    rr = (0, 0, 0, 0)
                roll_rad = math.radians(use_roll)
                params = _D3D11_PARAMS()
                ctypes.memmove(ctypes.byref(params), ctypes.byref(self._last_params), ctypes.sizeof(_D3D11_PARAMS))
                params.left_rect[:] = (float(lr[0]), float(lr[1]), float(lr[2]), float(lr[3]))
                params.right_rect[:] = (float(rr[0]), float(rr[1]), float(rr[2]), float(rr[3]))
                params.flags[0] = 1.0 if is_sbs else 0.0
                params.bg_color[:] = (*self._around(is_sbs), roll_rad)
                params.roll_info[:] = (
                    math.cos(roll_rad),
                    math.sin(roll_rad),
                    2.0 if is_sbs else 1.0,
                    1.0 if abs(use_roll) > 1e-4 else 0.0,
                )
                params.taps[:] = _taps(*self._last_src_meta[:2], pair, rotate, lr)
                self._draw_locked(self._last_mode, params, self._current_srvs_locked(self._last_mode))
                hr = _com_call(self._sc, 8, ctypes.c_long, wintypes.UINT, wintypes.UINT)(self._sc, 0, 0)
                _check_hr(hr, 'SwapChain::Present(redraw)')
                self._last_params = params
                self._last_present_meta = (pair, use_view, rotate, use_top, use_roll, vsize)
                return active_layout
            except Exception as exc:
                self.failed = True
                self.error = str(exc)
                self._mt_leave()
                left_mt = True
                self._release_device_locked()
                raise
            finally:
                if not left_mt:
                    self._mt_leave()
        finally:
            self._lock.release()

    def readback_presented_image(self):
        """Read back the presented RGB image from the GPU swapchain (used by verification tests, never hot path)."""
        from PIL import Image
        import numpy as np

        with self._lock:
            if self.closed or not self._sc or self._last_params is None or self._last_mode is None:
                return None
            self._mt_enter()
            try:
                # Re-draw from cached source texture so backbuffer is valid even under DXGI_SWAP_EFFECT_DISCARD.
                self._draw_locked(self._last_mode, self._last_params, self._current_srvs_locked(self._last_mode))
                bb = ctypes.c_void_p()
                hr = _com_call(self._sc, 9, ctypes.c_long, wintypes.UINT, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
                    self._sc, 0, ctypes.byref(_IID_ID3D11Texture2D), ctypes.byref(bb)
                )
                if hr != 0:
                    raise OSError('GetBuffer failed: 0x%08x' % (hr & 0xFFFFFFFF))
                td = _D3D11_TEXTURE2D_DESC(
                    Width=self.width,
                    Height=self.height,
                    MipLevels=1,
                    ArraySize=1,
                    Format=_DXGI_FORMAT_B8G8R8A8_UNORM,
                    SampleDesc=_DXGI_SAMPLE_DESC(1, 0),
                    Usage=_D3D11_USAGE_STAGING,
                    CPUAccessFlags=_D3D11_CPU_ACCESS_READ,
                )
                stg = ctypes.c_void_p()
                hr = _com_call(
                    self._dev, 5, ctypes.c_long, ctypes.POINTER(_D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
                )(self._dev, ctypes.byref(td), None, ctypes.byref(stg))
                if hr != 0:
                    _com_release(bb.value)
                    raise OSError('CreateTexture2D(staging) failed: 0x%08x' % (hr & 0xFFFFFFFF))
                try:
                    _com_call(self._ctx, 47, None, ctypes.c_void_p, ctypes.c_void_p)(self._ctx, stg.value, bb.value)
                    mapped = _D3D11_MAPPED_SUBRESOURCE()
                    hr = _com_call(
                        self._ctx, 14, ctypes.c_long, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, wintypes.UINT,
                        ctypes.POINTER(_D3D11_MAPPED_SUBRESOURCE),
                    )(self._ctx, stg.value, 0, _D3D11_MAP_READ, 0, ctypes.byref(mapped))
                    if hr != 0:
                        raise OSError('Map(staging) failed: 0x%08x' % (hr & 0xFFFFFFFF))
                    try:
                        buf = (ctypes.c_ubyte * (mapped.RowPitch * self.height)).from_address(mapped.pData)
                        arr = np.frombuffer(buf, np.uint8).reshape(self.height, mapped.RowPitch)[:, : self.width * 4]
                        bgra = arr.reshape(self.height, self.width, 4)
                        rgb = np.ascontiguousarray(bgra[:, :, 2::-1])
                        return Image.fromarray(rgb, mode='RGB')
                    finally:
                        _com_call(self._ctx, 15, None, ctypes.c_void_p, wintypes.UINT)(self._ctx, stg.value, 0)
                finally:
                    _com_release(stg.value)
                    _com_release(bb.value)
            finally:
                self._mt_leave()

    def _readback_nv12_frame_locked(self, tex, w, h, colorspace=0, color_range=0):
        """Read back an NV12 GPU texture into a lightweight CPU NV12 VideoFrame (caller holds _lock)."""
        import numpy as np
        from av.video.frame import VideoFrame

        if not self._dev or not self._ctx or not tex:
            return None
        self._mt_enter()
        try:
            td = _D3D11_TEXTURE2D_DESC(
                Width=w,
                Height=h,
                MipLevels=1,
                ArraySize=1,
                Format=_DXGI_FORMAT_NV12,
                SampleDesc=_DXGI_SAMPLE_DESC(1, 0),
                Usage=_D3D11_USAGE_STAGING,
                CPUAccessFlags=_D3D11_CPU_ACCESS_READ,
            )
            stg = ctypes.c_void_p()
            hr = _com_call(
                self._dev, 5, ctypes.c_long, ctypes.POINTER(_D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(self._dev, ctypes.byref(td), None, ctypes.byref(stg))
            if hr != 0:
                raise OSError('CreateTexture2D(NV12 staging) failed: 0x%08x' % (hr & 0xFFFFFFFF))
            try:
                _com_call(self._ctx, 47, None, ctypes.c_void_p, ctypes.c_void_p)(self._ctx, stg.value, tex)
                mapped = _D3D11_MAPPED_SUBRESOURCE()
                hr = _com_call(
                    self._ctx, 14, ctypes.c_long, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, wintypes.UINT,
                    ctypes.POINTER(_D3D11_MAPPED_SUBRESOURCE),
                )(self._ctx, stg.value, 0, _D3D11_MAP_READ, 0, ctypes.byref(mapped))
                if hr != 0:
                    raise OSError('Map(NV12 staging) failed: 0x%08x' % (hr & 0xFFFFFFFF))
                try:
                    total_rows = h + h // 2
                    buf = (ctypes.c_ubyte * (mapped.RowPitch * total_rows)).from_address(mapped.pData)
                    raw = np.frombuffer(buf, np.uint8).reshape(total_rows, mapped.RowPitch)
                    out = VideoFrame(w, h, 'nv12')
                    dst_y = np.frombuffer(out.planes[0], np.uint8).reshape(h, abs(out.planes[0].line_size))
                    dst_uv = np.frombuffer(out.planes[1], np.uint8).reshape(h // 2, abs(out.planes[1].line_size))
                    dst_y[:, :w] = raw[:h, :w]
                    dst_uv[:, :w] = raw[h:total_rows, :w]
                    out.colorspace = colorspace
                    out.color_range = color_range
                    return out
                finally:
                    _com_call(self._ctx, 15, None, ctypes.c_void_p, wintypes.UINT)(self._ctx, stg.value, 0)
            finally:
                _com_release(stg.value)
        finally:
            self._mt_leave()

    def capture_source_snapshot(self):
        """Capture an immutable per-sequence GPU copy of the current NV12 frame (auto-detaches to CPU on close)."""
        with self._lock:
            if self.closed or not self._dev or not self._ctx or not self._nv12_tex or self._nv12_size is None:
                return None
            self._drain_retired_snapshots_locked()
            w, h = self._nv12_size
            tex = None
            while self._snapshot_pool:
                cand_tex, cand_size = self._snapshot_pool.pop()
                if cand_size == (w, h):
                    tex = cand_tex
                    break
                _com_release(cand_tex)
            self._mt_enter()
            try:
                if tex is None:
                    td = _D3D11_TEXTURE2D_DESC(
                        Width=w,
                        Height=h,
                        MipLevels=1,
                        ArraySize=1,
                        Format=_DXGI_FORMAT_NV12,
                        SampleDesc=_DXGI_SAMPLE_DESC(1, 0),
                        Usage=_D3D11_USAGE_DEFAULT,
                        BindFlags=0,
                    )
                    new_tex = ctypes.c_void_p()
                    hr = _com_call(
                        self._dev, 5, ctypes.c_long, ctypes.POINTER(_D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
                    )(self._dev, ctypes.byref(td), None, ctypes.byref(new_tex))
                    if hr != 0:
                        raise OSError('CreateTexture2D(NV12 snapshot) failed: 0x%08x' % (hr & 0xFFFFFFFF))
                    tex = new_tex.value
                # Pure VRAM GPU-to-GPU copy (<0.05 ms, zero CPU stall on hot path).
                _com_call(self._ctx, 47, None, ctypes.c_void_p, ctypes.c_void_p)(self._ctx, tex, self._nv12_tex)
            finally:
                self._mt_leave()
            cs = self._last_src_meta[2] if self._last_src_meta is not None else 0
            cr = self._last_src_meta[3] if self._last_src_meta is not None else 0
            snap = GpuFrameSnapshot(self, tex, w, h, cs, cr)
            self._live_snapshots.add(snap)
            return snap

    def readback_source_image(self):
        """Read back the cached decoded NV12 GPU texture into a full-resolution PIL.Image (for save_snapshot only)."""
        with self._lock:
            if self.closed or not self._nv12_tex or self._nv12_size is None:
                return None
            w, h = self._nv12_size
            cs = self._last_src_meta[2] if self._last_src_meta is not None else 0
            cr = self._last_src_meta[3] if self._last_src_meta is not None else 0
            frame = self._readback_nv12_frame_locked(self._nv12_tex, w, h, cs, cr)
            return None if frame is None else frame.to_image()

    def close(self):
        # A driver call that never returns must not hold the window: then only the child window goes.
        held = self._lock.acquire(timeout=2)
        try:
            if self.closed:
                return
            self.closed = True
            if held:
                self._release_device_locked()
            hwnd, self.hwnd = self.hwnd, None
        finally:
            if held:
                self._lock.release()
        if hwnd:
            u32 = _user32()
            try:
                if threading.get_ident() == self._owner_thread_id:
                    u32.DestroyWindow(wintypes.HWND(hwnd))
                else:
                    # Win32 DestroyWindow only works on the thread that created the HWND; hide async and post WM_CLOSE.
                    u32.ShowWindowAsync(wintypes.HWND(hwnd), _SW_HIDE)
                    u32.PostMessageW(wintypes.HWND(hwnd), _WM_CLOSE, 0, 0)
            except Exception:
                pass
