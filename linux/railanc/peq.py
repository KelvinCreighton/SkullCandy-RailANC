"""Airoha PEQ coefficient generator (the maths behind the Rail ANC's custom EQ).

The Skullcandy app does not send "gains" to the earbuds. It sends biquad filter
coefficients computed by Airoha's native library (libnative-peq.so). This module
is a Python port of PairFree's Kotlin port of that library
(https://github.com/Omega-Destroyer/PairFree, protocol/airoha/AirohaPeq.kt, GPL-3.0),
which was checked against the real library running in an emulator.

Two variants exist:
  * Library.PEQ        - JBL's build: band width given as bandwidth in Hz, loose comparator.
  * Library.SERIALIZE  - the build Skullcandy ships: band width given as Q, strict comparator.

tests/test_peq.py checks this port against the real library's output vectors.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache

TWO_PI = 6.283185307179586
Q23 = 8388608.0
Q22 = 4194304.0
CLAMP_LOW = -8388608.0
CLAMP_HIGH = 8388607.0
HEADROOM = 1.19
ROOM_DB = 18.0618

RATES = (32000.0, 44100.0, 48000.0, 88200.0, 96000.0)


class Library(Enum):
    PEQ = "peq"
    SERIALIZE = "serialize"


@dataclass(frozen=True)
class Band:
    """hz, gain in dB, width (bandwidth in Hz for PEQ, Q for SERIALIZE)."""

    hz: float
    gain_db: float
    width: float


@dataclass
class _State:
    fs: float
    stages: list
    cum: float
    scale: float
    lin: float
    top: float
    peak: float


@dataclass
class Result:
    code: int  # 0 ok, -1 bad rate / no bands, -10-i unstable band i
    shorts: list | None
    state: _State | None = None


def _to_s16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def _to_i32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v & 0x80000000 else v


def _put(out: list, at: int, v: int) -> None:
    v = _to_i32(v)
    out[at] = _to_s16((v & 0xFFFFFFFF) >> 16)
    out[at + 1] = _to_s16(v)


def _jlong_to_int(x: float) -> int:
    """Kotlin's Double.toLong().toInt(): truncate toward zero (saturating), keep low 32 bits."""
    if math.isnan(x):
        return 0
    if x >= 9.223372036854776e18:
        n = 0x7FFFFFFFFFFFFFFF
    elif x <= -9.223372036854776e18:
        n = -0x8000000000000000
    else:
        n = int(x)
    return _to_i32(n)


def _clamp(v: float) -> float:
    if not (v > CLAMP_LOW):
        return CLAMP_LOW
    if not (v < CLAMP_HIGH):
        return CLAMP_HIGH
    return v


def coefficients(fs: float, bands: list[Band], master_db: float, library: Library = Library.PEQ) -> Result:
    if fs not in RATES or not bands:
        return Result(-1, None)
    n = len(bands)
    coef, resp, recs = [], [], []
    for i, band in enumerate(bands):
        q = band.width if library is Library.SERIALIZE else band.hz / band.width
        w0 = band.hz * TWO_PI / fs
        a = math.sqrt(10.0 ** (band.gain_db / 20.0))
        s = math.sin(w0)
        c = math.cos(w0)
        alpha = s / (q + q)
        d1 = alpha / a
        den = d1 + 1.0
        b0 = (alpha * a + 1.0) / den
        b2 = (1.0 - alpha * a) / den
        a1 = c * -2.0 / den
        a2 = (1.0 - d1) / den
        if _largest_pole(a1, a2) > 1.0:
            return Result(-10 - i, None)
        coef.append((b0, a1, b2, a1, a2))
        recs.append((i, band.gain_db))
        resp.append(_response(coef[-1], fs))

    prod = resp[0]
    for k in range(1, n):
        prod = _multiply(prod, resp[k])
    peak = _peak(prod, fs)
    peak_db = math.log10(peak) * 20.0
    scale = 1.0 if peak < 4.0 else peak * 0.25
    order = _sorted_order(recs, library)
    sresp = [resp[i] for i in order]
    scoef = [coef[i] for i in order]

    out = []
    m = _numerator_max(scoef[0])
    d = scale * m * HEADROOM
    inv = 1.0 / d
    if inv * _peak(sresp[0], fs) > 4.0:
        m = 1.0 if m < 1.0 else m
        d = m * scale * HEADROOM
        inv = 1.0 / d
    out.append(_quantize(scoef[0], d))
    cum = 1.0 * m
    prod = sresp[0]
    for k in range(1, n):
        m = _numerator_max(scoef[k])
        prod = _multiply(prod, sresp[k])
        prev = inv
        inv = prev * (1.0 / m)
        if inv * _peak(prod, fs) > 4.0:
            m = 1.0 if m < 1.0 else m
            inv = prev * (1.0 / m)
        out.append(_quantize(scoef[k], m))
        cum *= m

    # change_rescale_cofe, mode 1
    lin = 10.0 ** (master_db / 20.0)
    if peak <= 8.0:
        room = ROOM_DB - peak_db
        if room < master_db:
            lin = 10.0 ** (room / 20.0)
        top = peak
    else:
        if master_db > 0:
            lin = 1.0
        top = 8.0
    gain = math.floor(_clamp(lin * (cum * scale / peak * top * HEADROOM) * 262144.0 + 0.5)) * 2.0 ** -18

    shorts = [0] * (3 + 10 * n)
    shorts[0] = n
    scales = (2147483648.0, 1073741824.0, 2147483648.0, 1073741824.0, 2147483648.0)
    for i, st in enumerate(out):
        for k in range(5):
            _put(shorts, 1 + 10 * i + 2 * k, _jlong_to_int(st[k] * scales[k]))
    _put(shorts, 1 + 10 * n, _jlong_to_int(gain * 67108864.0))
    return Result(0, shorts, _State(fs, out, cum, scale, lin, top, peak))


def peak_db(bands: list[Band], master_db: float, library: Library = Library.PEQ) -> float:
    """Highest point (dB) of the library's 4096-point response at 44.1 kHz; 0 if the curve is refused."""
    st = coefficients(44100.0, bands, master_db, library).state
    if st is None:
        return 0.0
    y = _response_db(st)
    if library is Library.SERIALIZE:
        best = _f32(y[0])
        for v in y:
            fv = _f32(v)
            if fv >= best:
                best = fv
        return best
    best = y[0]
    for v in y:
        if best < v:
            best = v
    return best


# ---------------------------------------------------------------- internals

import struct as _struct


def _f32(x: float) -> float:
    return _struct.unpack("<f", _struct.pack("<f", x))[0]


def _response_db(st: _State) -> list[float]:
    prod = _response(st.stages[0], st.fs)
    for k in range(1, len(st.stages)):
        prod = _multiply(prod, _response(st.stages[k], st.fs))

    def kk(x):
        return st.cum * x * HEADROOM * st.scale * st.lin * st.top / st.peak

    step = (st.fs * 0.5 + -5000.0) / 2096.0
    re_all, im_all = prod
    out = []
    for i in range(4096):
        if i < 500:
            p = i
        elif i < 1000:
            p = 2 * i - 500
        elif i < 1500:
            p = 3 * i - 1500
        elif i < 2000:
            p = 4 * i - 3000
        else:
            p = int((i - 2000) * step + 5000.0)
        re = kk(re_all[p])
        im = kk(im_all[p])
        out.append(math.log10(abs(math.sqrt(re * re + im * im))) * 20.0)
    return out


def _largest_pole(a1: float, a2: float) -> float:
    disc = a1 * a1 + a2 * -4.0
    if disc < 0:
        im = math.sqrt(-disc)
        re = a1 * -0.5
        return max(abs(math.sqrt(re * re + im * -0.5 * (im * -0.5))), abs(math.sqrt(re * re + im * 0.5 * (im * 0.5))))
    sd = abs(math.sqrt(disc))
    r1 = (-1.0 * a1 + -sd) * 0.5
    r2 = (-1.0 * a1 + sd) * 0.5
    return max(abs(math.sqrt(r1 * r1 + 0.0)), abs(math.sqrt(r2 * r2 + 0.0)))


def _numerator_max(c) -> float:
    m = abs(c[0]) if abs(c[0]) > abs(c[1] * 0.5) else abs(c[1] * 0.5)
    return m if m > abs(c[2]) else abs(c[2])


def _quantize(c, d: float):
    return (
        math.floor(_clamp(c[0] / d * Q23 + 0.5)) / Q23,
        math.floor(_clamp(c[1] / d * Q22 + 0.5)) / Q22,
        math.floor(_clamp(c[2] / d * Q23 + 0.5)) / Q23,
        math.floor(_clamp(c[3] * Q22 + 0.5)) / Q22,
        math.floor(_clamp(c[4] * Q23 + 0.5)) / Q23,
    )


def _sorted_order(recs, library: Library) -> list[int]:
    a = list(recs)
    if library is Library.SERIALIZE:
        _bionic_sort(a, lambda x, y: -1 if x[1] > y[1] else (1 if x[1] < y[1] else 0))
    else:
        _bionic_sort(a, lambda x, y: int(y[1] - x[1]))  # Kotlin Double.toInt truncates
    n = len(a)
    groups = [0] * 16
    g = 0
    for j in range(n):
        groups[g] += 1
        if j + 1 >= n or a[j][1] != a[j + 1][1]:
            g += 1
        if g >= len(groups):
            break
    pos = 0
    for c in groups:
        if c >= 2:
            part = a[pos:pos + c]
            _bionic_sort(part, lambda x, y: x[0] - y[0])
            a[pos:pos + c] = part
            pos += c
        elif c == 1:
            pos += 1
    return [r[0] for r in a]


def _response(c, fs: float):
    t1, t2 = _tables(fs)
    r1s, i1s = t1
    r2s, i2s = t2
    b0, b1, b2, a1, a2 = c
    n = len(r1s)
    re = [0.0] * n
    im = [0.0] * n
    for f in range(n):
        r1 = r1s[f]
        i1 = i1s[f]
        r2 = r2s[f]
        i2 = i2s[f]
        nr = b2 * r2 + (b1 * r1 + b0)
        ni = b1 * i1 + b2 * i2
        dr = a2 * r2 + (a1 * r1 + 1.0)
        di = a1 * i1 + a2 * i2
        den = dr * dr + di * di
        re[f] = (nr * dr + ni * di) / den
        im[f] = (dr * ni - nr * di) / den
    return re, im


def _multiply(p, b):
    pr_, pi_ = p
    br_, bi_ = b
    n = len(pr_)
    re = [0.0] * n
    im = [0.0] * n
    for f in range(n):
        pr = pr_[f]
        pi = pi_[f]
        br = br_[f]
        bi = bi_[f]
        re[f] = br * pr + -(bi * pi)
        im[f] = bi * pr + br * pi
    return re, im


def _peak(r, fs: float) -> float:
    best = 0.0
    half = fs * 0.5
    re_, im_ = r
    f = 0
    while half > f:
        re = re_[f]
        im = im_[f]
        m = abs(math.sqrt(re * re + im * im))
        if m > best:
            best = m
        f += 1
    return best


@lru_cache(maxsize=8)
def _tables(fs: float):
    """calc_z: z^-1 and z^-2 at each whole hertz below fs/2, as exp(k log z)."""
    n = int(fs) // 2
    t1 = ([0.0] * n, [0.0] * n)
    t2 = ([0.0] * n, [0.0] * n)
    for f in range(n):
        w = f * TWO_PI / fs
        zr = 1.0 if w == 0.0 else math.cos(w)
        zi = 0.0 if w == 0.0 else math.sin(w)
        lg = math.log(math.hypot(zr, zi))
        th = math.atan2(zi, zr)
        for k, t in ((-1.0, t1), (-2.0, t2)):
            re = k * lg - 0.0 * th
            im = 0.0 * lg + k * th
            e = math.exp(re)
            t[0][f] = e if im == 0.0 else e * math.cos(im)
            t[1][f] = im if im == 0.0 else e * math.sin(im)
    return t1, t2


# Android's bionic qsort for short arrays. Order matters for the PEQ variant, whose comparator is not strict.

def _bionic_sort(a: list, cmp) -> None:
    n = len(a)
    if n < 2:
        return
    assert n < 64
    depth = 2 * ((n | 1).bit_length() - 1)
    _quicksort(a, 0, n, None, depth, cmp)


def _swap(a, i, j):
    a[i], a[j] = a[j], a[i]


_NONE = object()


def _quicksort(a, start, length, first_ancestor, depth, cmp):
    lo, n = start, length
    ancestor = first_ancestor if first_ancestor is not None else _NONE
    limit = depth
    while n > 1:
        if limit == 0:
            _heapsort(a, lo, n, cmp)
            return
        if n < 8:
            piv = 0
        else:
            e = n // 8
            x = cmp(a[lo], a[lo + 4 * e]) < 0
            y = cmp(a[lo], a[lo + 7 * e]) < 0
            if x != y:
                piv = 0
            elif (cmp(a[lo + 4 * e], a[lo + 7 * e]) < 0) != x:
                piv = 7 * e
            else:
                piv = 4 * e
        limit -= 1
        if ancestor is not _NONE and cmp(ancestor, a[lo + piv]) >= 0:
            _swap(a, lo, lo + piv)
            count = 0
            for j in range(1, n):
                le = cmp(a[lo], a[lo + j]) >= 0
                _swap(a, lo + 1 + count, lo + j)
                if le:
                    count += 1
            _swap(a, lo, lo + count)
            lo += count + 1
            n -= count + 1
            ancestor = _NONE
            continue
        _swap(a, lo, lo + piv)
        count = 0
        for j in range(1, n):
            lt = cmp(a[lo + j], a[lo]) < 0
            _swap(a, lo + 1 + count, lo + j)
            if lt:
                count += 1
        _swap(a, lo, lo + count)
        if n == 2:
            return
        _quicksort(a, lo, count, None if ancestor is _NONE else ancestor, limit, cmp)
        ancestor = a[lo + count]
        lo += count + 1
        n -= count + 1


def _heapsort(a, lo, length, cmp):
    n = length
    node = n // 2
    while True:
        if node > 0:
            node -= 1
        else:
            n -= 1
            _swap(a, lo, lo + n)
        cur = node
        while True:
            child = 2 * cur + 1
            if child >= n:
                break
            if child + 1 < n and cmp(a[lo + child], a[lo + child + 1]) < 0:
                child += 1
            if cmp(a[lo + cur], a[lo + child]) >= 0:
                break
            _swap(a, lo + cur, lo + child)
            cur = child
        if n <= 1:
            return
