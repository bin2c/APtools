from pathlib import Path
import re,json,hashlib,base64,zipfile,os
import cv2,numpy as np
def install(source, dest, manifest):
    entries={}
    for key,route in manifest['routes'].items():
        if not re.fullmatch(r'ap10[89]_\d{4}',key): raise ValueError(key)
        package='AP-'+key[2:5]+'-1.0.0.zip'
        archive=source/package
        if archive.stat().st_size>64*1024**2 or hashlib.sha256(archive.read_bytes()).hexdigest()!=route['source_sha256']:
            raise ValueError('路线包摘要不符 '+key)
        with zipfile.ZipFile(archive) as z:
            member=z.getinfo(f"subroutes/{key[-4:]}/0001.jsonl")
            if member.file_size>16*1024**2: raise ValueError('路线段过大')
            rows=z.read(member).splitlines()[1:]
        for i in route['scene_indices']:
            b=base64.b64decode(json.loads(rows[i])[3],validate=True)
            if len(b)>500000 or not b.startswith(b'\xff\xd8'): raise ValueError('图片格式错误')
            image=cv2.imdecode(np.frombuffer(b,np.uint8),cv2.IMREAD_GRAYSCALE)
            if image is None or image.shape!=(270,480):raise ValueError('场景图尺寸错误')
            path=dest/key/f'{i:04}.jpg'
            path.parent.mkdir(parents=True,exist_ok=True)
            if path.exists():
                if path.read_bytes()!=b: raise ValueError('场景文件冲突')
            else:
                path.write_bytes(b)
            entries[f'{key}:scene:{i}']=path.relative_to(dest).as_posix()
    p=dest/'index.json'
    tmp=p.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(version=1,scenes=entries),ensure_ascii=False),encoding='utf8')
    tmp.replace(p)
    print(p,len(entries))
if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path)
    args=parser.parse_args()
    manifest=Path(__file__).resolve().parents[1]/'engine/boss_presets/round005_actions.json'
    install(args.source, Path(os.environ['APPDATA'])/'com.aptools.desktop'/'boss-scenes-v1',json.loads(manifest.read_text('utf-8-sig')))
