"""Boots the seed board on a Fixture scenario, then lets a better ranked source for the same keys arrive late.
Prints, for the rain graph and the realtime panels, the source each is on before and after. Run by test_ranked_source_switch."""
import os
import sys
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / 'src' / 'LevityDash' / 'devtools'))
from _seed import seedEnvironment

seedEnvironment()
sys.path.insert(0, str(root / 'src'))
from LevityDash.devtools._boot import boot, pump, shutdown
from datetime import datetime  # after the package: LevityDash swaps the module's datetime for its own

seed = sys.argv[1]
app, dash = boot(
	seed=seed, levity=str(Path(seed) / 'saves' / 'dashboards' / 'default.levity'), size=(2880, 1800), settle=6.0, plugins=False,
	freeze=datetime.fromisoformat('2026-12-24T13:00').astimezone(),
)
from LevityDash import LevityDashboard as LD
from LevityDash.lib.plugins.builtin import Fixture as F
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import Figure
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime


def report(tag):
	graphs = sorted({p.currentSource.name for f in dash.scene.items() if isinstance(f, Figure) for p in f.plots if str(p.key).endswith('precipitation.precipitation') and p.currentSource is not None})
	panels = sorted({getattr(r, '_Realtime__connectedContainer').source.name for r in dash.scene.items() if isinstance(r, Realtime) and getattr(r, '_Realtime__connectedContainer', None) is not None})
	print(f'PROBE {tag} graphs={graphs} panels={panels}', flush=True)


report('before')


class Late(F.Fixture, realtime=True, hourly=True, logged=False):
	sourcePriority = 50


Late.name = 'Late'
late = Late()
late.manager = LD.plugins
LD.plugins.dispatcher.connect_plugin(late)
late.publish()
late.thread.start()
pump(app, 10)
report('after')
shutdown(dash)
