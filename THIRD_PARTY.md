# 拾光相册的第三方资源

这里说明 Windows 源码版直接使用的组件、公开数据和测试图片。项目的代码许可证只覆盖项目自行授权的部分。地图、模型、依赖库及媒体工具各自适用上游条款。源代码仓库不包含模型权重、分词器、FFmpeg 可执行文件或测试照片。

## 准备本地资源

在 Windows x64 上使用 CPython 3.12。以下 PowerShell 命令均从仓库根目录执行。第一步创建虚拟环境并安装 [requirements.txt](requirements.txt) 中固定版本的直接依赖。临时文件保存在项目目录。若已安装依赖，可从资源脚本开始。

```powershell
New-Item -ItemType Directory -Force -Path .\tmp | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path .\tmp).Path
$env:PYTHONDONTWRITEBYTECODE = "1"
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-cache-dir --only-binary=:all: -r .\requirements.txt
.\prepare-assets.ps1 -WithVideo -WithSamples
.\prepare-assets.ps1 -WithVideo -WithSamples -VerifyOnly
```

- 默认下载 Chinese CLIP、YuNet、SFace，并调用 [prepare.py](prepare.py) 生成图文编码器。可用 `-Python` 指定另一个已安装依赖的解释器。
- `-WithVideo` 添加视频封面及视频测试用的 FFmpeg。`-WithSamples` 添加 7 张公开样图。完整测试需要这两个选项。脚本只从已校验的 wheel 中提取指定文件，不安装这些 wheel。
- `-VerifyOnly` 离线检查已选的运行时资源，不下载、不生成文件，无需保留过渡模型。已校验的成品可复用。每个下载文件、提取文件及生成的模型均按 [prepare-assets.ps1](prepare-assets.ps1) 内的 SHA-256 验证。若现有文件校验失败，脚本停止，请检查来源并将冲突文件移出对应目录后再试。
- 下载使用 Hugging Face、GitHub 和 PyPI 的 HTTPS 公开地址，脚本不读取相册。网络不通时可在另一台相同平台的电脑上准备资源，并在目标端离线核对。不要将 `model-src/`、模型、测试照片、FFmpeg 或安装包提交到源代码仓库。

## 随源码提供的地图

| 数据文件 | 作者、来源与适用条款 |
| --- | --- |
| [world.json.gz](assets/world.json.gz) | Made with Natural Earth. [Natural Earth 许可说明](https://www.naturalearthdata.com/about/terms-of-use/)将底图数据列为公有领域。多语言地名来自其收录的 Wikidata 数据，适用 CC0。图层版本、坐标处理和校验值见 [MAP-SOURCES.txt](assets/MAP-SOURCES.txt)。 |
| [shenzhen.json](assets/shenzhen.json) | [© OpenStreetMap 贡献者](https://www.openstreetmap.org/copyright)。从[关系 3464353 第 152 版](https://www.openstreetmap.org/relation/3464353/history/152)提取并拼接内外环。该衍生数据库单独按 [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) 提供。加工方法和校验值见 [SHENZHEN-SOURCES.txt](assets/SHENZHEN-SOURCES.txt)。再发布时保留署名、许可链接和相应数据获取方式。 |

## 需要单独下载的模型

| 模型及用途 | 固定来源及许可说明 |
| --- | --- |
| Chinese CLIP 图文搜索、照片分类 | [Xenova 量化模型](https://huggingface.co/Xenova/chinese-clip-vit-base-patch16/blob/f26904860903e70e050b8f48255e5f48401816e9/onnx/model_quantized.onnx)和[同版本分词器](https://huggingface.co/Xenova/chinese-clip-vit-base-patch16/blob/f26904860903e70e050b8f48255e5f48401816e9/tokenizer.json)，上游为 [OFA-Sys](https://huggingface.co/OFA-Sys/chinese-clip-vit-base-patch16)。本地拆分成图像、文本两个 ONNX 文件。尚未确认量化权重、分词器及拆分版本的全部再分发授权，均不随源码分发。 |
| YuNet 人脸检测及五点定位 | OpenCV Zoo [face_detection_yunet_2023mar.onnx](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet)，保留 [MIT 许可及版权声明](assets/face-LICENSE.txt)。 |
| SFace 人脸特征 | OpenCV Zoo [face_recognition_sface_2021dec.onnx](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_recognition_sface)，保留 [Apache 2.0 许可](assets/sface-LICENSE.txt)。 |

## 视频及样图

- 从 [imageio-ffmpeg 0.8.2 的 Windows x64 wheel](https://pypi.org/project/imageio-ffmpeg/0.8.2/#files) 提取 [Gyan.dev](https://www.gyan.dev/ffmpeg/builds/) 的 FFmpeg 9.0.2 essentials 构建。可运行 `.\assets\ffmpeg.exe -L` 及 `.\assets\ffmpeg.exe -version` 核对。该构建启用 GPL 和 version3，按 GPL v3 或更高版本提供。Python 包自身的许可不覆盖此可执行文件。若计划随安装包再分发，应先核实[FFmpeg 许可说明](https://ffmpeg.org/legal.html)和对应构建的完整源代码、许可证、修改记录及提供方式。
- 样图 01 至 05 取自 [scikit-image 0.25.2](https://scikit-image.org/docs/0.25.x/api/skimage.data.html)，按各图公有领域或 CC0 声明使用。07 与 08 取自 [scikit-learn 1.7.2](https://github.com/scikit-learn/scikit-learn/blob/1.7.2/sklearn/datasets/images/README.txt)，适用 [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/)。逐图署名和来源见 [qa_samples/SOURCES.md](qa_samples/SOURCES.md)。

## Windows 直接依赖

| 组件 | 用途 | 上游许可概要 |
| --- | --- | --- |
| [PySide6 Essentials](https://pypi.org/project/PySide6-Essentials/) | Qt 桌面界面 | LGPL v3 / GPL 选项，另有商业许可，需逐模块核对 |
| [NumPy](https://numpy.org/doc/stable/license.html) | 数值计算 | BSD-3-Clause，另含随包组件声明 |
| [Pillow](https://pillow.readthedocs.io/en/stable/about.html#license) | 图像读写 | MIT-CMU |
| [pillow-heif](https://pypi.org/project/pillow-heif/) | HEIF 图像 | Python 封装为 BSD-3-Clause，[libheif](https://github.com/strukturag/libheif) 及编解码器各有条款 |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | 模型推理 | MIT |
| [Tokenizers](https://github.com/huggingface/tokenizers) | 文本分词 | Apache-2.0 |
| [cryptography](https://cryptography.io/en/latest/) | 加密与证书 | Apache-2.0 或 BSD-3-Clause |
| [qrcode](https://pypi.org/project/qrcode/) | 配对二维码 | BSD-3-Clause |
| [ONNX](https://github.com/onnx/onnx) | 准备编码器 | Apache-2.0 |
| [PyInstaller](https://pyinstaller.org/en/stable/license.html) | 可选打包 | GPL v2 或更高版本，附特定打包例外 |

以上只列直接依赖。对外提供二进制程序前，请按实际打包清单核对各依赖及其附带的动态库、编解码器、版权声明与许可证，特别注意 [Qt 的 LGPL 义务](https://www.qt.io/development/open-source-lgpl-obligations)及最终用户替换相关库的能力。下载成功和哈希一致仅说明文件版本吻合。
