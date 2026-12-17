"""CPU vs GPU progressive blur on a made-up picture (run under `QT_QPA_PLATFORM=xcb xvfb-run -a`): prints mean and p99 difference and the time of each."""
import os, sys, time
os.environ.setdefault('LEVITYDASH_CONFIG_DEBUG', '1')


def main():
	import numpy as np
	from LevityDash.lib.ui import progressiveblur as pb
	from PySide6.QtGui import QImage, QPainter, QColor, QPen
	from LevityDash.lib.ui.frontends.PySide import blurgpu
	w, h = (int(a) for a in (sys.argv[1:3] or (1800, 400)))
	img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
	img.fill(QColor(10, 20, 40))
	p = QPainter(img)
	p.setPen(QPen(QColor(255, 255, 255), 2))
	for x in range(0, w, 40):
		p.drawLine(x, 0, x, h)
	for y in range(0, h, 40):
		p.drawLine(0, y, w, y)
	p.setPen(QPen(QColor(255, 80, 40), 6))
	p.drawLine(0, h * 0.7, w, h * 0.3)
	p.end()
	s = pb.ProgressiveBlur(start=0.4, end=0.7, radius=0.025, saturate=1.5, aberration=0.0035)
	t = time.perf_counter(); cpu = pb.blend(img, s); tc = (time.perf_counter() - t) * 1000
	blurgpu.enable()
	g = blurgpu.render(img, s)
	if g is None:
		print('GPU unavailable'); return 1
	t = time.perf_counter(); g = blurgpu.render(img, s); tg = (time.perf_counter() - t) * 1000

	def arr(q):
		q = q.convertToFormat(QImage.Format_ARGB32_Premultiplied)
		return np.frombuffer(q.constBits(), np.uint8, count=q.sizeInBytes()).reshape(q.height(), q.bytesPerLine())[:, :q.width() * 4].reshape(q.height(), q.width(), 4).astype(float)
	d = np.abs(arr(cpu) - arr(g))[..., :3]
	print(f'{w}x{h}  cpu {tc:.0f} ms  gpu {tg:.0f} ms  mean diff {d.mean():.2f}/255  p99 {np.percentile(d, 99):.1f}')
	if len(sys.argv) > 3:
		cpu.save(sys.argv[3] + '-cpu.png'); g.save(sys.argv[3] + '-gpu.png')


if __name__ == '__main__':
	sys.exit(main())
