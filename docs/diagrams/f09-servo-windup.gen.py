# SPDX-License-Identifier: Apache-2.0
"""Finding 9: the servo's tuning past the clock's frequency limit, before and after patch 0035."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402

d = Diagram("f09-servo-windup", 900, 300)
d.box("servo", "Kalman servo:<br>a correction for a 5 ms<br>time error, millions of ppb", 20, 20, 210, 90, "board")
d.box("core", "core: the tuning,<br>the sum of the corrections", 400, 20, 200, 90, "board")
d.box("phc", "PHC: clamps at<br>+-488281 ppb", 690, 20, 180, 90, "net")
d.box("bad", "before: the tuning winds up to 15.9 M ppb,<br>the servo predicts with what it asked;<br>the time overshoots 3.7 ms",
      20, 180, 400, 90, "bad")
d.box("good", "0035: the tuning stays within the limit,<br>the servo is told what the clock took;<br>overshoot 4 ns in the host replay",
      470, 180, 400, 90, "good")
d.arrow("servo", "core", "correction", extra="exitX=1;exitY=0.3;entryX=0;entryY=0.3;")
d.arrow("core", "phc", "tuning")
d.arrow("core", "servo", "0035: what the clock took", dashed=True, color="#82b366",
        extra="exitX=0;exitY=0.8;entryX=1;entryY=0.8;")
d.arrow("core", "good", "0035", dashed=True, color="#82b366")
d.arrow("core", "bad", "before", dashed=True, color="#b85450")
d.write(__file__)
