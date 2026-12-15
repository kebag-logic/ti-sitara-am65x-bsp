# SPDX-License-Identifier: Apache-2.0
"""Finding 9: the servo's tuning past the clock's frequency limit, before and after patch 0035."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402

d = Diagram("f09-servo-windup", 900, 300)
d.box("servo", "Kalman servo:<br>a correction for a 5 ms<br>time error, millions of ppb", 20, 20, 220, 90, "board")
d.box("core", "core: the tuning,<br>the sum of the corrections", 330, 20, 220, 90, "board")
d.box("phc", "PHC: clamps at<br>+-488281 ppb", 650, 20, 220, 90, "net")
d.box("bad", "before: the tuning winds up to 15.9 M ppb,<br>the servo predicts with what it asked;<br>the time overshoots 3.7 ms",
      20, 180, 400, 90, "bad")
d.box("good", "0035: the tuning stays within the limit,<br>the servo is told what the clock took;<br>no overshoot",
      470, 180, 400, 90, "good")
d.arrow("servo", "core", "correction")
d.arrow("core", "phc", "tuning")
d.arrow("core", "good", "the tuning taken", dashed=True, color="#82b366")
d.arrow("core", "bad", "every correction added", dashed=True, color="#b85450")
d.write(__file__)
