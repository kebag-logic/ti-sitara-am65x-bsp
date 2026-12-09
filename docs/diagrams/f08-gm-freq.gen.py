# SPDX-License-Identifier: Apache-2.0
"""Finding 8: the frequency-change field when the board takes over as grandmaster."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402

d = Diagram("f08-gm-freq", 900, 200)
d.box("gm1", "grandmaster 1<br>stops", 20, 50, 150, 70, "net")
d.box("est", "board: rate of GM 1<br>against its own clock,<br>at the last Sync", 250, 40, 240, 90, "board")
d.box("fu", "board as grandmaster:<br>Follow_Up information TLV,<br>scaledLastGmFreqChange", 590, 40, 290, 90, "good")
d.arrow("gm1", "est", "Syncs")
d.arrow("est", "fu", "x 2^41")
d.write(__file__)
