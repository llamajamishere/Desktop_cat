"""Slices the 10x8 cat sprite sheet (flat grey background) into transparent per-frame PNGs.

Dev tool only - the frames are already shipped in cat_assets/.
Usage:  python extract_sprites.py sprite_sheet.webp
Rows (top to bottom): idle, walk, run, sit, sleep, jump, play, stretch. All side-on frames face right.
"""
import glob
import json
import os
import sys

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

NAMES = ["idle", "walk", "run", "sit", "sleep", "jump", "play", "stretch"]
SCALE = 1.15          # matches the on-screen size of the previous sprite set
MIN_AREA = 400
MIRROR = {"play_8.png"}   # the one frame on the sheet that faces left
# frame order the app expects, per animation (indices into each sheet row). Rows not listed keep sheet order.
#  sit:  0 side sit looking at you, 1 compact front sit (purr), 2/4/5 front sits, 3 looking away,
#        6-8 the sit-down transition
#  jump: 0 crouch, 1 take-off, 2 falling, 3 landed, then the remaining in-between poses
ORDER = {"sit": [8, 3, 5, 7, 6, 4, 0, 1, 2], "jump": [0, 1, 3, 5, 2, 4, 6, 7]}

src = sys.argv[1] if len(sys.argv) > 1 else "sprite_sheet.webp"
out = sys.argv[2] if len(sys.argv) > 2 else "cat_assets"
rgb = np.asarray(Image.open(src).convert("RGB"))
a = rgb.astype(float)
H, W, _ = a.shape

# background: flat grey, estimated from the border
border = np.concatenate([a[:4].reshape(-1, 3), a[-4:].reshape(-1, 3), a[:, :4].reshape(-1, 3), a[:, -4:].reshape(-1, 3)])
bg = np.median(border, axis=0)
diff = np.abs(a - bg).max(axis=2)
lum = a.mean(axis=2)
chroma = a.max(axis=2) - a.min(axis=2)
shadow = (lum > 105) & (lum < bg.mean() - 2) & (chroma < 14)     # soft grey floor shadows under the feet
fg = (diff > 14) & ~shadow
fg = ndi.binary_opening(fg, iterations=1)

lab, k = ndi.label(ndi.binary_dilation(fg, iterations=2))
areas = ndi.sum(fg, lab, index=np.arange(1, k + 1))
objs = ndi.find_objects(lab)
big = [i + 1 for i in range(k) if areas[i] >= MIN_AREA]
cy = {i: ndi.center_of_mass(fg & (lab == i))[0] for i in big}

# rows: split the sorted vertical centres of the cats at the 7 biggest gaps (tails overlap between rows)
order = sorted(big, key=lambda i: cy[i])
gaps = np.diff([cy[i] for i in order])
cuts = sorted(np.argsort(gaps)[-7:] + 1)
row_groups = np.split(np.array(order), cuts)
assert len(row_groups) == 8, f"expected 8 sprite rows, found {len(row_groups)}"

os.makedirs(out, exist_ok=True)
for f in glob.glob(os.path.join(out, "*.png")):
    os.remove(f)

meta, anchors = {}, {}
for name, ids in zip(NAMES, row_groups):
    # merge components whose column spans overlap (whiskers / detached tail tips)
    spans = []
    for i in ids:
        sl = objs[i - 1]
        spans.append([sl[1].start, sl[1].stop - 1, [i]])
    spans.sort()
    merged = []
    for s in spans:
        if merged and s[0] <= merged[-1][1] - 4:
            merged[-1][1] = max(merged[-1][1], s[1]); merged[-1][2] += s[2]
        else:
            merged.append(s)
    meta[name] = []
    for n, (_, _, group) in enumerate(merged):
        mask = np.isin(lab, group) & fg
        ys, xs = np.where(mask)
        Y0, Y1, X0, X1 = max(0, ys.min() - 3), ys.max() + 4, max(0, xs.min() - 3), xs.max() + 4
        m = ndi.binary_fill_holes(ndi.binary_closing(mask[Y0:Y1, X0:X1], iterations=2))
        m = ndi.binary_opening(m, iterations=1)
        crop = a[Y0:Y1, X0:X1]
        # edge pixels are blended with the grey backdrop: give the outer ring the colour of the
        # nearest pixel two steps inside, so there is no light halo on dark wallpapers
        inner = ndi.binary_erosion(m, iterations=2)
        if inner.any():
            _, (iy, ix) = ndi.distance_transform_edt(~inner, return_indices=True)
            col = np.where((m & ~inner)[..., None], crop[iy, ix], crop)
        else:
            col = crop
        m = ndi.binary_erosion(m, iterations=1)
        alpha = ndi.gaussian_filter(m.astype(float), 0.7)
        rgba = np.dstack([col, alpha * 255]).astype(np.uint8)
        img = Image.fromarray(rgba, "RGBA")
        img = img.resize((max(1, round(img.width * SCALE)), max(1, round(img.height * SCALE))), Image.LANCZOS)
        fn = f"{name}_{n}.png"
        if fn in MIRROR:
            img = img.transpose(Image.FLIP_LEFT_RIGHT)
        img.save(os.path.join(out, fn))
        meta[name].append(fn)
        # foot anchor: body centre of mass horizontally (steady between frames), lowest opaque row vertically
        al = np.asarray(img)[..., 3] > 128
        yy = np.where(al.any(axis=1))[0].max()
        anchors[fn] = [int(round(np.where(al)[1].mean())), int(yy)]
    if name in ORDER:
        meta[name] = [meta[name][i] for i in ORDER[name]]
    print(f"{name:8s}: {len(meta[name])} frames")

json.dump(meta, open(os.path.join(out, "frames.json"), "w"), indent=1)
json.dump(anchors, open(os.path.join(out, "anchors.json"), "w"), indent=1)
