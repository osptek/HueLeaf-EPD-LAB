# 文件与许可 / Licensing and attribution

Copyright © 2026 OSPTEK

## MIT

根目录的 [MIT 许可](LICENSE) 适用于 OSPTEK 编写的程序、协议文档、社区固件源码、构建脚本、测试、入门示例和两份 README。源代码不需要可选讲义。MIT 文件单独构建，不依赖带非商业条款的材料。

[MIT](LICENSE) covers the original code, protocol documentation, companion firmware source, build scripts, tests, starter examples and READMEs. The software builds and runs without the optional materials.

## CC BY-NC-SA 4.0

另行提供的实验讲义和记录模板标有 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)。对应本地审阅树中的 `materials/`。这些文件从 MIT 源码包和 Windows 包中排除。目录名相同不会改变使用者自己创建的工程、实验记录或照片的许可。

The optional lab notes and record template are marked [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). They ship separately. The application does not assign a license to user-created files.

## 用户文件 / User files

训练输出、另行取得的模型和自行导入的色表不属于本软件授权的交付内容。模型包包含可还原的参数。分享前请核对你自己的许可条件。

User measurements, models and imported palettes are separate from this distribution. A model file includes readable parameters. Check the applicable permissions before sharing.

## 第三方 / Third parties

| 组件 / Component | 位置或说明 / Location |
|---|---|
| .NET 8 Desktop | 仅便携包附本地运行时及 `licenses/dotnet-*` / local runtime and notices in the portable build |
| CPython | 便携包的 `Engine/python/LICENSE.txt` / portable build |
| Pillow | 安装包的 `pillow-*.dist-info/licenses/LICENSE` / package license |
| NumPy | `numpy-*.dist-info/LICENSE.txt` 及包内第三方说明 / numerical runtime notices |
| pySerial | [原许可](licenses/pySerial.txt) |
| libffi | [原许可](licenses/libffi.txt) |
| PyAV、ADB、scrcpy-server | 可选，用户另行安装，默认包不附带 / optional, installed separately |
| ESP-IDF、FreeRTOS、Newlib 等 | 配套 H2 应用包另附 SDK 与运行库声明 / SDK and runtime notices accompany the separate H2 application package |

第三方组件按各自条款提供。桌面安装包包含运行时，因此不能用根目录 MIT 文本代替全部组件的许可。源码不附带厂商 LUT、实测校色数据、实测照片、已编译的下位机镜像或模型参数。

Third-party components retain their own terms. The repository does not include vendor lookup tables, measured calibration records, experimental photographs, prebuilt device firmware or model parameters.
