# Shiguang Album · 拾光相册

[简体中文](README.md) · **English**

Keep your photos and videos in their original folders on a Windows PC. Find a picture by person, date, location, or scene, and back up photos directly from an Android phone to your computer.

**Both apps currently use Simplified Chinese.** This guide gives the exact labels to look for on screen. Scene search works best in Chinese. You can copy the sample queries below or use a name and a date, such as `Alex 2023`.

## Album features

| Feature and on-screen label | What you can do |
| --- | --- |
| Timeline and folders · 时间轴 / 文件夹 | Choose which folders to scan. Browse by month or source folder, follow progress, and pause or resume a scan. If a photo lacks a capture date, the app uses the file modification date. |
| Smart albums · 智能相册 | Sort photos locally into 12 categories, including portraits, landscapes, food, pets, and screenshots. The app takes a second look at uncertain matches. You can correct several photos at once. |
| People and search · 人物 | Name a face once to start finding the same person in other photos. The app tags strong matches in the background. Confirm, rename, or remove tags, and combine a name with a date, location, and activity in a search. |
| Map · 地图 | Pan and zoom an offline world map. Select a numbered marker to see photos taken nearby. Only photos with GPS coordinates appear. |
| My albums · 我的相册 | Select photos or videos and add them to albums such as Trips or Birthdays. A photo can belong to several albums without taking up space for extra copies. |
| Videos · 视频 | Browse videos separately. Each preview uses one frame. Open a video in the default Windows player. |
| Duplicates and similar photos · 相同文件 / 相似清理 | Review exact copies separately from similar shots. Background comparisons are saved for later. The app suggests which shots to keep based on sharpness, exposure, and other signals. Review up to 10 groups per page. You decide which originals go to the Recycle Bin. |
| Hidden photos · 小黑屋 | Hide photos from normal browsing, search, and new requests from phones. Restore them whenever you like. Hiding a file does not encrypt it. |
| Android access and backup · 手机连接 | Browse your PC library, download originals, back up photos, and track transfers. Each family account has separate storage. |

## Get started on Windows

This source package excludes installers, models, and personal photos. Initial setup needs an internet connection to download dependencies and assets. Once setup is complete, classification and search run offline on your PC.

Use **Windows x64**, **PowerShell 7.2 or later**, and **Python 3.12** with the `py` launcher. Extract the source into a separate writable directory. The example uses `D:\shiguang-album`. Change the first line to match your location. Keep this folder separate from any existing library or installation.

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

### Try a search with the sample photos

1. In an empty library, select **用 7 张公开样图试一试** (Try 7 public sample images). Wait for classification to finish.
2. Paste **一杯咖啡** (a cup of coffee) into the search box and press Enter. The coffee photo should be at the top.
3. Select **退出示例** (Exit demo). Demo edits are temporary. Select **选择照片文件夹** (Choose a photo folder) or **添加文件夹** (Add folder). Start with a small folder you have backed up. The default scan covers the first 500 items, including subfolders.

### Find photos of a person

Open a photo and select **标记人物** (Tag people). Select a face, enter `Alex`, then select **保存标记** (Save tags). Only faces you tag or confirm yourself become reference examples. You can pause background matching without losing completed work.

| Copy this query | What it searches for |
| --- | --- |
| `Alex 2023` | Photos tagged Alex from 2023. |
| `Alex 2023 吃饭` | Photos of Alex having a meal in 2023, with or without GPS. |
| `Alex 在2023年在深圳吃饭的照片` | Photos of Alex having a meal in Shenzhen in 2023, with GPS coordinates inside the city boundary. |

Automatic labels can be wrong. Correct them under **标记人物** (Tag people). If no tagged photos match, **相似人脸 · 待核对** (Similar faces to review) may show possible matches separately. Searching does not assign a name to these candidates.

**Map coverage** extends worldwide. City-boundary search currently supports only Shenzhen, China. A Shenzhen filter excludes photos without GPS. Choose **不限地点** (Any location) to remove that filter. The map uses [Natural Earth data](assets/MAP-SOURCES.txt). The [Shenzhen boundary](https://www.openstreetmap.org/relation/3464353) comes from [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright) under [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). See the [boundary data notes](assets/SHENZHEN-SOURCES.txt).

## Android access and backup

| Connection | When to use it | What the phone can access |
| --- | --- | --- |
| Personal library · 个人图库 | Your own phone and PC are on the same trusted local network using private IPv4 addresses. | Timeline, smart albums, people, map, videos, custom albums, and transfer tasks. Download originals or back up photos to `PhoneBackup`. |
| Family space · 家庭空间 | Each person has an account. Away from home, the phone and PC need a private network that lets them reach each other, such as a VPN you set up. | Each account sees only its own photos, date searches, and tasks. Each member has a separate folder under `FamilyBackup`. |

### Build the Android app

Use an Android 8.0 or newer phone, JDK 17, Android SDK Platform 35, and Build Tools 35.0.0. Set `JAVA_HOME` and `ANDROID_SDK_ROOT` to the JDK and Android SDK directories. Open PowerShell in the project root.

Set `$keystore` to a full PKCS12 keystore path outside the repository, for example `$keystore = 'D:\Keys\album.p12'`. **For a new key only**, create the parent folder first, then run the command below. Skip it if you already have a signing key.

```powershell
& "$env:JAVA_HOME\bin\keytool.exe" -genkeypair -storetype PKCS12 -keystore $keystore -alias album -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=Album Release"
```

Run the protocol tests and build a signed APK in the same terminal. If you use an existing key, replace `album` with its alias. Keep the signing key safe for future updates.

```powershell
.\android\build.ps1 -TestOnly
.\android\build.ps1 -KeyStore $keystore -KeyAlias album
```

Transfer `android\out\album-signed.apk` to your phone and install it. The [Android build guide](android/BUILD.md) covers additional options in Chinese.

### Connect to your PC

1. Leave the PC on. Open another PowerShell window in the project root and start the companion service.

```powershell
.\.venv\Scripts\python.exe phone.py
```

2. In **个人图库** (Personal library), select your home network address and choose **开启本次连接** (Start this session). On the phone, tap **扫描配对二维码** (Scan pairing QR code) and scan the code on the PC. Keep this personal pairing code private.
3. Tap **选照片备份** (Choose photos to back up), select photos, and tap **开始备份** (Start backup). To see those photos in your personal library, add or rescan `PhoneBackup` in the desktop app.
4. For family members, choose **家庭空间 · 远程备份** (Family space and remote backup) and create separate accounts. Keep the service running while connected. Do not expose its ports to the public internet.

## Privacy and local data

- `AlbumData` holds the index, thumbnails, face tags, face descriptors, and GPS data. `FamilyData` holds account data. Both directories live under the project root. Ask the people in your photos for consent before using face tagging.
- Back up your originals and data directories separately. Hiding a photo cannot revoke copies already downloaded or cached on a phone. Keep your working directory, photos, databases, keys, and pairing codes private.
- Additional guides in Chinese cover [desktop features](使用说明.md), [phone connections](手机连接说明.md), [Android controls](android/安卓端说明.md), and [privacy and security](SECURITY.md).

## Test and package

Use the terminal where you prepared the assets. Self-tests use temporary libraries, public samples, and local loopback connections. Keep both application folders together under `Windows` after packaging. The companion service loads the models from the desktop album folder.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -p 'test_*.py'
.\.venv\Scripts\python.exe app.py --self-test
.\.venv\Scripts\python.exe phone.py --self-test
.\.venv\Scripts\python.exe -m PyInstaller --distpath Windows .\拾光相册.spec
.\.venv\Scripts\python.exe -m PyInstaller --distpath Windows .\拾光手机连接.spec
```

## License

The original code in this project is available under the [MIT License](LICENSE). Models, maps, codecs, samples, and dependencies have separate terms. Review the [third-party notices](THIRD_PARTY.md) before distributing a build.
