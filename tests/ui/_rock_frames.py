#!/usr/bin/env python
"""Render Rock.qml at 62 °F, and through its range on the day sky, for tests/ui/test_stone_render.py (own process, window server, never takes focus).

Writes <out>/rock-62-night.png, <out>/rock-62-day.png, <out>/rock-62-grid.png and metrics.json.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

QL = Path(__file__).resolve().parents[2] / 'src' / 'LevityDash' / 'devtools' / 'lava_quick'


def _no_activate():
    """Stay out of the Dock/frontmost list: capture windows must never take the keyboard from whoever is typing."""
    try:
        import ctypes, ctypes.util
        objc = ctypes.CDLL(ctypes.util.find_library('objc'))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        msg0 = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
        nsapp = msg0(objc.objc_getClass(b'NSApplication'), objc.sel_registerName(b'sharedApplication'))
        msg1 = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long)(('objc_msgSend', objc))
        msg1(nsapp, objc.sel_registerName(b'setActivationPolicy:'), 1)
    except Exception:
        pass


def _save_rgb(a, path):
    from PySide6.QtGui import QImage
    a = np.ascontiguousarray((np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8))
    QImage(a.data, a.shape[1], a.shape[0], a.shape[1] * 3, QImage.Format.Format_RGB888).copy().save(str(path), 'PNG')


def background(kind, w, h):
    if kind == 'grid':
        a = np.zeros((h, w, 3), np.float32)
        step = max(12, round(w / 26))
        a[(np.arange(h) % step) < 1] = 1
        a[:, (np.arange(w) % step) < 1] = 1
        return a
    a, b = {'night': ('1b1c2b', '28324a'), 'day': ('4f9be6', 'cfe6f8')}[kind]
    a = np.array([int(a[i:i + 2], 16) for i in (0, 2, 4)], float) / 255
    b = np.array([int(b[i:i + 2], 16) for i in (0, 2, 4)], float) / 255
    y = (np.arange(h, dtype=float) / max(h - 1, 1))[:, None, None]
    return np.broadcast_to(a + (b - a) * y, (h, w, 3))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(QL))
    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtGui import QGuiApplication, QImage
    from PySide6.QtQuick import QQuickView
    from scipy import ndimage as nd
    import rock

    app = QGuiApplication(sys.argv[:1])
    _no_activate()
    baked = out / 'rock-62'
    baked.mkdir(exist_ok=True)
    for name, picture in rock.rockpictures('62°', (62 - 32) / 1.8).items():
        picture.save(str(baked / f'{name}.png'))
    qml = out / 'rock_frame.qml'
    qml.write_text('''import QtQuick
import "file:%s"
Item {
\tid: root
\tproperty string rockBaked: ""
\tproperty string bg: ""
\tItem { id: scene; anchors.fill: parent
\t\tImage { anchors.fill: parent; source: root.bg; fillMode: Image.Stretch } }
\tproperty var props: ({})
\tRock { id: r; objectName: "r"; x: 0; y: 0; width: root.width; height: root.height; groundItem: scene; baked: root.rockBaked; props: root.props }
}
''' % str(QL))
    view = QQuickView()
    view.setFlags(Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.FramelessWindowHint)
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.setSource(QUrl.fromLocalFile(str(qml)))
    if view.status() != QQuickView.Status.Ready:
        raise SystemExit('\n'.join(e.toString() for e in view.errors()))
    root = view.rootObject()
    px = 300
    h = round(px * 1.7 / 2.5)
    # the coverage mask from the bake, resized to the rendered frame
    rimg = QImage(str(baked / 'rock.png')).convertToFormat(QImage.Format.Format_RGB888)
    raw = np.frombuffer(rimg.constBits(), np.uint8).reshape(rimg.height(), rimg.bytesPerLine())[:, :rimg.width() * 3]
    cov = raw[rimg.height() // 2:, 2::3].reshape(rimg.height() // 2, rimg.width()).astype(float) / 255
    mask = nd.zoom(cov, (h / cov.shape[0], px / cov.shape[1]), order=1) > 0.6
    metrics = {'surfaces': {}}
    for kind in ('night', 'day', 'grid'):
        bg = out / f'bg-{kind}-{px}.png'
        _save_rgb(background(kind, px, h), bg)
        view.resize(px, h)
        view.show()
        root.setProperty('rockBaked', QUrl.fromLocalFile(str(baked)).toString())
        root.setProperty('bg', QUrl.fromLocalFile(str(bg)).toString())
        end = time.perf_counter() + 0.7
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.01)
        for _ in range(5):
            app.processEvents()
            time.sleep(0.01)
        img = view.grabWindow()
        img.setDevicePixelRatio(1.0)
        if img.width() != px or img.height() != h:
            img = img.scaled(px, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        img.save(str(out / f'rock-62-{kind}.png'), 'PNG')
        img = img.convertToFormat(QImage.Format.Format_RGB888)
        a = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[:, :img.width() * 3].reshape(img.height(), img.width(), 3).astype(float) / 255
        lum = a.mean(2)[mask]
        p5, p95 = (float(v) for v in np.percentile(lum, [5, 95]))
        metrics['surfaces'][kind] = {'p5': p5, 'p50': float(np.percentile(lum, 50)), 'p95': p95, 'span': p95 - p5,
                                     'finite': bool(np.isfinite(a).all()), 'black_share': float((a.max(2) <= 2 / 255).mean())}
    # the rest of the range: the same block with melt, water and ice in its cracks
    from bakery import job, make
    metrics['range'] = {}
    for t in (84, 44, 24, 14):
        folder = make(job(t, 'f', 'rock'), out)
        root.setProperty('rockBaked', QUrl.fromLocalFile(str(folder)).toString())
        root.setProperty('props', json.loads((folder / 'about.json').read_text())['props'])
        root.setProperty('bg', QUrl.fromLocalFile(str(out / f'bg-day-{px}.png')).toString())
        end = time.perf_counter() + 0.9
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.01)
        img = view.grabWindow().convertToFormat(QImage.Format.Format_RGB888)
        img.save(str(out / f'rock-{t}.png'), 'PNG')
        a = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[:, :img.width() * 3].reshape(img.height(), img.width(), 3).astype(float) / 255
        still = background('day', img.width(), img.height())
        there = np.abs(a - still).max(2) > 0.06
        metrics['range'][t] = {'ink_share': float(there.mean()), 'black_share': float((a.max(2) <= 2 / 255).mean()),
                               'dark_share': float((a.mean(2)[there] < 0.35).mean()), 'glow': float(((a[..., 0] > 0.85) & (a[..., 2] < 0.45)).mean())}
    (out / 'metrics.json').write_text(json.dumps(metrics, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
