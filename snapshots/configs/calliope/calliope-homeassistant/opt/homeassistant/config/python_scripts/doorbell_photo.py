#!/usr/bin/env python3
"""Doorbell photo: full scene on top, 16:9 zoom on the person below (1920x2160).

The automation saves a live 4K still to FRAME first. This script asks Frigate where
the person was at that moment and writes OUT. It always writes a photo if it can:
no person found = full scene only, no fresh 4K still = Frigate latest.jpg.
Prints one line of JSON. Never raises. Created 2026-12-20.

Replay: doorbell_photo.py --frame F --out O --time EPOCH --lag S --replay
"""
import argparse, io, json, os, time, urllib.request
from PIL import Image

FRIGATE = "http://10.1.1.28:5000"
CAMERA = "Front"
ZONE = "property"
DIR = "/config/www/cameras/"
LAG = 0.9          # seconds Frigate detection runs behind the live 4K still
STILL_AGE = 0.2    # the still is taken about this long before the file is written
MAX_WAIT = 3.2     # longest wait for Frigate, seconds after the still (2.2 gave up too early, 2026-12-23)
BODY_MARGIN = 1.25 # crop height = person height x this (lower = tighter)
MIN_CROP = 0.30    # smallest crop height, share of the frame
MIN_PERSON = 0.28  # assumed smallest person height near the door, share of the frame

def get(path, timeout=1.5):
    with urllib.request.urlopen(FRIGATE + path, timeout=timeout) as r:
        return r.read()

def events():
    q = "/api/events?cameras=%s&labels=person&limit=10&include_thumbnails=0" % CAMERA
    return json.loads(get(q))

def position(path, t):
    """Foot point at time t, interpolated from Frigate path data."""
    if t <= path[0][1]:
        return path[0][0]
    for (p, a), (q, b) in zip(path, path[1:]):
        if a <= t <= b:
            k = (t - a) / (b - a) if b > a else 0
            return [p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k]
    return path[-1][0]

def people(t):
    """Boxes (x0, y0, x1, y1) of people at Frigate time t, and whether data reaches t."""
    found, fresh = [], False
    for e in events():
        d = e.get("data") or dict()
        path = d.get("path_data") or []
        if not path or e["start_time"] > t + 1.0 or (e.get("end_time") or t) < t - 1.0:
            continue
        x, y = position(path, t)
        box = d.get("box") or [0, 0, 0.1, MIN_PERSON]
        w, h = max(box[2], 0.08), max(box[3], MIN_PERSON)
        fresh = fresh or path[-1][1] >= t
        found.append((ZONE in (e.get("zones") or []), (x - w / 2, y - h, x + w / 2, y)))
    on_property = [b for z, b in found if z]
    if on_property:
        return on_property, fresh
    return ([max(found, key=lambda f: f[1][3])[1]] if found else []), fresh

def crop_box(boxes, W, H):
    x0 = min(b[0] for b in boxes) * W; x1 = max(b[2] for b in boxes) * W
    y0 = min(b[1] for b in boxes) * H; y1 = min(max(b[3] for b in boxes), 1.0) * H
    h = max((y1 - y0) * BODY_MARGIN, (x1 - x0) * 1.15 * 9 / 16, MIN_CROP * H)
    h = min(h, H); w = h * 16 / 9
    x = min(max((x0 + x1) / 2 - w / 2, 0), W - w)
    y = min(max((y0 + y1) / 2 - h / 2, 0), H - h)
    return tuple(int(v) for v in (x, y, x + w, y + h))

def main():
    a = argparse.ArgumentParser()
    a.add_argument("--frame", default=DIR + "doorbell_4k.jpg")
    a.add_argument("--out", default=DIR + "doorbell_photo.jpg")
    a.add_argument("--time", type=float); a.add_argument("--lag", type=float, default=LAG)
    a.add_argument("--replay", action="store_true")
    o = a.parse_args()
    start = time.time(); info = dict(photo="none", zoom=False)
    if os.path.exists(o.out):
        os.remove(o.out)
    im = None
    try:
        taken = o.time or os.path.getmtime(o.frame) - STILL_AGE
        if o.replay or start - taken < 6:
            im = Image.open(o.frame).convert("RGB"); info["photo"] = "4k"
    except Exception as e:
        info["frame_error"] = type(e).__name__
    if im is None:
        try:
            im = Image.open(io.BytesIO(get("/api/%s/latest.jpg" % CAMERA, 3))).convert("RGB")
            im.save(o.out, quality=90); info["photo"] = "frigate_fallback"
        except Exception as e:
            info["fallback_error"] = type(e).__name__
        print(json.dumps(info)); return
    target = taken + o.lag; boxes = []
    try:
        while True:
            boxes, fresh = people(target)
            late = time.time() > taken + MAX_WAIT
            if fresh or late or o.replay or (boxes and time.time() > target + 0.6):
                break
            time.sleep(0.12)
    except Exception as e:
        info["frigate_error"] = type(e).__name__
    W, H = im.size
    top = im.resize((1920, 1080), Image.LANCZOS)
    if boxes:
        box = crop_box(boxes, W, H)
        out = Image.new("RGB", (1920, 2160)); out.paste(top, (0, 0))
        out.paste(im.crop(box).resize((1920, 1080), Image.LANCZOS), (0, 1080))
        info.update(zoom=True, people=len(boxes), crop=box)
    else:
        out = top
    out.save(o.out, quality=88)
    info["script_s"] = round(time.time() - start, 2)
    info["after_still_s"] = round(time.time() - taken, 2)
    print(json.dumps(info))

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(json.dumps(dict(photo="none", zoom=False, error=type(e).__name__ + ": " + str(e)[:120])))
