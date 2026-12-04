"""Locate and classify notation marks on one staff. All coordinates refer to the input crop."""
from functools import lru_cache
import math
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .layout import _find, _groups, _line_candidates, _map_box


FORMAT = "scorelab-marks-1"
DEFAULT_MODEL = Path(__file__).resolve().parents[1] / "models" / "staff-marks.npz"
DENOMINATORS = {1, 2, 4, 8, 16}


def ink_image(image):
    """Remove paper tone using a staff-local contrast threshold."""
    gray = np.asarray(image.convert("L"), dtype=np.uint8)
    paper = np.percentile(gray, 80)
    dark = np.percentile(gray, 2)
    return gray < paper - max(28, (paper - dark) * .40)


def glyph_features(mask):
    """Retain the silhouette, gradients and aspect ratio independent of absolute size."""
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return None
    h, w = int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1)
    mask = mask[ys.min():ys.max()+1, xs.min():xs.max()+1]
    glyph = Image.fromarray(mask.astype(np.uint8) * 255).resize((32, 20), Image.Resampling.BILINEAR)
    a = np.asarray(glyph, np.float32) / 255
    # Signed horizontal and vertical derivatives distinguish similar chord suffixes.
    dx = np.diff(a, axis=1, prepend=a[:, :1])
    dy = np.diff(a, axis=0, prepend=a[:1, :])
    v = np.concatenate(((a-.23).ravel(), .65*dx.ravel(), .65*dy.ravel(),
                        1.8*np.exp(-((np.linspace(-2, 3, 12) - np.log(w/h))/.5)**2))).astype(np.float32)
    return v / max(.0001, np.linalg.norm(v))


class MarkModel:
    def __init__(self, path):
        # Numeric weights and Unicode labels only. Loading never unpickles Python data.
        with np.load(path, allow_pickle=False) as data:
            if str(data["format"]) != FORMAT:
                raise ValueError("Incompatible notation mark checkpoint")
            self.labels = data["labels"].astype(str)
            self.weights = data["weights"].astype(np.float32)
        if self.weights.ndim != 2 or self.weights.shape != (len(self.labels), 1932):
            raise ValueError("Unexpected notation mark checkpoint shape")
        self.heads = {}
        for head, prefixes in (("header", ("clef:", "time:", "negative:")),
                               ("number", ("number:", "negative:")),
                               ("above", ("chord:", "fermata:", "negative:")),
                               ("below", ("fermata:", "negative:")),
                               ("chars", ("char:",))):
            active = np.array([s.startswith(prefixes) for s in self.labels])
            self.heads[head] = self.labels[active], self.weights[active]

    def classify(self, mask, head):
        feat = glyph_features(mask)
        if feat is None:
            return None
        labels, weights = self.heads[head]
        # An einsum avoids BLAS spawning a worker pool for each tiny matrix-vector product.
        scores = np.einsum("ij,j->i", weights, feat)
        i = int(np.argmax(scores))
        label, best = labels[i], float(scores[i])
        if label.startswith("negative:"):
            return None
        runner = float(np.max(scores[labels != label], initial=-1))
        threshold = {"header":.53, "number":.59, "below":.74, "above":.71, "chars":.64}[head]
        if best < threshold or best - runner < .014:
            return None
        return label, min(1., best)


    def chord_letters(self, mask):
        """Decode separable letters to allow slash basses and unseen chord spellings."""
        runs = _runs(mask.any(axis=0))
        if not 2 <= len(runs) <= 10:
            return None
        # Decode a short beam of possible character strings. Shape ambiguity such
        # as i versus a narrow musical sharp can be resolved by chord grammar.
        labels,weights=self.heads["chars"]
        beams=[("",0.)]
        for position,(left,right) in enumerate(runs):
            feature=glyph_features(mask[:,left:right])
            scores=np.einsum("ij,j->i",weights,feature)
            ranked=np.argsort(-scores)
            best=float(scores[ranked[0]])
            choices={}
            for i in ranked:
                score=float(scores[i])
                if score<max(.59,best-.115) or len(choices)>=4:
                    break
                char=labels[i].split(":",1)[1]
                char={"♭":"b","♯":"#"}.get(char,char)
                if (position==0 and char not in "ABCDEFGH") or char in choices:
                    continue
                choices[char]=score
            if not choices:
                return None
            beams=sorted(((s+c,q+t) for s,q in beams for c,t in choices.items()),
                         key=lambda item:-item[1])[:40]
        from app.chords import normalize_symbol
        valid={}
        for word,total in beams:
            try:
                canonical=normalize_symbol(word)
            except ValueError:
                continue
            valid.setdefault(canonical,total/len(runs))
        if not valid:
            return None
        options=sorted(valid.items(),key=lambda item:-item[1])
        word,score=options[0]
        if score < .735 or (len(options)>1 and score-options[1][1]<.011):
            return None
        return "chord:"+word,float(score)



@lru_cache(maxsize=3)
def _load(path, mtime_ns, size):
    # The file signature invalidates the process cache after an atomic model promotion.
    return MarkModel(path)


def _runs(active):
    edges = np.flatnonzero(np.diff(np.r_[False, active, False]))
    return list(zip(edges[::2], edges[1::2]))


def _clusters(mask, xgap):
    """Group adjacent character columns; vertically separated fermata dots stay attached."""
    groups = []
    for left, right in _runs(mask.any(axis=0)):
        if groups and left - groups[-1][1] <= xgap:
            groups[-1][1] = right
        else:
            groups.append([left, right])
    for left, right in groups:
        rows = np.flatnonzero(mask[:, left:right].any(axis=1))
        yield int(left), int(rows[0]), int(right), int(rows[-1]+1)


def _clear_lines(mask, rows, gap):
    # Remove long horizontal runs even where an antialiased or tilted staff line
    # crosses its nominal row. Preserve compact ink crossing vertically through it.
    clean = mask.copy()
    radius = max(1, round(.20*gap))
    for y in range(max(0,rows[0]-round(.9*gap)),min(len(mask), rows[-1]+round(.9*gap)+1)):
        for left,right in _runs(mask[y]):
            if right-left < 2.8*gap:
                continue
            above = mask[max(0,y-radius-1):y,left:right].any(axis=0)
            below = mask[y+1:min(len(mask),y+radius+2),left:right].any(axis=0)
            # Sample past the staff stroke to keep true vertical symbol intersections.
            if y-radius>=0 and y+radius<len(mask):
                above &= mask[y-radius,left:right]
                below &= mask[y+radius,left:right]
            clean[y,left:right] = above & below
    return clean


def _components(mask, min_ink, clip_low=False, clip_high=False, return_boxes=False):
    """Filter disconnected print speckles and clipped stems before grouping chord letters."""
    # Connect runs across consecutive rows. This works with NumPy and Pillow alone.
    parents=[]
    areas=[]
    extents=[]
    def find(i):
        while parents[i]!=i:
            parents[i]=parents[parents[i]]
            i=parents[i]
        return i
    last=[]
    row_runs=[]
    for y,row in enumerate(mask):
        cur=[]
        k=0
        for a,b in _runs(row):
            a,b=int(a),int(b)
            i=len(parents)
            parents.append(i)
            areas.append(b-a)
            extents.append([a,y,b,y+1])
            while k<len(last) and last[k][1]<a: k+=1
            j=k
            while j<len(last) and last[j][0]<=b:
                root=find(last[j][2])
                new=find(i)
                if new!=root:
                    parents[new]=root
                j+=1
            cur.append((a,b,i))
        row_runs.append(cur)
        last=cur
    size={}
    bounds={}
    for i,box in enumerate(extents):
        idx=find(i)
        size[idx]=size.get(idx,0)+areas[i]
        old=bounds.setdefault(idx,box.copy())
        old[0],old[1],old[2],old[3]=min(old[0],box[0]),min(old[1],box[1]),max(old[2],box[2]),max(old[3],box[3])
    keep={i for i,box in bounds.items() if size[i]>=min_ink and
          not ((clip_low and box[1]==0) or (clip_high and box[3]==len(mask)))}
    result=np.zeros_like(mask)
    for y,runs in enumerate(row_runs):
        for a,b,i in runs:
            if find(i) in keep:
                result[y,a:b]=True
    return (result, [bounds[i] for i in sorted(keep)]) if return_boxes else result


def _annotation_boxes(clean, pieces, gap):
    """Separate rows before joining letters; a chord can sit above a guitar grid."""
    rows=[]
    for box in sorted(pieces,key=lambda p:(p[1]+p[3])/2):
        x0,y0,x1,y1=box
        if y1-y0 > 3.2*gap or x1-x0>12*gap:
            continue
        center=(y0+y1)/2
        candidates=[]
        for i,row in enumerate(rows):
            cy=np.median([(p[1]+p[3])/2 for p in row])
            if abs(center-cy)<=.74*gap:
                candidates.append((abs(center-cy),i))
        if candidates:
            rows[min(candidates)[1]].append(box)
        else:
            rows.append([box])
    for row in rows:
        words=[]
        for x0,y0,x1,y1 in sorted(row):
            if words and x0-words[-1][2]<=max(1,round(.42*gap)):
                rect=words[-1]
                rect[1]=min(rect[1],y0)
                rect[2]=max(rect[2],x1)
                rect[3]=max(rect[3],y1)
            else:
                words.append([x0,y0,x1,y1])
        yield from words


def _staff_view(image):
    # Limit work on large photos while retaining enough resolution for chord lettering.
    gray = ImageOps.exif_transpose(image).convert("L")
    gray.thumbnail((2500, 600), Image.Resampling.LANCZOS)
    mask = ink_image(gray)
    rows = _groups(_line_candidates(mask))
    if len(rows) != 1:
        _, rows = _find(gray)
    if len(rows) != 1:
        return None
    rows = rows[0][1]
    gap = (rows[-1]-rows[0])/4
    if gap < 3:
        return None
    return mask, _clear_lines(mask, rows, gap), rows, gap


def _aligned_view(image):
    """Estimate staff slope locally; keep the inverse geometry for the user's boxes."""
    gray=ImageOps.exif_transpose(image)
    if "A" in gray.getbands():
        rgba=gray.convert("RGBA")
        paper=Image.new("RGBA",rgba.size,"white")
        paper.alpha_composite(rgba)
        gray=paper
    gray=gray.convert("L")
    gray.thumbnail((2500,600),Image.Resampling.LANCZOS)
    w,h=gray.size
    if w<16 or h<16:
        return None,0
    _, groups=_find(gray)
    if len(groups)>1:
        return None,0
    base=_staff_view(gray)
    samples=[]
    for i in range(5):
        _,local=_find(gray.crop((i*w//5,0,(i+1)*w//5,h)))
        if len(local)==1:
            rows=local[0][1]
            samples.append(((i+.5)*w/5,rows[2],(rows[-1]-rows[0])/4))
    # Fit the middle line across horizontal windows; ignore accidental text baselines.
    if len(samples)>=3:
        g=np.median([s[2] for s in samples])
        samples=[s for s in samples if abs(s[2]-g)<.22*g]
    slopes=[(b[1]-a[1])/(b[0]-a[0]) for i,a in enumerate(samples) for b in samples[i+1:]]
    if len(slopes)>=3:
        angle=math.degrees(math.atan(float(np.median(slopes))))
        if .24<abs(angle)<=5:
            view=_staff_view(gray.rotate(angle,Image.Resampling.BILINEAR,fillcolor=255))
            if view is not None:
                return view,angle
    if base is not None:
        return base,0
    if h < .50*w:  # very tall/multi-system selections require narrower manual cropping
        for angle in (-1,1,-2,2,-3,3,-4,4):
            view=_staff_view(gray.rotate(angle,Image.Resampling.BILINEAR,fillcolor=255))
            if view is not None:
                return view,angle
    return None,0


def review_patch(image,box):
    """Use identical staff cleanup at training time; transform the reviewed source box."""
    view,angle=_aligned_view(image)
    mask=view[1] if view is not None else ink_image(image)
    h,w=mask.shape
    rect=tuple(round(v*n) for v,n in zip(box,(w,h,w,h)))
    if angle:
        rect=_map_box(rect,-angle,(w,h),(w,h))
    a,b,c,d=rect
    return mask[b:d,a:c]


def read_marks(image, checkpoint=None):
    """Return reviewable detections, abstaining on unfamiliar shapes or ambiguous staves."""
    path = Path(checkpoint or os.environ.get("SCORELAB_MARK_MODEL", DEFAULT_MODEL)).resolve()
    signature = path.stat()
    model = _load(str(path), signature.st_mtime_ns, signature.st_size)
    view,angle = _aligned_view(image)
    if view is None:
        return []
    mask, clean, rows, g = view
    h, w = mask.shape
    top, bottom = rows[0], rows[-1]
    out = []

    def emit(kind, value, box, confidence):
        if angle:
            box=_map_box(box,angle,(w,h),(w,h))
        x0,y0,x1,y1 = box
        x = x0 if kind == "chord" else (x0+x1)/2
        out.append(dict(kind=kind, value=value, x=round(x/w, 6),
                        box=[round(v/n,6) for v,n in zip(box,(w,h,w,h))],
                        confidence=round(confidence, 3)))

    # Read the header at the beginning of a staff and after visible full-height barlines.
    separators = [b for a,b in _runs(mask[top:bottom+1].mean(axis=0) > .89) if b-a < .6*g]
    staff_ink = np.flatnonzero(mask[rows].sum(axis=0) >= 3)
    starts = [int(staff_ink[0]) if len(staff_ink) else 0, *separators]
    a, b = max(0, round(top-1.6*g)), min(h, round(bottom+2.6*g))
    header, pieces = _components(clean[a:b],max(3,round(.055*g*g)),return_boxes=True)
    # A brace, key signature or note can nearly touch a clef. Keep individual
    # connected components as proposals alongside complete clustered columns.
    pieces=[p for p in pieces if p[3]-p[1]>=.22*g and p[2]-p[0]>=.12*g]
    boxes=set(_clusters(header,max(1,round(.24*g))))
    for left,yt,right,yb in pieces:
        boxes.add((left,yt,right,yb))
        # Join the upper and lower digits of a printed meter; bass dots get grouped too.
        near=[p for p in pieces if left-.65*g <= (p[0]+p[2])/2 <= right+.65*g
              and p[1]+a>=top-.42*g and p[3]+a<=bottom+.42*g]
        if near:
            boxes.add((min(p[0] for p in near),min(p[1] for p in near),
                       max(p[2] for p in near),max(p[3] for p in near)))
    # Dense engravings can attach an initial barline, octave numeral or key
    # accidental to a treble clef. Propose its expected staff-relative height
    # using the top loop as an anchor, independently of neighboring objects.
    top_loop = round(top-.7*g)
    if a+1 <= top_loop and bottom+1.35*g < h:
        band = header[max(0,top_loop-a-round(.28*g)):top_loop-a+1]
        for lo,hi in _runs(band.any(axis=0)):
            if not (.18*g <= hi-lo <= 1.15*g) or lo > .25*w:
                continue
            mid=(lo+hi)/2
            for half_left,half_right in ((1.38,1.),(1.7,1.),(1.25,1.3)):
                left,right=max(0,round(mid-half_left*g)),min(w,round(mid+half_right*g))
                for start,end in ((-1.6,5.75),(-1.4,5.6)):
                    yy=max(0,round(top+start*g)-a)
                    tt=min(b-a,round(top+end*g)-a)
                    dense=header[yy:tt,left:right]
                    horizontal=dense.sum(axis=0)
                    # Exclude an adjacent straight vertical opening barline.
                    if dense.size and horizontal.max() > .78*len(dense):
                        continue
                    boxes.add((left,yy,right,tt))
    # Ignore tiny residual fragments lying beside tall symbols when trimming each box.
    proposals=[]
    for x0,y0,x1,y1 in sorted(boxes):
        y0 += a
        y1 += a
        if not (x0 < .25*w or any(-g <= x0-s <= 11*g for s in starts)):
            continue
        if not (.62*g <= x1-x0 <= 4.65*g and 1.65*g <= y1-y0 <= 8*g):
            continue
        samples = header[y0-a:y1-a,x0:x1]
        ys,xs = np.nonzero(samples)
        if not len(xs):
            continue
        x1,y1=x0+int(xs.max())+1,y0+int(ys.max())+1
        x0,y0=x0+int(xs.min()),y0+int(ys.min())
        samples=header[y0-a:y1-a,x0:x1]
        hit = model.classify(samples, "header")
        if hit:
            label, confidence = hit
            kind, value = label.split(":",1)
            plausible = (confidence >= .72 and top-.6*g <= y0 and y1 <= bottom+.6*g)
            if kind=="clef":
                if value=="c":
                    # For both C-clefs the central notch denotes C4. Its vertical
                    # position distinguishes alto (middle line) and tenor (fourth).
                    anchor=((y0+y1)/2-top)/g
                    value="alto" if abs(anchor-2)<abs(anchor-1) else "tenor"
                    plausible=(3.25*g<y1-y0<4.7*g and abs(anchor-(2 if value=="alto" else 1))<.32)
                else:
                    plausible = ((y0 < top-.30*g and y1 > bottom+.28*g and
                             1.25*g<x1-x0<3.7*g) if value=="treble" else
                             (top-.8*g < y0 < top+.5*g and top+2.35*g < y1 < bottom+.8*g))
            if plausible:
                proposals.append(("meter" if kind=="time" else kind,value,(x0,y0,x1,y1),confidence))
                continue
        # Stacked numbers are independent classes; unseen combinations can be read.
        if y0 < top-.65*g or y1 > bottom+.65*g or y1-y0 < 2.85*g or x1-x0 < .65*g:
            continue
        mid = round((top+bottom)/2)
        nums = [model.classify(header[start-a:end-a,x0:x1], "number")
                for start,end in ((y0,mid),(mid,y1))]
        if all(nums):
            numerator, denominator = (int(hit[0].split(":")[1]) for hit in nums)
            # Engraved 1/1 resembles a plain vertical staff stroke. Demand
            # stronger evidence when both proposed numerals are straight lines.
            if denominator in DENOMINATORS and ((numerator,denominator)!=(1,1) or min(n[1] for n in nums)>.85):
                proposals.append(("meter",f"{numerator}/{denominator}",(x0,y0,x1,y1),min(n[1] for n in nums)))
    accepted=[]
    for kind,value,box,score in sorted(proposals,key=lambda item:-item[3]):
        # Neighboring proposals can cover the same physical symbol.
        if any(min(old[2],box[2])>max(old[0],box[0]) for old in accepted):
            continue
        accepted.append(box)
        emit(kind,value,box,score)

    for head, lo, hi in (("above",0,max(0,round(top-.30*g))),
                         ("below", min(h,round(bottom+.30*g)), h)):
        if hi <= lo:
            continue
        band, pieces = _components(clean[lo:hi], max(2, round(.027*g*g)),
                               clip_low=head=="below",clip_high=head=="above",return_boxes=True)
        for x0,y0,x1,y1 in _annotation_boxes(band,pieces,g):
            y0 += lo
            y1 += lo
            if (head == "above" and y1 == hi) or (head == "below" and y0 == lo):
                continue  # clipped stems are not standalone markings
            if (.4*g <= y1-y0 <= 3.2*g and .30*g <= x1-x0 <= 12*g):
                patch = band[y0-lo:y1-lo,x0:x1]
                hit = model.classify(patch,head)
                if hit is None and head=="above":
                    hit = model.chord_letters(patch)
                if hit:
                    label, confidence = hit
                    kind,value = label.split(":",1)
                    emit(kind,value,(x0,y0,x1,y1),confidence)
    return sorted(out, key=lambda mark:(mark["x"],mark["kind"]))
