# 第三方组件

v0.2.0 的 Windows 单文件 EXE 内置下列运行组件。原许可随运行组件保留，首次运行后可在 `%LOCALAPPDATA%\ChartPreview\Runtime` 的对应缓存中查看；源码仓库也保留日语转写构建输入及相关许可。第三方内容沿用各自原许可。

| 组件 | 本次版本 / 标注许可 | 来源和许可位置 |
|---|---|---|
| .NET | 10.0.15 / MIT 及其第三方许可 | https://github.com/dotnet/runtime ，缓存 `licenses/dotnet` |
| CPython | 3.14.3 / PSF 及其第三方许可 | https://www.python.org/downloads/release/python-3143/ ，缓存 `python/LICENSE.txt` |
| libkson / nlohmann-json / LLVM runtime | 见原许可 | KSH 读取器、封装入口源码及 `licenses/KSH组件许可.txt`；https://github.com/kshootmania/libkson |
| pykakasi | 2.3.0 / GPL-3.0-or-later | https://github.com/miurahr/pykakasi ，`tools/reference/romaji-component.zip` 内完整源码、词典及 COPYING；缓存 `romaji` |
| jaconv | 0.5.0 / MIT | 日语组件内完整源码及原许可 |
| Deprecated | 3.0.1 / MIT | 日语组件内完整源码及原许可 |
| wrapt | 2.5.2 / BSD-2-Clause | 日语组件内完整源码及原许可 |
| NumPy | 2.5.4 / BSD-3-Clause 等，见原许可 | https://numpy.org/ ，缓存 `tools/vendor/numpy-2.5.4.dist-info` |
| Pillow | 13.0.0 / MIT-CMU | https://python-pillow.org/ ，缓存 `tools/vendor/pillow-13.0.0.dist-info` |
| imageio-ffmpeg | 0.7.0 / BSD-2-Clause（封装） | https://github.com/imageio/imageio-ffmpeg ，缓存 `tools/vendor/imageio_ffmpeg-0.7.0.dist-info` |
| FFmpeg | 7.1 / GPLv3（本次内置构建） | https://ffmpeg.org/ 、https://www.gyan.dev/ffmpeg/builds/ ；缓存 `licenses/FFmpeg-build.txt` 和 `licenses/FFmpeg-GPL-3.0.txt` 保留构建配置及许可原文 |

源码仓库不含生成的 .NET/Python 运行包、`tools/vendor` 或主 EXE；开发者按构建说明获取固定输入。最终 EXE 内包含这些运行组件。运行时可用 `--runtime-check` 输出实际组件路径与诊断信息。

本次更新没有替项目自有代码或维护者提供的图标指定新的统一许可证；GPL 组件不重新标记为 MIT。源代码中保留的历史只读游戏目录常量用于文件保护规则。个人设置、日志、账户、歌曲素材、游戏二进制和调查文件均未上传。
