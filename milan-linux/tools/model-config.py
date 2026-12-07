#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Resolve the board shape against its authoritative entity.conf identity."""
from pathlib import Path
import sys
import yaml


def model_id(conf):
    fields = dict(line.split("=", 1) for line in Path(conf).read_text().splitlines()
                  if line and not line.startswith("#"))
    value = int(fields["entity_model_id"], 0)
    if not 0 < value < (1 << 64) - 1:
        raise ValueError("entity_model_id must be a nonzero EUI-64")
    return value


if __name__ == "__main__":
    shape, conf, output = map(Path, sys.argv[1:])
    doc = yaml.safe_load(shape.read_text())
    model = model_id(conf)
    doc["entity"]["model_id_pin"] = f"0x{model:016X}"
    doc["entity"]["vendor_oui"] = f"{model >> 40:06X}"
    output.write_text(yaml.safe_dump(doc, sort_keys=False))
