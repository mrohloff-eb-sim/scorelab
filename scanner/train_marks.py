"""Fit a lightweight mark classifier and measure exact-label detection on held-out staff images."""
import argparse
from collections import defaultdict
import json
import math
from tempfile import NamedTemporaryFile
from pathlib import Path
import random

import numpy as np
from PIL import Image

from app.chords import normalize_symbol
from .mark_reader import DEFAULT_MODEL, FORMAT, DENOMINATORS, glyph_features, read_marks, review_patch
from .mark_samples import CHORDS, DIRECT, FONTS, TEST_FONTS, glyph, staff_scene


def reviewed_samples(manifest):
    """Keep splits grouped by source, extracting only reviewed training patches."""
    samples = defaultdict(list)
    if not manifest:
        return samples
    assigned = {}
    image_splits = {}
    for line_number,line in enumerate(manifest.read_text(encoding="utf-8").splitlines(),1):
        if not line.strip():
            continue
        row=json.loads(line)
        path=(manifest.parent/row["image"]).resolve()
        group=row.get("group",str(path))
        split=row.get("split","train")
        if split not in ("train","val","test") or (assigned.setdefault(group,split)!=split or image_splits.setdefault(path,split)!=split):
            raise ValueError(f"{manifest}:{line_number}: inconsistent source split")
        if split!="train":
            continue
        kind,value=row["kind"],row["value"]
        box=row["box"]
        if (not isinstance(box,list) or len(box)!=4 or not all(type(v) in (float,int) and math.isfinite(v) for v in box)
                or not (0<=box[0]<box[2]<=1 and 0<=box[1]<box[3]<=1)):
            raise ValueError(f"{manifest}:{line_number}: expected normalized xyxy box")
        with Image.open(path) as image:
            crop=review_patch(image,box)
        labels=[]
        if kind=="meter":
            n,den=(int(s) for s in value.split("/"))
            if not (1<=n<=32 and den in DENOMINATORS):
                raise ValueError(f"Unsupported meter {value}")
            # A common/cut-time glyph is one cluster, unlike stacked numerals.
            rows=np.flatnonzero(crop.any(axis=1))
            breaks=np.flatnonzero(np.diff(rows)>1)
            if len(breaks) and len(rows):
                split_row=int(rows[min(breaks,key=lambda i:abs(rows[i]-len(crop)/2))])+1
                labels=[(f"number:{n}",crop[:split_row]),(f"number:{den}",crop[split_row:])]
            elif (n,den) in ((4,4),(2,2)):
                labels=[("time:"+value,crop)]
        elif kind=="chord":
            labels=[("chord:"+normalize_symbol(value),crop)]
        elif (kind=="clef" and value in ("treble","bass","alto","tenor")) or (kind=="fermata" and value=="fermata"):
            labels=[("clef:c" if value in ("alto","tenor") else kind+":"+value,crop)]
        else:
            raise ValueError(f"Unsupported mark {kind} {value}")
        for label,patch in labels:
            feature=glyph_features(patch)
            if feature is not None:
                samples[label].append(feature)
    return samples


def prototypes(matrix,count):
    """Learn several style-dependent class centroids with spherical k-means."""
    samples=np.asarray(matrix,dtype=np.float32)
    centers=[samples[0]]
    # Farthest-first initialization keeps rare handwritten/font variants represented.
    nearest=samples@centers[0]
    for _ in range(1,min(count,len(samples))):
        centers.append(samples[int(np.argmin(nearest))])
        nearest=np.maximum(nearest,samples@centers[-1])
    centers=np.stack(centers)
    for _ in range(5):
        membership=(samples@centers.T).argmax(axis=1)
        for i in range(len(centers)):
            subset=samples[membership==i]
            if len(subset):
                center=subset.mean(axis=0)
                centers[i]=center/max(1e-8,np.linalg.norm(center))
    return centers


def fit(output,reviews,seed,variants):
    rng=random.Random(seed)
    np_rng=np.random.default_rng(seed)
    reviewed=reviewed_samples(reviews)
    # A new reviewer-supplied chord also gets independent synthetic font variations.
    classes = sorted(set(DIRECT)|{"number:"+str(n) for n in range(1,33)}
                     |{"chord:"+s for s in CHORDS}|{"char:"+c for c in "ABCDEFGH#b/0123456789adgijmsu♯♭"}|{"negative:text","negative:note"}|set(reviewed))
    weights,labels=[],[]
    total=0
    for label in classes:
        count = variants*4 if label.startswith("negative:") else variants
        matrix=[]
        for i in range(count):
            face=FONTS[i%len(FONTS)]
            height = rng.randint(32,85) if label.startswith("clef:") else rng.randint(10,38)
            g=glyph(label,rng,height,face)
            values=np.asarray(g,dtype=np.int16)
            threshold=rng.randint(67,155)
            mask=values+np_rng.normal(0,6,values.shape)>threshold
            if label.startswith(("clef:","number:","time:")) and i%3==0:
                # Model residual gaps where printed staff lines crossed the symbols.
                for row in range(rng.randint(0,5),len(mask),max(4,len(mask)//4)):
                    if 0<row<len(mask)-1:
                        mask[row]=mask[row-1] & mask[row+1]
            feature=glyph_features(mask)
            if feature is not None:
                matrix.append(feature)
        total+=len(matrix)
        clusters=prototypes(matrix,36 if label.startswith("negative:") else 9)
        weights.extend(clusters)
        labels.extend([label]*len(clusters))
        if reviewed[label]:
            # Keep reviewed exemplars represented even when few originals are available.
            extra=prototypes(reviewed[label],12)
            weights.extend(extra)
            labels.extend([label]*len(extra))
    output.parent.mkdir(exist_ok=True,parents=True)
    # Atomic replacement lets concurrent scans finish using their already-loaded model.
    with NamedTemporaryFile(dir=output.parent,suffix=".npz",delete=False) as tmp:
        tmp_path=Path(tmp.name)
        np.savez_compressed(tmp,format=FORMAT,labels=np.asarray(labels),weights=np.asarray(weights,np.float16))
    tmp_path.replace(output)
    return dict(synthetic_train_glyphs=total,reviewed_train_patches=sum(map(len,reviewed.values())),
                prototype_count=len(labels),chord_symbols=[s[6:] for s in classes if s.startswith("chord:")])


def evaluate(checkpoint,seed,scenes,diagrams=False):
    counts=defaultdict(lambda:dict(tp=0,fp=0,fn=0))
    for i in range(scenes):
        image,truth=staff_scene(seed+i,heldout=True,diagrams=diagrams)
        predictions=sorted(read_marks(image,checkpoint),key=lambda pred:-pred["confidence"])
        for mark in predictions:
            # Matching needs the correct class, exact symbol and nearby written position.
            options=[(abs(t["x"]-mark["x"]),j) for j,t in enumerate(truth)
                     if t["kind"]==mark["kind"] and t["value"]==mark["value"]]
            if options and min(options)[0] < .045:
                truth.pop(min(options)[1])
                counts[mark["kind"]]["tp"]+=1
            else:
                counts[mark["kind"]]["fp"]+=1
        for t in truth:
            counts[t["kind"]]["fn"]+=1
    for c in counts.values():
        c["precision"]=round(c["tp"]/max(1,c["tp"]+c["fp"]),4)
        c["recall"]=round(c["tp"]/max(1,c["tp"]+c["fn"]),4)
    return dict(heldout_staff_scenes=scenes,scene_seed=seed,by_kind=counts,
                metric="exact label and horizontal position within 4.5% of crop width; greedy one-to-one matching",
                synthetic_fonts_train=FONTS,synthetic_fonts_test=TEST_FONTS)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviews",type=Path,help="JSONL of reviewed image boxes")
    parser.add_argument("--output",type=Path,default=DEFAULT_MODEL)
    parser.add_argument("--report",type=Path)
    parser.add_argument("--seed",type=int,default=10923)
    parser.add_argument("--variants",type=int,default=49)
    parser.add_argument("--scenes",type=int,default=150)
    parser.add_argument("--evaluation-seed",type=int,help="First independent evaluation scene seed")
    args=parser.parse_args()
    if args.variants<7 or args.scenes<1:
        parser.error("Use at least seven training styles and one held-out staff")
    run=fit(args.output,args.reviews,args.seed,args.variants)
    evaluation_seed=args.evaluation_seed if args.evaluation_seed is not None else args.seed+1_000_000
    metrics=evaluate(args.output,evaluation_seed,args.scenes)
    report=dict(format=FORMAT,seed=args.seed,variants=args.variants,**run,**metrics)
    report["diagram_staves"]=evaluate(args.output,evaluation_seed+1_000_000,max(1,args.scenes//2),diagrams=True)
    if args.reviews:
        from .mark_evaluation import evaluate_reviews
        report["reviewed_holdout"]=evaluate_reviews(args.output,args.reviews)
    path=args.report or args.output.with_suffix(".json")
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(metrics["by_kind"],indent=2))


if __name__=="__main__":
    main()
