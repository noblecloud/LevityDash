"""What the GUI process pays for the sky with skyrender: seqlock read + QImage wrap + one scaled blit.
	python bench_gui_side.py target/release/skyrender [fps]
"""
import sys, time, statistics
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication
from skyclient import SkyRing

app = QApplication([])
binary = sys.argv[1]; fps = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
ring = SkyRing(binary, 960, 540, 3, fps)
ring.set_params([960, 540, 1.3, 50130, -0.436, 0.5585, 1.2217, 1.0, 0.6, 0, 0.2, 0, 0, 0.15, 0.09, 0], fps=fps)
target = QImage(2880, 1800, QImage.Format.Format_ARGB32_Premultiplied)
t_end = time.time() + 12
blit, seen = [], set()
while time.time() < t_end:
	t = time.perf_counter()
	got = ring.latest_image()
	if got:
		img, st, wall, seq = got
		p = QPainter(target); p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		p.drawImage(target.rect(), img); p.end()
		blit.append((time.perf_counter() - t) * 1000); seen.add(seq)
	time.sleep(1 / 60)
w, ms = ring.stats()
print(f'frames published {w}, distinct seen {len(seen)}, last gpu+readback {ms:.1f} ms')
print(f'GUI-side per frame (read+wrap+scaled blit 960x540 -> 2880x1800): median {statistics.median(blit):.2f} ms, max {max(blit):.2f} ms')
del img, got
ring.close()
