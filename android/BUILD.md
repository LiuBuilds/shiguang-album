# 安卓端构建说明

在 Windows 上用 PowerShell 7.2 或更新版本执行。以下命令从仓库的 `android` 目录运行。脚本不需要 Gradle，也不会安装 JDK、Android SDK 或上传构建结果。

## 准备工具

- 将 `JAVA_HOME` 设为 JDK 17 根目录，其中应包含 `bin\java.exe`、`bin\javac.exe` 和 `bin\jar.exe`。
- 完整构建还需要将 `ANDROID_SDK_ROOT` 设为 Android SDK 根目录，安装 Android SDK Platform 35 和 Build Tools 35.0.0。可通过 `-BuildToolsVersion` 指定已安装的兼容版本。
- 设备需要 Android 8.0（API 26）或更新版本。源码按 Java 8 目标编译，协议测试在 JDK 17 上运行。

## 测试与构建

```powershell
# 仅运行协议测试，不需要安卓 SDK
.\build.ps1 -TestOnly

# 先自检，再生成未签名的 out\album-unsigned.apk
.\build.ps1
```

自检涵盖扫码往返、地址限制、证书指纹匹配与拒绝、个人与家庭权限隔离、中文搜索编码、地图筛选及视频分段读取。测试临时生成一张公钥证书样本，密钥只在内存中使用，不需要连接真实电脑图库或手机。

脚本在 `.build\` 下准备临时目录和依赖缓存，结束后清理本次临时目录。输出位于 `out\`，同名构建会覆盖上次产物。脚本打印最终 APK 的 SHA-256。未签名包不能直接安装。

## 用自己的密钥签名

在仓库外选择一个安全的密钥存储位置。已有自己的签名库时跳过生成步骤。首次生成时，先创建目标文件的父目录，在终端提示时交互输入密码并妥善保存。

```powershell
$keystore = Read-Host '输入仓库外的 PKCS12 密钥文件绝对路径'
& "$env:JAVA_HOME\bin\keytool.exe" -genkeypair -storetype PKCS12 -keystore $keystore -alias album -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=Album Release"
```

在同一终端中执行签名构建。已有密钥请按自己的实际别名和密钥路径传参。

```powershell
.\build.ps1 -KeyStore $keystore -KeyAlias album
```

签名工具会交互提示输入密码。脚本先对齐，再签名并校验，产物为 `out\album-signed.apk`。同一应用后续升级须保留签名密钥并递增清单中的版本号。不同签名的同包名应用无法直接覆盖安装。详情见 [Android 签名文档](https://developer.android.com/tools/apksigner)。

请勿提交密钥、密码、配对码、照片、`.build/`、`out/` 或构建产物。

## 依赖与离线构建

首次运行按需从 Maven Central 和 ZXing 上游仓库下载以下两个公开文件，之后复用缓存。每次构建都校验 SHA-256。若离线构建，事先将原始文件以表中名称保存到 `.build\cache\`，保持原始字节与换行格式。

| 缓存文件 | 来源 | SHA-256 |
| --- | --- | --- |
| `core-3.5.3.jar` | [ZXing Core 3.5.3](https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar) | `8d8064c1636fdaef7189dd9055c7d59950a8940a12f2293956446ec3c109fd82` |
| `ZXing-LICENSE.txt` | [官方 Apache 2.0 许可及附加声明](https://raw.githubusercontent.com/zxing/zxing/zxing-3.5.3/LICENSE) | `3f62881f0566227a24b12e5a754cc79f39aaa94883038e95c94812e1f50af42f` |

```powershell
.\build.ps1 -Offline -TestOnly
.\build.ps1 -Offline
```

校验失败时请核对缓存文件的来源与版本。ZXing 的许可声明会随 APK 一起打包。

## 离线地图

完整构建需要 `assets/world.ne`。这是基于 [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/) 公有领域地理数据生成的 Web Mercator 概览底图，多语言地名来自 Wikidata（CC0）。主要贡献者包括 Tom Patterson 和 Nathaniel Vaughn Kelso。感谢 Natural Earth 及其贡献者。地图覆盖主要陆地、水系与居民点，不能提供街道级定位。

随仓库提供的 `world.ne` 文件 SHA-256 为 `1751086b0086c3e611d71582582082ebafe7927921613a0754d8cf4247679e7a`。如有 `assets/MAP-SOURCES.txt`，脚本会将详细出处一起写入 APK。构建时无需向地图服务发送任何信息。
