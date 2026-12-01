"""Versioned, validated image adjustment presets, independent of file/view state."""
import json
import os
import tempfile
from dataclasses import asdict,fields
from pathlib import Path
from image_adjustments import ImageAdjustments

SINGLE_FORMAT='VideoUpscaler.ImagePreparationPreset'
LIBRARY_FORMAT='VideoUpscaler.ImagePreparationPresets'


def preset_name(name):
    if not isinstance(name,str):raise ValueError('프리셋 이름이 올바르지 않습니다.')
    name=name.strip()
    if not name or len(name)>80 or any(ord(c)<32 for c in name):
        raise ValueError('프리셋 이름을 1~80자로 입력하세요. 줄바꿈은 사용할 수 없습니다.')
    return name


def read_adjustments(data):
    keys={f.name for f in fields(ImageAdjustments)}
    if not isinstance(data,dict) or set(data)!=keys:
        raise ValueError('프리셋에 필요한 보정값이 없거나 지원하지 않는 항목이 있습니다.')
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) for v in data.values()):
        raise ValueError('프리셋 보정값은 숫자여야 합니다.')
    return ImageAdjustments(**data).validate()


def read_json(path):
    path=Path(path)
    if path.stat().st_size>1024*1024:raise ValueError('프리셋 파일이 너무 큽니다 (최대 1MB).')
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (UnicodeError,json.JSONDecodeError,RecursionError) as exc:
        raise ValueError('올바른 JSON 프리셋 파일이 아닙니다.') from exc


def atomic_json(path,data):
    payload=json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    if len(payload.encode('utf-8'))>1024*1024:raise ValueError('프리셋 목록이 너무 큽니다 (최대 1MB).')
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                prefix=path.name+'.',suffix='.tmp',delete=False) as stream:
            temp=Path(stream.name)
            stream.write(payload);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        if temp is not None:temp.unlink(missing_ok=True)


class PreparationPresets:
    def __init__(self,path):self.path=Path(path)

    def all(self):
        if not self.path.exists():return {}
        data=read_json(self.path)
        if not isinstance(data,dict) or data.get('format')!=LIBRARY_FORMAT or type(data.get('version')) is not int or data['version']!=1:
            raise ValueError('지원하지 않는 이미지 보정 프리셋 목록 형식입니다.')
        presets=data.get('presets')
        if not isinstance(presets,dict):raise ValueError('프리셋 목록이 올바르지 않습니다.')
        result={}
        for name,values in presets.items():
            normalized=preset_name(name)
            if normalized!=name:raise ValueError('프리셋 이름에 불필요한 앞뒤 공백이 있습니다.')
            result[name]=read_adjustments(values)
        return result

    def names(self):return sorted(self.all(),key=str.casefold)

    def save(self,name,params):
        name=preset_name(name);params=read_adjustments(asdict(params))
        current=self.all();current[name]=params
        atomic_json(self.path,{'format':LIBRARY_FORMAT,'version':1,
                              'presets':{key:asdict(value) for key,value in current.items()}})
        return name

    def load(self,name):
        name=preset_name(name)
        try:return self.all()[name]
        except KeyError:raise ValueError('저장된 프리셋을 목록에서 선택하세요.') from None

    def export(self,path,name,params):
        path=Path(path)
        if path.suffix.lower()!='.json':raise ValueError('프리셋은 .json 파일로 저장하세요.')
        if path.resolve()==self.path.resolve():raise ValueError('프리셋 목록 파일과 다른 이름으로 내보내세요.')
        name=preset_name(name);params=read_adjustments(asdict(params))
        atomic_json(path,{'format':SINGLE_FORMAT,'version':1,'name':name,'adjustments':asdict(params)})

    def import_file(self,path):
        data=read_json(path)
        if not isinstance(data,dict) or data.get('format')!=SINGLE_FORMAT or type(data.get('version')) is not int or data['version']!=1:
            raise ValueError('지원하지 않는 이미지 보정 프리셋 파일입니다.')
        name=preset_name(data.get('name'));params=read_adjustments(data.get('adjustments'))
        existing=self.all();base=name;index=2
        while name in existing:
            suffix=f' ({index})';name=base[:80-len(suffix)]+suffix;index+=1
        self.save(name,params)
        return name,params
