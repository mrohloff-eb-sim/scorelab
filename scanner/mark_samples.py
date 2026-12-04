"""Generate labeled glyphs and full staff scenes for independent mark-reader experiments."""
from functools import lru_cache
import random

import numpy as np

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps

from .generate import _Pen, _clef


# Chords form a word dictionary. A verified example can extend it at training time.
ROOTS = ("C","D","E","F","G","A","B","Bb","Eb","Ab","Db","Gb","F#","C#","G#","D#","A#")
CHORDS = tuple(r+s for r in ROOTS for s in ("","m","7","m7","maj7","dim","6","sus4")) + (
    "G7/B","G/B","D/F#","C/E","F/A","A/C#","Am/G","Bb/D","C/G","Dm/F","E/G#","Em/G",
    "C9","Asus2","Gsus2","Dsus2","A9","Bdim7","Cmaj9","Am9","Dm7b5")
SCENE_CHORDS = CHORDS
CHORDS += tuple(
        root+"/"+bass for root in ("C","D","E","F","G","A","B") for bass in ROOTS if root!=bass)
FONTS = ("DejaVuSans.ttf","DejaVuSerif.ttf","DejaVuSans-Bold.ttf","LiberationSans-Regular.ttf",
         "LiberationSerif-Regular.ttf","DejaVuSerif-Bold.ttf","LiberationSerif-Bold.ttf","OpenSans-Semibold.ttf","builtin")
TEST_FONTS = ("LiberationSans-Bold.ttf","DejaVuSansCondensed.ttf","LiberationSerif-Italic.ttf","builtin")
SCENE_FONTS=tuple(f for f in FONTS if f not in ("LiberationSerif-Bold.ttf","OpenSans-Semibold.ttf"))
DIRECT = ("clef:treble","clef:bass","clef:c","fermata:fermata","time:4/4","time:2/2")


@lru_cache(maxsize=256)
def font(name,size):
    try:
        if name != "builtin":
            return ImageFont.truetype(name,size)
    except OSError:
        pass
    return ImageFont.load_default(size=size)


def _trim(img):
    return img.crop(img.getbbox()) if img.getbbox() else img


@lru_cache(maxsize=8192)
def _text(string,name):
    f = font(name,70)
    x,y,r,b=f.getbbox(string)
    image=Image.new("L",(max(1,r-x+4),max(1,b-y+4)))
    ImageDraw.Draw(image).text((2-x,2-y),string,font=f,fill=255)
    return _trim(image)


def _mark_shape(label,rng,face,engraved):
    kind,value = label.split(":",1)
    if kind in ("chord","number","char"):
        # Lead sheets mix text sharps/flats with engraved, smaller accidentals.
        if engraved and kind=="chord" and rng.random()<.54:
            value=value.replace("#","♯").replace("b","♭")
        if value in ("♭","♯") or (kind=="chord" and ("♯" in value or "♭" in value)):
            parts=[]
            for char in value:
                if char not in ("♭","♯"):
                    parts.append(_text(char,face))
                    continue
                accidental=Image.new("L",(46,78))
                pen=ImageDraw.Draw(accidental)
                if char=="♭":
                    pen.line((12,4,12,70,26,59,32,49,32,43,29,39,24,39,17,43,12,49),fill=255,width=5)
                else:
                    for x in (11,30):
                        pen.line((x,8,x,68),fill=255,width=4)
                    for y in (31,49):
                        pen.line((3,y+5,38,y-6),fill=255,width=6)
                parts.append(_trim(accidental))
            # Superscripting/high baselines differ by publisher; preserve the
            # grammar label while varying its actual typographical realization.
            widths=[part.width for part in parts]
            out=Image.new("L",(sum(widths)+3*len(parts),max(p.height for p in parts)+9))
            x=0
            for part in parts:
                y=out.height-part.height-rng.randint(0,6)
                out.paste(part,(x,y),part);x+=part.width+rng.randint(0,3)
            return _trim(out)
        return _text(value,face)
    if kind == "negative":
        if value == "text":
            return _text(rng.choice(("p","f","mp","ff","rit.","la","and","solo","II","T","3","9",
                                     "V","dim.","8va","al","D.C.","I","7","♯","cresc.")),face)
        image = Image.new("L",(110,140))
        d = ImageDraw.Draw(image)
        nx,ny = rng.randint(8,50),rng.randint(48,100)
        d.ellipse((nx,ny,nx+30,ny+20),fill=255)
        d.line((nx+28,ny+10,nx+28,4),fill=255,width=rng.randint(3,8))
        if rng.random()<.5:
            d.arc((nx+8,2,nx+55,48),270,70,fill=255,width=6)
        return _trim(image)
    # Music fonts are optional. The vector forms keep retraining portable.
    built = rng.random() < .46
    if not built:
        try:
            ImageFont.truetype("NotoMusic-Regular.ttf",70)
        except OSError:
            built = True
    if not built:
        symbol = {"clef:treble":"𝄞","clef:bass":"𝄢","clef:c":"𝄡","time:4/4":"𝄴","time:2/2":"𝄵",
                  "fermata:fermata":rng.choice(("𝄐","𝄑"))}[label]
        return _text(symbol,"NotoMusic-Regular.ttf")
    if kind == "time":
        image = _text("C",face).copy()
        if value == "2/2":
            d = ImageDraw.Draw(image)
            d.line((image.width//2,0,image.width//2,image.height),fill=255,width=4)
        return image
    image=Image.new("L",(180,190))
    d=ImageDraw.Draw(image)
    width=rng.randint(4,9)
    if kind == "fermata":
        d.arc((20,24,150,155),180,360,fill=255,width=width)
        r=rng.randint(7,12)
        d.ellipse((85-r,83-r,85+r,83+r),fill=255)
        if rng.random()<.5:
            image=ImageOps.flip(image)
    elif value == "treble":
        _clef(_Pen(image,255,1),90,116,26)
    elif value == "c":
        # The central notch identifies the line for middle C in both C-clefs.
        d.rectangle((19,22,32,158), fill=255)
        d.rectangle((39,22,43,158), fill=255)
        for flip in (False,True):
            cy=lambda y:180-y if flip else y
            d.line([(46,cy(89)),(55,cy(60)),(65,cy(72)),(77,cy(66)),
                    (81,cy(43)),(73,cy(28)),(60,cy(30)),(57,cy(38))],fill=255,width=8,joint="curve")
            d.ellipse((52,min(cy(32),cy(43)),63,max(cy(32),cy(43))),fill=255)
    else:
        d.arc((30,32,115,146),196,78,fill=255,width=width+3)
        d.ellipse((27,68,53,92),fill=255)
        for cy in (49,84):
            d.ellipse((128,cy,140,cy+12),fill=255)
    return _trim(image)


def glyph(label,rng,height,face,alter=True,engraved=True):
    """Render a tightly boxed, antialiased glyph with variable proportions and rotation."""
    image=_mark_shape(label,rng,face,engraved)
    width=round(height*image.width/max(1,image.height)*rng.uniform(.85,1.15))
    image=image.resize((max(2,width),max(2,height)),Image.Resampling.LANCZOS)
    if alter:
        image=image.rotate(rng.uniform(-3.2,3.2),Image.Resampling.BICUBIC,expand=True)
    return _trim(image.point(lambda p:p if p>34 else 0))


def staff_scene(seed,heldout=False,diagrams=False):
    """Draw a labeled, single-staff excerpt. Truth is independent of box proposals."""
    rng = random.Random(seed)
    g = rng.randint(10,17)
    width,height=42*g,15*g
    top=5*g
    paper,ink=rng.randint(215,255),rng.randint(0,46)
    canvas=Image.new("L",(width,height),paper)
    d=ImageDraw.Draw(canvas)
    face=rng.choice(TEST_FONTS if heldout else FONTS if diagrams else SCENE_FONTS)
    for i in range(5):
        d.line((g,top+i*g,width-g,top+i*g),fill=ink,width=rng.choice((1,1,2)))
    truth=[]

    def paste(label,x,cy,high,mark=None,below=False):
        ink_layer=glyph(label,rng,max(3,round(high)),face,engraved=diagrams)
        if label == "fermata:fermata":
            # The continuous curved arc sits above a note or below an inverted mark.
            half=max(1,ink_layer.height//2)
            if (np.count_nonzero(np.array(ink_layer)[:half].sum(axis=0)) >
                np.count_nonzero(np.array(ink_layer)[half:].sum(axis=0))) == below:
                ink_layer=ImageOps.flip(ink_layer)
        left,above=round(x),round(cy-ink_layer.height/2)
        canvas.paste(ink,(left,above,left+ink_layer.width,above+ink_layer.height),ink_layer)
        if mark:
            kind,value=mark
            truth.append(dict(kind=kind,value=value,x=(left if kind=="chord" else left+ink_layer.width/2)/width))

    if rng.random() < .89:
        clef=rng.choice(("treble","bass","alto","tenor"))
        center, clef_height = {"treble":(2.2,6.6),"bass":(1.55,3.25),"alto":(2,4.0),"tenor":(1,4.0)}[clef]
        shape = "c" if clef in ("alto","tenor") else clef
        paste("clef:"+shape,1.7*g,top+center*g,clef_height*g,("clef",clef))
    if rng.random()<.83:
        num,den=rng.choice(((2,2),(2,4),(3,4),(4,4),(6,8),(9,8),(12,8),(5,4),(7,8),(3,2)))
        if rng.random()<.16 and (num,den) in ((2,2),(4,4)):
            paste(f"time:{num}/{den}",6*g,top+2*g,3.45*g,("meter",f"{num}/{den}"))
        else:
            for i,n in enumerate((num,den)):
                paste("number:"+str(n),6*g,top+(1+2*i)*g,1.62*g)
            truth.append(dict(kind="meter",value=f"{num}/{den}",x=6.7*g/width))
    position_tokens=[]
    for index in range(4):
        x=(11+7*index)*g
        y=top+rng.choice((0,.5,1,1.5,2,2.5,3,3.5,4))*g
        # Melody training projects every staff onto treble first. Top line F5
        # through bottom line E4 in half-gap steps; pitch labels are clef-independent.
        steps=("F5","E5","D5","C5","B4","A4","G4","F4","E4")
        position_tokens.append(steps[round(2*(y-top)/g)]+":q")
        d.ellipse((x-.65*g,y-.45*g,x+.65*g,y+.45*g),fill=ink)
        up=y>=top+2*g
        sx=x+(.55 if up else -.55)*g
        d.line((sx,y,sx,y+(-2.9 if up else 2.9)*g),fill=ink,width=max(1,g//7))
        roll=rng.random()
        if roll<.37:
            chord=rng.choice(CHORDS if diagrams else SCENE_CHORDS)
            paste("chord:"+chord,x-.65*g,top-2.4*g,rng.uniform(1,1.38)*g,("chord",chord))
        elif roll<.63:
            above = rng.random()<.72
            paste("fermata:fermata",x-.78*g,top+(-1.6 if above else 5.85)*g,
                  rng.uniform(.72,1.15)*g,("fermata","fermata"),below=not above)
        elif roll<.82:
            paste("negative:text",x,top-2.4*g,1.1*g)
    if diagrams:
        # Draw boxes below the chord names and genuine text on another row, as
        # on guitar lead sheets. Retain all original note and marking coordinates.
        extra=random.Random(seed+1_638_291)
        expanded=Image.new("L",(width,height+4*g),paper)
        expanded.paste(canvas,(0,4*g))
        canvas=expanded
        d=ImageDraw.Draw(canvas)
        for t in truth:
            if t["kind"]!="chord":
                continue
            left=round(t["x"]*width)
            # Lift the entire word with its paper background above the diagram.
            a=round((5-2.4-.9+4)*g)
            b=round((5-2.4+.9+4)*g)
            right=min(width,left+6*g)
            word=canvas.crop((left,a,right,b))
            d.rectangle((left,a,right-1,b-1),fill=paper)
            canvas.paste(word,(left,a-round(3.0*g)))
            for k in range(6):
                sx=round(left+k*.42*g)
                d.line((sx,a,sx,b),fill=ink)
            for k in range(5):
                sy=round(a+(b-a)*k/4)
                d.line((left,sy,left+2.10*g,sy),fill=ink)
            for _ in range(3):
                sx=left+extra.randint(0,5)*.42*g
                sy=a+extra.randint(0,3)*(b-a)/4+(b-a)/8
                d.ellipse((sx-.13*g,sy-.13*g,sx+.13*g,sy+.13*g),fill=ink)
        # A camera tilt challenges the staff anchor; x stays exact under this shear.
        slope=extra.uniform(-.041,.041)
        pad=round(abs(slope)*width/2)+2
        canvas=canvas.transform((width,canvas.height+2*pad),Image.Transform.AFFINE,
                                (1,0,0,-slope,1,slope*width/2-pad),
                                resample=Image.Resampling.BILINEAR,fillcolor=paper)
    if rng.random()<.3:
        canvas=canvas.filter(ImageFilter.GaussianBlur(radius=rng.uniform(.25,.55)))
    canvas.info["position_tokens"]=position_tokens
    return canvas,truth
