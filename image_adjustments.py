"""Shared SDR tone/color math for generation-image previews and 16-bit export."""
from dataclasses import dataclass
from functools import lru_cache
import math


# key, label, min, max, neutral/default in the generation preparation UI, step
CONTROLS=(
    ('exposure','노출 (EV)',-3,3,0,.05),
    ('brightness','명도',-100,100,0,1),
    ('contrast','대비',-100,100,0,1),
    ('gamma','감마',.2,3,1,.01),
    ('highlights','하이라이트',-100,100,0,1),
    ('shadows','그림자',-100,100,0,1),
    ('whites','흰색',-100,100,0,1),
    ('blacks','검정',-100,100,0,1),
    ('saturation','채도 (%)',0,200,100,1),
    ('temperature','색온도 (차갑게 ↔ 따뜻하게)',-100,100,0,1),
    ('tint','틴트 (초록 ↔ 자홍)',-100,100,0,1),
    ('shadow_lift','생성용 암부 올림 (%)',0,30,8,.1),
)


@dataclass(frozen=True)
class ImageAdjustments:
    exposure:float=0
    brightness:float=0
    contrast:float=0
    gamma:float=1
    highlights:float=0
    shadows:float=0
    whites:float=0
    blacks:float=0
    saturation:float=100
    temperature:float=0
    tint:float=0
    shadow_lift:float=0

    def validate(self):
        for key,label,low,high,*_ in CONTROLS:
            value=getattr(self,key)
            if not isinstance(value,(int,float)) or not math.isfinite(value) or not low<=value<=high:
                raise ValueError(f'{label}: {low}~{high} 범위의 수치를 입력하세요.')
        return self


def clamp(v):return max(0.,min(1.,v))
def smooth(v,lo,hi):
    t=clamp((v-lo)/(hi-lo))
    return t*t*(3-2*t)


def transform(params):
    """Compile constants once, then return a normalized RGB transform."""
    p=params.validate()
    exposure=2**p.exposure
    gains=(1+p.temperature*.0018+p.tint*.0006,1-p.tint*.0012,1-p.temperature*.0018+p.tint*.0006)
    gamma=1/p.gamma;contrast=1+p.contrast/100;brightness=p.brightness/100
    def correct(r,g,b):
        color=[r,g,b]
        if p.exposure:
            linear=[c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4 for c in color]
            color=[12.92*c*exposure if c*exposure<=.0031308 else 1.055*(c*exposure)**(1/2.4)-.055 for c in linear]
        if p.temperature or p.tint:color=[clamp(c*gain) for c,gain in zip(color,gains)]
        if p.gamma!=1:color=[clamp(c)**gamma for c in color]
        if p.contrast or p.brightness:color=[clamp((c-.5)*contrast+.5+brightness) for c in color]
        luma=.2126*color[0]+.7152*color[1]+.0722*color[2]
        luma=clamp(luma)
        color=[clamp(luma+(c-luma)*p.saturation/100) for c in color]
        lift=min(p.shadow_lift/100*(1-luma)**3,1-max(color))
        color=[c+lift for c in color]
        luma=.2126*color[0]+.7152*color[1]+.0722*color[2]
        zones=((p.shadows,1-smooth(luma,0,.6)),(p.highlights,smooth(luma,.4,1)),
               (p.blacks,1-smooth(luma,0,.35)),(p.whites,smooth(luma,.65,1)))
        for amount,weight in zones:
            if amount:
                strength=amount/100*weight
                color=[clamp(c+strength*((1-c) if strength>0 else c)) for c in color]
        return tuple(color)
    return correct


@lru_cache(maxsize=8)
def preview_lut(params,size=17):
    from PIL.ImageFilter import Color3DLUT
    return Color3DLUT.generate(size,transform(params))
