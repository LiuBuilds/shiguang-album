# 拾光相册 · Shiguang Album

**简体中文** · [English](README.en.md)

拾光相册让你在 Windows 电脑上管理家庭照片和视频。把原片留在自己的文件夹里，按人物、日期、地点和画面内容找照片，也可以从 Android 手机备份照片到电脑。

[Read the English guide](README.en.md) to organize photos on Windows, search by person or scene, and back up photos from Android. It includes translations of the Chinese controls.

## 相册功能

| 功能 | 可以做什么 |
| --- | --- |
| 时间轴与文件夹 | 自己选择照片来源，按拍摄月份或文件夹浏览。扫描时能看进度、暂停和继续。没有拍摄日期时使用文件修改时间。 |
| 智能相册 | 在本机把照片分到 12 类，包括人物肖像、自然风光、美食饮品、宠物动物和截图文档。分类不确定时自动复核，也可以批量改分类。 |
| 人物与搜索 | 给清晰的正脸取名，后台会自动标记其他照片里高度相似的人脸。支持把人名、年份、地点和场景组合起来搜索。自动标记可以确认、改名或移除。 |
| 地图 | 在离线世界地图上缩放、拖动，点数字标记查看附近的照片。地图只显示带 GPS 坐标的照片。 |
| 我的相册 | 多选照片或视频，加入旅行、生日等自建相册。同一张照片可以放进多个相册，原片只保留一份。 |
| 视频 | 单独浏览视频，每段提取一帧作为封面。点开后由 Windows 默认播放器播放。 |
| 相同文件与相似清理 | 分开查看内容完全相同的文件和画面相近的照片。后台比较会缓存结果，按清晰度、曝光等给出保留建议。每页最多处理 10 组，确认后才把选中的原片送入回收站。 |
| 小黑屋 | 暂时隐藏照片，让它们从常规浏览、搜索和手机的新请求中消失。可以随时移出恢复显示。隐藏不加密文件。 |
| 手机连接与备份 | 用安卓手机查看电脑相册、下载原图、备份照片并查看传输任务。家庭账号的照片按成员分开保存。 |

## 在 Windows 上开始使用

**当前提供源码。** 电脑和安卓界面均为简体中文，场景搜索主要支持中文。源码包不含安装程序、模型或私人照片。首次安装依赖和准备资源需要联网，之后可以在本机离线分类和搜索。

准备 Windows x64、PowerShell 7.2 或更高版本、带 `py` 启动器的 Python 3.12。把源码解压到独立的可写目录。以下示例使用 `D:\shiguang-album`，如果目录不同，请修改第一行。不要用源码覆盖已有图库。

```powershell
Set-Location -LiteralPath 'D:\shiguang-album'
New-Item -ItemType Directory -Force -Path .\tmp | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path .\tmp).Path
$env:PYINSTALLER_CONFIG_DIR = $env:TEMP
$env:PYTHONDONTWRITEBYTECODE = "1"
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt
.\prepare-assets.ps1 -WithVideo -WithSamples
.\prepare-assets.ps1 -WithVideo -WithSamples -VerifyOnly
.\.venv\Scripts\python.exe app.py
```

### 用样图试一次搜索

1. 在空图库中点「用 7 张公开样图试一试」，等分类完成。
2. 在搜索框粘贴 **一杯咖啡** 并按回车。排在前面的应当是咖啡照片。
3. 点「退出示例」。示例中的更改不会保存。点「选择照片文件夹」或「添加文件夹」，先选一个已有备份的小目录。默认试扫前 500 项，包含子目录。

### 找回某个人的照片

打开照片，点「标记人物」，选中人脸框，输入 `Alex`，再点「保存标记」。只有手动标记或亲自确认的人脸会作为参考。后台比对可暂停，已完成的结果会保留。

| 输入示例 | 搜索条件 |
| --- | --- |
| `Alex 2023` | 找 2023 年标记了 Alex 的照片。 |
| `Alex 2023 吃饭` | 加上用餐场景，不要求照片有定位。 |
| `Alex 在2023年在深圳吃饭的照片` | 同时匹配人物、年份、深圳 GPS 和用餐场景。 |

自动标记可能出错，可在「标记人物」中更正。没有符合条件的已标记照片时，搜索可能单独列出「相似人脸 · 待核对」。搜索本身不会给候选照片写入姓名。

离线地图可以浏览世界各地的照片，按城市边界筛选目前只支持深圳。缺少定位的照片不会命中深圳条件，点「不限地点」可放宽范围。地图使用 [Natural Earth 数据](assets/MAP-SOURCES.txt)。[深圳行政边界](https://www.openstreetmap.org/relation/3464353)来自 [© OpenStreetMap 贡献者](https://www.openstreetmap.org/copyright)，按 [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) 提供，见[数据说明](assets/SHENZHEN-SOURCES.txt)。

## 安卓访问与备份

| 连接方式 | 适合谁 | 能访问什么 |
| --- | --- | --- |
| 个人图库 | 自己的手机和电脑在同一可信局域网内，使用私有 IPv4 地址。 | 时间轴、智能相册、人物、地图、视频、我的相册及任务。可以下载原图，上传的照片保存在 `PhoneBackup`。 |
| 家庭空间 | 每位成员使用独立账号。外出时，手机和电脑需要接入可互访的私人网络，例如自建 VPN。 | 只能查看自己账号的照片、按日期检索和查看任务。照片保存在 `FamilyBackup` 下各自的目录。 |

### 构建安卓客户端

需要 Android 8.0 或更高版本的手机、JDK 17、Android SDK Platform 35 和 Build Tools 35.0.0。设置 `JAVA_HOME` 和 `ANDROID_SDK_ROOT`，在项目根目录打开 PowerShell。

把 `$keystore` 设为仓库外的 PKCS12 密钥库完整路径，例如 `$keystore = 'D:\Keys\album.p12'`。如果是**首次创建密钥**，请先建好父目录，再运行下方命令。已有密钥库请跳过这一步。

```powershell
& "$env:JAVA_HOME\bin\keytool.exe" -genkeypair -storetype PKCS12 -keystore $keystore -alias album -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=Album Release"
```

在同一终端运行协议自检和签名构建。如果你已有密钥，请把 `album` 换成实际别名。保管好签名密钥，后续更新需要用到它。

```powershell
.\android\build.ps1 -TestOnly
.\android\build.ps1 -KeyStore $keystore -KeyAlias album
```

把 `android\out\album-signed.apk` 传到手机并安装。更多选项见[安卓构建说明](android/BUILD.md)。

### 连接到电脑

1. 保持电脑开机。在项目根目录另开一个 PowerShell 窗口，启动手机连接服务。

```powershell
.\.venv\Scripts\python.exe phone.py
```

2. 在「个人图库」选择家庭网络地址，点「开启本次连接」。在手机上点「扫描配对二维码」，扫描电脑上的二维码。配对码仅供本人使用。
3. 在手机上点「选照片备份」，选好后点「开始备份」。要在个人图库里看到刚备份的照片，请在电脑相册中添加或重新扫描 `PhoneBackup`。
4. 给家人使用时，点「家庭空间 · 远程备份」创建独立账号。连接期间保持服务运行。请勿将服务端口映射到公网。

## 隐私与数据

- `AlbumData` 保存索引、缩略图、人物标签、人脸特征和定位信息，`FamilyData` 保存家庭账号数据。它们都位于项目目录下。使用人脸标记前请征得相关人员同意。
- 单独备份原片和数据目录。小黑屋无法撤回已下载或缓存到手机的照片。不要公开上传整个工作目录、照片、数据库、密钥或配对码。
- 进一步阅读 [相册使用说明](使用说明.md)、[手机连接说明](手机连接说明.md)、[安卓端说明](android/安卓端说明.md)和[安全与隐私](SECURITY.md)。

## 验证与打包

在完成资源准备的终端执行以下命令。自检使用临时图库和公开样图，连接测试通过本机回环运行。打包后保留 `Windows` 下两个并列的程序目录，手机连接需要读取相册目录中的模型。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -p 'test_*.py'
.\.venv\Scripts\python.exe app.py --self-test
.\.venv\Scripts\python.exe phone.py --self-test
.\.venv\Scripts\python.exe -m PyInstaller --distpath Windows .\拾光相册.spec
.\.venv\Scripts\python.exe -m PyInstaller --distpath Windows .\拾光手机连接.spec
```

## 许可证

本项目的原创代码采用 [MIT 许可证](LICENSE)。模型、地图、解码器、样图和依赖各有使用条件，分发前请查阅[第三方资源与许可](THIRD_PARTY.md)。
