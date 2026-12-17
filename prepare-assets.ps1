# Run from a trusted checkout with CPython 3.12 and requirements.txt installed.
# No wheels are executed or installed. Only the named archive members are read.
[CmdletBinding()]
param(
    [string]$Python = (Join-Path $PSScriptRoot '.venv\Scripts\python.exe'),
    [switch]$WithVideo,
    [switch]$WithSamples,
    [switch]$VerifyOnly
)
$ErrorActionPreference = 'Stop'
$program = @'
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

root = Path(sys.argv[1]).resolve()
video, samples, verify = map(lambda arg: arg == '1', sys.argv[2:5])
tmp = root / 'tmp'
if not verify:
    tmp.mkdir(exist_ok=True)
    os.environ.update(TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp),
                      PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')

hf = 'https://huggingface.co/Xenova/chinese-clip-vit-base-patch16/resolve/f26904860903e70e050b8f48255e5f48401816e9/'
zoo = 'https://media.githubusercontent.com/media/opencv/opencv_zoo/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/'
pypi = 'https://files.pythonhosted.org/packages/'
tokens = '7dfbf1966ebf99d471c3796e9b457329d2b2182b817e144f1e904b957745c839'
encoders = {
    'assets/image.onnx': '6f5792daac365493fc09dca22470c54eada0aace0bc2cf3359d33ba299516b72',
    'assets/text.onnx': 'f8d1a136215f8d36c38d944f48f4f7a7a195e9e9a00609c5b64ffe9d90cab072',
    'assets/tokenizer.json': tokens,
}

def check(file, expected):
    with file.open('rb') as stream:
        actual = hashlib.file_digest(stream, 'sha256').hexdigest()
    if actual != expected:
        raise SystemExit(f'SHA-256 mismatch for {file.name}, got {actual}. No replacement made.')

def present(path, sha):
    file = root / path
    if not file.exists():
        if verify:
            raise SystemExit(f'Missing: {path}')
        return False
    check(file, sha)
    print('OK', path, flush=True)
    return True

def install(source, path, sha):
    check(source, sha)
    target = root / path
    target.parent.mkdir(exist_ok=True)
    # On Windows rename fails if the destination has appeared since the check.
    source.rename(target)
    print('Prepared', path, flush=True)

def download(url, dest, sha):
    print('Fetching', url.rsplit('/', 1)[-1], flush=True)
    with urllib.request.urlopen(url, timeout=120) as response, dest.open('xb') as out:
        if not response.geturl().startswith('https://'):
            raise SystemExit('Expected HTTPS')
        shutil.copyfileobj(response, out, length=1024 * 1024)
    check(dest, sha)

def fetch(path, url, sha):
    if not present(path, sha):
        with tempfile.TemporaryDirectory(dir=tmp) as folder:
            part = Path(folder) / Path(path).name
            download(url, part, sha)
            install(part, path, sha)

def wheel(url, sha, members):
    missing = [(name, path, digest) for name, path, digest in members if not present(path, digest)]
    if not missing:
        return
    with tempfile.TemporaryDirectory(dir=tmp) as folder:
        archive = Path(folder) / 'download.whl'
        download(pypi + url, archive, sha)
        with zipfile.ZipFile(archive) as package:
            for name, path, digest in missing:
                part = Path(folder) / Path(path).name
                with package.open(name) as content, part.open('xb') as out:
                    shutil.copyfileobj(content, out, length=1024 * 1024)
                install(part, path, digest)

for path, sha in {
    'assets/album.ico': '81840e9cc3f97db901ecb8dba1db66319336af334503941b74f92ef7cac3134e',
    'assets/world.json.gz': '4841876819513bd703987610f2b57b826275e6382051dad65650d5ddeed271b1',
    'assets/shenzhen.json': 'b203df8b6f42dee9f00391c32f7df0f1f9839ca62b10d5dd64e516382863aa14',
}.items():
    if not present(path, sha):
        raise SystemExit(f'Restore {path} from the source repository.')
for path in ('assets/MAP-SOURCES.txt', 'assets/SHENZHEN-SOURCES.txt', 'assets/face-LICENSE.txt',
             'assets/sface-LICENSE.txt', 'qa_samples/SOURCES.md', 'prepare.py'):
    if not (root / path).is_file():
        raise SystemExit(f'Restore {path} from the source repository.')

missing = [path for path, sha in encoders.items() if not present(path, sha)]
if missing:
    fetch('model-src/model_quantized.onnx', hf + 'onnx/model_quantized.onnx',
          'a2c2849329eafb24100acec5a9421a39f8cb445296444c5c98855b69e5e7a751')
    fetch('model-src/tokenizer.json', hf + 'tokenizer.json', tokens)
    # Stage outputs separately, so an interrupted build cannot leave broken assets.
    with tempfile.TemporaryDirectory(dir=tmp) as folder:
        stage = Path(folder)
        shutil.copyfile(root / 'prepare.py', stage / 'prepare.py')
        (stage / 'model-src').mkdir()
        for name in ('model_quantized.onnx', 'tokenizer.json'):
            source = root / 'model-src' / name
            try:
                os.link(source, stage / 'model-src' / name)
            except OSError:
                shutil.copyfile(source, stage / 'model-src' / name)
        subprocess.run([sys.executable, '-B', 'prepare.py'], cwd=stage, check=True)
        for path, sha in encoders.items():
            check(stage / path, sha)
        for path in missing:
            install(stage / path, path, encoders[path])

fetch('assets/face.onnx', zoo + 'face_detection_yunet/face_detection_yunet_2023mar.onnx',
      '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4')
fetch('assets/sface.onnx', zoo + 'face_recognition_sface/face_recognition_sface_2021dec.onnx',
      '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79')

if video:
    wheel('d9/07/73b19acba7237928a8199c5526d9370b842bf51db457c4cbe835d7d2b9cd/imageio_ffmpeg-0.8.2-py3-none-win_amd64.whl',
          'c5d528e1daa9c17c71d7a600c31e1a0983ca739a20dd014159b2b7431b0b1ea7', [
        ('imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v9.0.2.exe', 'assets/ffmpeg.exe',
         '3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec'),
    ])
if samples:
    wheel('34/e3/49beb08ebccda3c21e871b607c1cb2f258c3fa0d2f609fed0a5ba741b92d/scikit_image-0.25.2-cp312-cp312-win_amd64.whl',
          'bdd2b8c1de0849964dbc54037f36b4e9420157e67e45a8709a80d727f52c7da2', [
        ('skimage/data/astronaut.png', 'qa_samples/01.png', '88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5'),
        ('skimage/data/chelsea.png', 'qa_samples/02.png', '596aa1e7cb875eb79f437e310381d26b338a81c2da23439704a73c4651e8c4bb'),
        ('skimage/data/coffee.png', 'qa_samples/03.png', 'cc02f8ca188b167c775a7101b5d767d1e71792cf762c33d6fa15a4599b5a8de7'),
        ('skimage/data/camera.png', 'qa_samples/04.png', 'b0793d2adda0fa6ae899c03989482bff9a42d3d5690fc7e3648f2795d730c23a'),
        ('skimage/data/rocket.jpg', 'qa_samples/05.jpg', 'c2dd0de7c538df8d111e479619b129464d0269d0ae5fd18ca91d33a7fdfea95c'),
    ])
    wheel('c6/99/ed35197a158f1fdc2fe7c3680e9c70d0128f662e1fee4ed495f4b5e13db0/scikit_learn-1.7.2-cp312-cp312-win_amd64.whl',
          '6088aa475f0785e01bcf8529f55280a3d7d298679f50c0bb70a2364a82d0b290', [
        ('sklearn/datasets/images/china.jpg', 'qa_samples/07.jpg', '8378025ad2519d649d02e32bd98990db4ab572357d9f09841c2fbfbb4fefad29'),
        ('sklearn/datasets/images/flower.jpg', 'qa_samples/08.jpg', 'a77f6ec41e353afdf8bdff2ea981b2955535d8d83294f8cfa49cf4e423dd5638'),
    ])
print('Verification passed for all selected assets.')
'@
& $Python -B -c $program $PSScriptRoot ([int]$WithVideo.IsPresent) ([int]$WithSamples.IsPresent) ([int]$VerifyOnly.IsPresent)
if ($LASTEXITCODE -ne 0) { throw "Asset preparation failed with exit code $LASTEXITCODE." }
