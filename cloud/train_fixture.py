"""Tiny synthetic CPU pilot. No test sample or test label is consumed here."""
import argparse
import json
import math
import os
from pathlib import Path
import random


def rows(seed, count):
    r = random.Random(seed)
    for _ in range(count):
        x, y = r.uniform(-1, 1), r.uniform(-1, 1)
        yield [1, x, y, x*y], int(x*y + r.uniform(-0.08, 0.08) > 0)


def prob(weights, inputs):
    return 1 / (1 + math.exp(-sum(w*x for w, x in zip(weights, inputs))))


def loss(weights, data):
    return sum(-math.log(prob(weights, x) if y else 1-prob(weights, x)) for x,y in data)/len(data)


def run(file):
    req = json.loads(file.read_text(encoding="utf-8"))
    assert req["method"] == "full" and req["phase"] == "pilot" and req["gpu"] == "cpu"
    assert not os.getenv("CUDA_VISIBLE_DEVICES")
    settings = json.loads(Path("settings.json").read_text(encoding="utf-8"))
    train = list(rows(171, 512))
    val = list(rows(172, 192))
    rng = random.Random(req["seed"])
    weights = [rng.uniform(-0.01, 0.01) for _ in range(4)]
    best = math.inf
    for epoch in range(1, settings["epochs"]+1):
        for x,y in train:
            error = prob(weights, x)-y
            weights = [w - settings["lr"]*error*v for w,v in zip(weights, x)]
        score = loss(weights, val)
        if score < best:
            best, selected, checkpoint = score, epoch, weights[:]
    record = dict(id=req["id"], seed=req["seed"], split=req["split"], selectedOn="VAL",
                  evidence="Minimum validation log loss", valLoss=best, epoch=selected)
    (file.parent/"checkpoint.bin").write_text(json.dumps(checkpoint), encoding="utf-8")
    (file.parent/"selection.json").write_text(json.dumps(record), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", type=Path, required=True)
    run(parser.parse_args().request)
